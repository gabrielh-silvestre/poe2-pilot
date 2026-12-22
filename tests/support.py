"""Shared helpers: a scripted stand-in for the engine and an MCP client over stdio."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from pob_mcp.locate import LuaJitNotFoundError, PobNotFoundError, locate_luajit, locate_pob

try:
    POB, LUAJIT, SKIP_REASON = locate_pob(), locate_luajit(), ""
except (PobNotFoundError, LuaJitNotFoundError) as exc:
    POB, LUAJIT, SKIP_REASON = None, None, str(exc)

# PoB up to 0.25 keeps quest rewards in data; later versions put them on the tree.
TREE_QUESTS = bool(POB) and "data.questRewards" not in (POB.src_dir / "Modules" / "Data.lua").read_text(errors="replace")
tree_quests_only = pytest.mark.skipif(not TREE_QUESTS, reason="quest rewards are not tree nodes in this PoB")

# Speaks the bridge's line protocol; every start and method goes to FAKE_ENGINE_LOG.
FAKE_ENGINE = r"""
import json, os, sys, time

def log(line):
    path = os.environ.get("FAKE_ENGINE_LOG")
    if path:
        with open(path, "a") as out:
            out.write(line + "\n")

def send(frame):
    print(json.dumps(frame), flush=True)

log("start")
if os.environ.get("FAKE_ENGINE_BOOT_ERROR"):
    time.sleep(0.2)
    send({"id": None, "error": {"message": os.environ["FAKE_ENGINE_BOOT_ERROR"]}})
    sys.exit(1)

build = {"xml": "<blank/>", "name": ""}
ASSUMPTIONS = {
    "level": 1, "levelAuto": True, "resistancePenalty": -60, "campaignStage": "Endgame (-60%)", "enemy": "No",
    "mainSkill": None, "mainSkillPart": None, "mainSkillOtherParts": [],
}
for line in sys.stdin:
    request = json.loads(line)
    method, params = request["method"], request.get("params") or {}
    log(method)
    change = params.get("change") or {}
    if method in ("crash", os.environ.get("FAKE_ENGINE_CRASH_ON")) or change.get("var") == "crash":
        sys.exit(1)
    if method in ("hang", os.environ.get("FAKE_ENGINE_HANG_ON")):
        time.sleep(30)
    if method == "load_build_xml" and params["xml"] == os.environ.get("FAKE_ENGINE_REFUSE_XML"):
        send({"id": request["id"], "error": {"message": "checkpoint refused"}})
        continue
    result = {"ok": True}
    if method == "new_build":
        build = {"xml": "<new/>", "name": params.get("name") or "New Build"}
    elif method == "set":
        build["xml"] = "<%s/>" % params["value"]
    elif method == "load_build_xml":
        build = {"xml": params["xml"], "name": params.get("name", "")}
    elif method in ("save_build_xml", "state"):
        result = dict(build)
    elif method == "save_build_code":
        result = {"code": "eNfake"}
    elif method == "get_stats":
        result = {"stats": {"Life": 100, "TotalDPS": 100, "TotalEHP": 100}, "assumptions": ASSUMPTIONS, "missingFields": []}
    elif method == "get_character":
        result = {"level": 1, "className": "Witch", "buildName": build["name"]}
    elif method == "build_sheet":
        result = {"character": {"className": "Witch", "level": 1}, "equipment": [], "skills": []}
    elif method == "get_tree_state":
        result = {"points": {"used": 0, "available": None}, "allocatedNodeCount": 1}
    elif method == "apply_change":
        result = {"applied": "done", "unrecognisedMods": ["odd mod"], "points": {"used": 9}, "warning": "over budget"}
    elif method == "list_slots":
        result = {"slots": [{"slot": "Amulet", "itemName": None}]}
    elif method == "list_uniques_for_slot":
        result = {"items": [{"name": "Some Amulet", "raw": "raw"}], "total": 1}
    elif method == "get_skills":
        result = {"socketGroups": []}
    elif method == "search_tree":
        result = {"nodes": [], "total": 0}
    send({"id": request["id"], "result": result})
if os.environ.get("FAKE_ENGINE_HANG_ON"):
    time.sleep(30)  # a busy engine does not leave just because its input closed
"""


def write_fake_engine(folder: Path) -> tuple[Path, Path]:
    """A minimal PoB checkout plus the executable that plays LuaJIT for it."""
    source = folder / "fake-pob"
    (source / "src" / "Modules").mkdir(parents=True)
    (source / "src" / "Launch.lua").write_text("")
    (source / "runtime").mkdir()
    engine = folder / "fake-luajit"
    engine.write_text(f"#!{sys.executable}\n{FAKE_ENGINE}")
    engine.chmod(0o755)
    return source, engine


def server_env(tmp: Path, **overrides: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in ("POB_MCP_BUILDS_DIR", "POB_MCP_DATA_DIR")}
    cache = tmp / "art-cache"
    cache.mkdir(exist_ok=True)
    for name in ("base_items.min.json", "uniques.min.json"):
        (cache / name).write_text("{}")
    dead_proxy = "http://127.0.0.1:9"  # no test may reach the network
    env |= {"POB_MCP_CACHE_DIR": str(cache), "HTTP_PROXY": dead_proxy, "HTTPS_PROXY": dead_proxy}
    return env | overrides


class Server:
    def __init__(self, session: ClientSession, instructions: str):
        self.session, self.instructions = session, instructions

    async def call(self, tool: str, **arguments):
        """The tool's JSON result; fails the test on a tool error."""
        result = await self.session.call_tool(tool, arguments)
        assert not result.is_error, f"{tool}: {result.content[0].text}"
        return json.loads(result.content[0].text)

    async def error(self, tool: str, **arguments) -> str:
        """The message of a call that must fail."""
        result = await self.session.call_tool(tool, arguments)
        assert result.is_error, f"{tool} should have failed"
        return result.content[0].text


@asynccontextmanager
async def serve(env: dict[str, str]):
    params = StdioServerParameters(command=sys.executable, args=["-m", "pob_mcp.server"], env=env)
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        hello = await session.initialize()
        yield Server(session, hello.instructions or "")


@asynccontextmanager
async def serve_in_task(env: dict[str, str]):
    """Like serve, for module fixtures: anyio needs the client opened and closed in one task."""
    ready: asyncio.Future = asyncio.get_running_loop().create_future()
    done = asyncio.Event()

    async def run() -> None:
        async with serve(env) as server:
            ready.set_result(server)
            await done.wait()

    task = asyncio.create_task(run())
    await asyncio.wait([ready, task], return_when=asyncio.FIRST_COMPLETED)
    if task.done():
        task.result()
    try:
        yield ready.result()
    finally:
        done.set()
        await task


def engine_pids() -> list[int]:
    """Engines run by MCP servers that this test process started."""
    parents, commands = {}, {}
    for entry in Path("/proc").glob("[0-9]*"):
        try:
            parents[int(entry.name)] = int((entry / "stat").read_text().rsplit(") ", 1)[1].split()[1])
            commands[int(entry.name)] = (entry / "cmdline").read_bytes().replace(b"\0", b" ")
        except OSError:
            continue
    return [
        pid
        for pid, parent in parents.items()
        if b"pob_bridge.lua" in commands.get(pid, b"")
        and b"pob_mcp.server" in commands.get(parent, b"")
        and parents.get(parent) == os.getpid()
    ]
