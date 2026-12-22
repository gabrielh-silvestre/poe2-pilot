"""Subprocess + JSON-RPC-over-stdio client for lua/pob_bridge.lua.

One BridgeProcess = one running `luajit pob_bridge.lua`, i.e. one live,
in-memory PoB build session. Calls are serialized with a lock: each RPC
mutates or reads shared Lua-side build state, and the accuracy-first design
goal is better served by simple, race-free sequencing than by pipelining.
"""

from __future__ import annotations

import asyncio
import contextlib
import ctypes.util
import json
import logging
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from .locate import PobInstall

logger = logging.getLogger("pob_mcp.bridge")

# Shipped inside the package (src/pob_mcp/lua), so an installed copy (uvx, pip) finds it too.
BRIDGE_LUA_PATH = Path(__file__).resolve().parent / "lua" / "pob_bridge.lua"

DEFAULT_TIMEOUT = 30.0
# asyncio.StreamReader.readline() defaults to a 64KB limit, which a single JSON-RPC
# frame (search_tree, save_build_xml) can easily exceed. Left at the default, an
# oversized line raises inside the reader task and gets misreported as "bridge
# process exited" on every pending call, when the process is actually still alive.
STREAM_LIMIT = 32 * 1024 * 1024


def _default_zlib(runtime_dir: Path) -> str:
    """PoB's bundled zlib1.dll on Windows; elsewhere the system zlib (``libz.so.1``,
    ``libz.dylib``), unless POB_MCP_ZLIB_PATH names one."""
    if explicit := os.environ.get("POB_MCP_ZLIB_PATH"):
        return explicit
    bundled = runtime_dir / "zlib1.dll"
    if bundled.is_file():
        return bundled.as_posix()
    return ctypes.util.find_library("z") or "libz.so.1"


class BridgeError(ToolError):
    """Raised for both transport failures and Lua-side RPC errors. A ToolError, so the
    model reads the actual reason instead of a bare "Error executing tool"."""


LOAD_FAILED = "could not load the build"  # the message of pob_bridge.lua's openBuild


class BridgeProcess:
    def __init__(self, pob: PobInstall, luajit_path: str, zlib_path: str | None = None):
        self._pob = pob
        self._luajit_path = luajit_path
        self._zlib_path = zlib_path
        self._proc: asyncio.subprocess.Process | None = None
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._next_id = 0
        self._lock = asyncio.Lock()
        self._reader_task: asyncio.Task[None] | None = None
        self._stderr_task: asyncio.Task[None] | None = None
        self._killed = False
        # Error the bridge sent without a request id (it could not boot).
        self._fatal_error: str | None = None

    @property
    def running(self) -> bool:
        return self._proc is not None and not self._killed and self._proc.returncode is None

    def kill(self) -> None:
        """Kill the process without waiting, so it also works inside a cancelled task."""
        if self._proc is None:
            return
        self._killed = True
        with contextlib.suppress(ProcessLookupError):
            self._proc.kill()

    async def start(self) -> None:
        if self.running:
            return
        if self._reader_task is not None:
            # Let the old reader finish first, or it would fail the new process's requests.
            await asyncio.wait({self._reader_task})
        self._killed = False
        self._fatal_error = None
        if not BRIDGE_LUA_PATH.is_file():
            raise BridgeError(f"bridge script not found at {BRIDGE_LUA_PATH}")
        env = dict(os.environ)
        # PoB's bundled Lua libraries live outside LuaJIT's default search path, and
        # their location relative to src_dir depends on the install layout (see
        # locate.py's _resolve_runtime_dir) -- use runtime_dir as an absolute path
        # rather than a fixed relative guess that only holds for one layout.
        runtime_dir = self._pob.runtime_dir.as_posix()
        env["LUA_PATH"] = f"{runtime_dir}/lua/?.lua;{runtime_dir}/lua/?/init.lua;;"
        # PoB's runtime/ only holds Windows DLLs: elsewhere, trying lua-utf8.dll first
        # fails ("invalid ELF header") before the system luautf8 is reached.
        native = "?.dll" if os.name == "nt" else "?.so"
        env["LUA_CPATH"] = f"{runtime_dir}/{native};;"
        env["POB_MCP_ZLIB_PATH"] = self._zlib_path or _default_zlib(self._pob.runtime_dir)
        logger.info("starting bridge: %s %s (cwd=%s)", self._luajit_path, BRIDGE_LUA_PATH, self._pob.src_dir)
        self._proc = await asyncio.create_subprocess_exec(
            self._luajit_path,
            str(BRIDGE_LUA_PATH),
            cwd=str(self._pob.src_dir),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            limit=STREAM_LIMIT,
        )
        self._reader_task = asyncio.create_task(self._read_loop())
        self._stderr_task = asyncio.create_task(self._drain_stderr())

    async def _read_loop(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        failure: BaseException | None = None
        try:
            while True:
                line = await self._proc.stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    message = json.loads(text)
                except json.JSONDecodeError:
                    logger.warning("bridge stdout was not valid JSON, ignoring: %.300s", text)
                    continue
                req_id = message.get("id")
                if req_id is None and message.get("error"):
                    self._fatal_error = message["error"].get("message")
                    continue
                future = self._pending.pop(req_id, None)
                if future is None or future.done():
                    continue
                if "error" in message and message["error"] is not None:
                    future.set_exception(BridgeError(message["error"].get("message", "unknown bridge error")))
                else:
                    future.set_result(message.get("result"))
        except Exception as exc:  # noqa: BLE001 - deliberately broad: must not vanish silently
            # A reader-side failure (e.g. a response line longer than STREAM_LIMIT) is not
            # the same thing as the process dying, and must not be reported as such.
            failure = exc
            logger.exception("bridge reader loop failed")
        finally:
            # A process nobody reads from is useless: the next operation starts a new one.
            self.kill()
            if failure:
                error_message = f"bridge reader failed: {failure}"
            else:
                error_message = self._fatal_error or "bridge process exited before responding"
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(BridgeError(error_message))
            self._pending.clear()

    async def _drain_stderr(self) -> None:
        assert self._proc is not None and self._proc.stderr is not None
        try:
            while True:
                line = await self._proc.stderr.readline()
                if not line:
                    break
                logger.debug("[lua] %s", line.decode("utf-8", errors="replace").rstrip())
        except Exception:  # pragma: no cover - best-effort logging only
            pass

    async def call(self, method: str, params: dict[str, Any] | None = None, timeout: float = DEFAULT_TIMEOUT) -> Any:
        async with self._lock:
            if not self.running:
                if self._reader_task is not None:
                    await asyncio.wait({self._reader_task})  # it may still be reading the boot error
                raise BridgeError(self._fatal_error or "engine is not running")
            assert self._proc is not None and self._proc.stdin is not None
            self._next_id += 1
            req_id = self._next_id
            loop = asyncio.get_running_loop()
            future: asyncio.Future[Any] = loop.create_future()
            self._pending[req_id] = future
            # Strip None-valued params so an omitted optional arg is a genuinely absent
            # Lua table key (params.x == nil), not the json.null sentinel -- the Lua
            # methods consistently use `~= nil` to mean "caller didn't pass this".
            clean_params = {k: v for k, v in (params or {}).items() if v is not None}
            frame = json.dumps({"id": req_id, "method": method, "params": clean_params}) + "\n"
            try:
                # A broken pipe means the process is gone: the reader fails the future with the reason.
                with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                    self._proc.stdin.write(frame.encode("utf-8"))
                    await self._proc.stdin.drain()
                return await asyncio.wait_for(future, timeout=timeout)
            except BridgeError as exc:
                if str(exc).startswith(LOAD_FAILED):
                    self.kill()  # PoB stays broken after a failed load: the engine is not reused
                raise
            except asyncio.TimeoutError as exc:
                self.kill()
                raise BridgeError(f"timed out after {timeout}s waiting for '{method}'") from exc
            except asyncio.CancelledError:
                # The engine is still working on the request: its state can no longer be trusted.
                self.kill()
                raise
            finally:
                self._pending.pop(req_id, None)

    async def stop(self) -> None:
        if self._proc is None:
            return
        try:
            if self._proc.stdin is not None:
                self._proc.stdin.close()
        except Exception:
            pass
        try:
            await asyncio.wait_for(self._proc.wait(), timeout=5)
        except asyncio.TimeoutError:
            self.kill()
            await self._proc.wait()
        tasks = {task for task in (self._reader_task, self._stderr_task) if task is not None}
        if tasks:
            await asyncio.wait(tasks)
        self._proc = None

    async def snapshot(self) -> dict[str, str]:
        """Return the current build's XML and name, for later restore()."""
        result = await self.call("save_build_xml")
        return {"xml": result["xml"], "name": result.get("name", "")}

    async def restore(self, snapshot: dict[str, str]) -> None:
        await self.call("load_build_xml", snapshot)


class BridgeManager:
    """Owns the long-lived 'primary' session bridge and can spin up short-lived
    scratch bridges for operations that must not disturb the user's active
    session (compare_builds).

    The primary bridge is reached only through operation(). The manager keeps a
    checkpoint (the build after the last successful change) and reloads it
    whenever the engine's state is lost or has to be discarded."""

    def __init__(self, pob: PobInstall, luajit_path: str, zlib_path: str | None = None):
        self._pob = pob
        self._luajit_path = luajit_path
        self._zlib_path = zlib_path
        self._primary: BridgeProcess | None = None
        self._scratch: list[BridgeProcess] = []
        self._operation_lock = asyncio.Lock()
        self._checkpoint: dict[str, str] | None = None
        self._blank = False  # the engine is running without the checkpoint

    @property
    def pob(self) -> PobInstall:
        return self._pob

    @contextlib.asynccontextmanager
    async def operation(self, mode: str = "read", needs_build: bool = True) -> AsyncIterator[BridgeProcess]:
        """Exclusive use of the primary bridge. mode "change": keep the result, or go back
        on error; "trial": always go back; "read": neither."""
        async with self._operation_lock:
            if needs_build and self._checkpoint is None:
                raise BridgeError("no build is loaded; call load_build or new_build first")
            bridge = await self._ready_primary(needs_build)
            succeeded = False
            try:
                yield bridge
                if mode == "change":
                    self._checkpoint = await bridge.snapshot()
                    self._blank = False
                succeeded = True
            finally:
                if mode == "trial" or (mode == "change" and not succeeded):
                    await self._roll_back(bridge)

    async def _ready_primary(self, needs_build: bool) -> BridgeProcess:
        if self._primary is None:
            self._primary = BridgeProcess(self._pob, self._luajit_path, self._zlib_path)
        bridge = self._primary
        started = not bridge.running
        if started:
            await bridge.start()
            self._blank = self._checkpoint is not None
        if self._blank and (started or needs_build):
            try:
                await bridge.restore(self._checkpoint)
                self._blank = False
            except Exception as exc:
                if needs_build:
                    raise  # a blank engine must not pass for the loaded build
                logger.warning("could not reload the last build, going on without it: %s", exc)
                if not bridge.running:
                    await bridge.start()
        return bridge

    async def _roll_back(self, bridge: BridgeProcess) -> None:
        if not bridge.running or self._checkpoint is None:
            return
        try:
            await bridge.restore(self._checkpoint)
            self._blank = False
        except Exception as exc:  # noqa: BLE001 - must not hide the operation's own error or result
            logger.warning("could not reload the last build, restarting the engine: %s", exc)
            bridge.kill()

    async def spawn_scratch(self) -> BridgeProcess:
        proc = BridgeProcess(self._pob, self._luajit_path, self._zlib_path)
        await proc.start()
        self._scratch.append(proc)
        return proc

    async def release_scratch(self, proc: BridgeProcess) -> None:
        if proc in self._scratch:
            self._scratch.remove(proc)
        proc.kill()  # nothing to save; killed first so a cancelled caller leaves no engine behind
        await proc.stop()

    async def close(self) -> None:
        if self._primary is not None:
            await self._primary.stop()
            self._primary = None
        for proc in list(self._scratch):
            await proc.stop()
        self._scratch.clear()
