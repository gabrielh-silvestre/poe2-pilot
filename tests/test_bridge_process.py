"""Engine process and manager rules, with a scripted engine so failures are deterministic."""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from functools import partial
from types import SimpleNamespace

import anyio
import pytest
from mcp import Client
from mcp.server.mcpserver import MCPServer
from support import server_env, serve, write_fake_engine

from pob_mcp import tools_compare
from pob_mcp.app_context import AppContext
from pob_mcp.bridge import BridgeError, BridgeManager, BridgeProcess
from pob_mcp.locate import locate_pob


@pytest.fixture
def fake(tmp_path):
    source, engine = write_fake_engine(tmp_path)
    return locate_pob(source_dir=str(source)), str(engine)


@pytest.fixture
async def process(fake):
    proc = BridgeProcess(*fake)
    await proc.start()
    yield proc
    await proc.stop()


@pytest.fixture
async def manager(fake):
    manager = BridgeManager(*fake)
    yield manager
    await manager.close()


async def _new_build(manager: BridgeManager, value: str = "saved") -> None:
    async with manager.operation(mode="change", needs_build=False) as bridge:
        await bridge.call("new_build", {"name": "mine"})
        await bridge.call("set", {"value": value})


async def _state(manager: BridgeManager) -> dict:
    async with manager.operation() as bridge:
        return await bridge.call("state")


async def test_it_should_refuse_a_call_on_a_stopped_engine(process):
    await process.stop()

    with pytest.raises(BridgeError, match="engine is not running"):
        await process.call("ping")
    assert not process.running


async def test_it_should_kill_the_engine_before_reporting_a_timeout(process):
    with pytest.raises(BridgeError):
        await process.call("hang", timeout=0.5)

    assert not process.running


async def test_it_should_kill_the_engine_when_a_call_is_cancelled(process):
    task = asyncio.create_task(process.call("hang"))
    await asyncio.sleep(0.3)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert not process.running


async def test_it_should_report_why_the_engine_failed_to_boot(fake, monkeypatch):
    monkeypatch.setenv("FAKE_ENGINE_BOOT_ERROR", "bridge init failed: broken install")
    proc = BridgeProcess(*fake)
    await proc.start()

    with pytest.raises(BridgeError, match="broken install"):
        await proc.call("ping")
    await proc.stop()


async def test_it_should_keep_the_boot_failure_message_for_a_later_call(fake, monkeypatch):
    monkeypatch.setenv("FAKE_ENGINE_BOOT_ERROR", "bridge init failed: broken install")
    proc = BridgeProcess(*fake)
    await proc.start()
    await asyncio.sleep(1)

    with pytest.raises(BridgeError, match="broken install"):
        await proc.call("ping")
    await proc.stop()


async def test_it_should_restore_both_the_build_and_its_name_from_a_snapshot(process):
    await process.call("new_build", {"name": "mine"})
    snapshot = await process.snapshot()
    await process.call("new_build", {"name": "other"})
    await process.call("set", {"value": "other"})

    await process.restore(snapshot)

    assert await process.call("state") == {"xml": "<new/>", "name": "mine"}


async def test_it_should_no_longer_expose_the_primary_engine_directly():
    assert not hasattr(BridgeManager, "primary")


async def test_it_should_run_one_operation_at_a_time(manager):
    events = []

    async def use(tag: str) -> None:
        async with manager.operation(needs_build=False):
            events.append(f"{tag} in")
            await asyncio.sleep(0.1)
            events.append(f"{tag} out")

    await asyncio.gather(use("a"), use("b"))

    assert events == ["a in", "a out", "b in", "b out"]


async def test_it_should_refuse_an_operation_that_needs_a_build_when_none_is_loaded(manager):
    with pytest.raises(BridgeError, match="no build is loaded; call load_build or new_build first"):
        async with manager.operation():
            pass


async def test_it_should_keep_the_result_of_a_successful_change_after_a_crash(manager):
    await _new_build(manager)
    with pytest.raises(BridgeError):
        async with manager.operation() as bridge:
            await bridge.call("crash")

    state = await _state(manager)

    assert state == {"xml": "<saved/>", "name": "mine"}


async def test_it_should_undo_a_change_that_raises(manager):
    await _new_build(manager)

    with pytest.raises(RuntimeError):
        async with manager.operation(mode="change") as bridge:
            await bridge.call("set", {"value": "half-done"})
            raise RuntimeError("boom")

    assert (await _state(manager))["xml"] == "<saved/>"


async def test_it_should_undo_everything_done_in_a_trial(manager):
    await _new_build(manager)

    async with manager.operation(mode="trial") as bridge:
        await bridge.call("set", {"value": "tried"})

    assert (await _state(manager))["xml"] == "<saved/>"


async def test_it_should_leave_the_build_as_is_after_a_read(manager):
    await _new_build(manager)

    async with manager.operation() as bridge:
        await bridge.call("set", {"value": "touched"})

    assert (await _state(manager))["xml"] == "<touched/>"


@pytest.mark.parametrize("failure", ["timeout", "cancel"])
async def test_it_should_work_on_the_last_checkpoint_after_an_interrupted_call(manager, failure):
    await _new_build(manager)

    async def interrupted() -> None:
        async with manager.operation() as bridge:
            await bridge.call("hang", timeout=0.3 if failure == "timeout" else 30)

    task = asyncio.create_task(interrupted())
    if failure == "cancel":
        await asyncio.sleep(0.5)
        task.cancel()
    with pytest.raises((BridgeError, asyncio.CancelledError)):
        await task

    assert await _state(manager) == {"xml": "<saved/>", "name": "mine"}


@pytest.fixture
async def poisoned(manager, monkeypatch):
    """A manager whose checkpoint the restarted engine refuses to reload."""
    monkeypatch.setenv("FAKE_ENGINE_REFUSE_XML", "<poison/>")
    await _new_build(manager, "poison")
    with pytest.raises(BridgeError):
        async with manager.operation() as bridge:
            await bridge.call("crash")
    return manager


@pytest.mark.parametrize(
    "method, params", [("new_build", {"name": "fresh"}), ("load_build_xml", {"xml": "<other/>", "name": "other"})]
)
async def test_it_should_replace_a_checkpoint_that_cannot_be_reloaded(poisoned, method, params):
    async with poisoned.operation(mode="change", needs_build=False) as bridge:
        await bridge.call(method, params)

    assert (await _state(poisoned))["name"] == params["name"]


async def test_it_should_keep_refusing_build_work_after_an_engine_only_operation(poisoned):
    async with poisoned.operation(needs_build=False) as bridge:
        assert (await bridge.call("state"))["xml"] == "<blank/>"

    with pytest.raises(BridgeError, match="checkpoint refused"):
        await _state(poisoned)


async def test_it_should_keep_the_old_checkpoint_when_the_replacement_fails(poisoned):
    ran = False

    with pytest.raises((RuntimeError, BridgeError)):
        async with poisoned.operation(mode="change", needs_build=False):
            ran = True
            raise RuntimeError("boom")

    assert ran
    with pytest.raises(BridgeError, match="checkpoint refused"):
        await _state(poisoned)


def _fake_server(tmp_path, **env):
    source, engine = write_fake_engine(tmp_path)
    return serve(server_env(tmp_path, POB_MCP_SOURCE_DIR=str(source), POB_MCP_LUAJIT=str(engine), **env))


async def test_it_should_mark_the_remaining_ideas_as_not_tried_when_the_engine_stops(tmp_path):
    ideas = [{"type": "config", "var": var, "value": True} for var in ("fine", "crash", "later")]
    async with _fake_server(tmp_path) as server:
        await server.call("new_build")

        results = (await server.call("try_changes", changes=ideas))["results"]

    assert "error" not in results[0]
    assert results[1]["error"]
    assert results[2]["error"] == "not tried: engine stopped"


async def test_it_should_report_the_engine_failure_when_optimizing_stops_the_engine(tmp_path):
    async with _fake_server(tmp_path, FAKE_ENGINE_CRASH_ON="equip_item_raw") as server:
        await server.call("new_build")

        message = await server.error("optimize_build", goal="damage", scope=["items"])

    assert "exited" in message


async def test_it_should_pass_unknown_mods_points_and_warning_through_try_changes(tmp_path):
    async with _fake_server(tmp_path) as server:
        await server.call("new_build")

        [result] = (await server.call("try_changes", changes=[{"type": "item", "text": "x"}]))["results"]

    assert result.items() >= {"unrecognisedMods": ["odd mod"], "points": {"used": 9}, "warning": "over budget"}.items()


async def test_it_should_report_assumptions_with_a_skill_comparison(tmp_path):
    async with _fake_server(tmp_path) as server:
        await server.call("new_build")

        result = await server.call("compare_skills", limit=1)

    assert result["assumptions"]["campaignStage"] == "Endgame (-60%)"


async def test_it_should_not_apply_an_optimization_unless_asked(tmp_path):
    async with _fake_server(tmp_path) as server:
        await server.call("new_build")

        result = await server.call("optimize_build", goal="damage", scope=["items"])

    assert result["applied"] is False
    assert result["assumptions"]["campaignStage"] == "Endgame (-60%)"


async def test_it_should_not_start_the_engine_to_list_local_builds(tmp_path):
    log = tmp_path / "engine.log"
    async with _fake_server(tmp_path, FAKE_ENGINE_LOG=str(log)) as server:
        await server.call("list_local_builds", directory=str(tmp_path))

    assert not log.exists()


async def test_it_should_list_local_builds_newest_first(tmp_path):
    builds = tmp_path / "builds"
    builds.mkdir()
    for name, mtime in (("a-old", 1_000), ("b-new", 3_000), ("c-middle", 2_000)):
        (builds / f"{name}.xml").write_text("<x/>")
        os.utime(builds / f"{name}.xml", (mtime, mtime))

    async with _fake_server(tmp_path) as server:
        listed = (await server.call("list_local_builds", directory=str(builds)))["builds"]

    assert [b["name"] for b in listed] == ["b-new", "c-middle", "a-old"]


@pytest.mark.parametrize("to_file", ["out.xml", "/nonexistent-dir/out.xml"])
async def test_it_should_need_the_data_folder_only_for_a_relative_export_path(tmp_path, to_file):
    async with _fake_server(tmp_path, POB_MCP_BUILDS_DIR=str(tmp_path / "builds")) as server:
        await server.call("new_build")

        if to_file == "out.xml":
            assert "POB_MCP_DATA_DIR" in await server.error("export_build", to_file=to_file)
            assert not (tmp_path / "builds" / "out.xml").exists()
        else:
            target = tmp_path / "elsewhere" / "out.xml"
            await server.call("export_build", to_file=str(target))
            assert target.read_text() == "<new/>"


def _export_server(tmp_path, data="data"):
    (tmp_path / "builds").mkdir(exist_ok=True)
    return _fake_server(
        tmp_path, POB_MCP_BUILDS_DIR=str(tmp_path / "builds"), POB_MCP_DATA_DIR=str(tmp_path / data)
    )


async def test_it_should_write_a_relative_export_into_the_data_folder(tmp_path):
    async with _export_server(tmp_path) as server:
        await server.call("new_build")

        await server.call("export_build", to_file="out.xml")

    assert (tmp_path / "data" / "out.xml").read_text() == "<new/>"


async def test_it_should_refuse_to_overwrite_an_exported_file_by_default(tmp_path):
    target = tmp_path / "keep.xml"
    target.write_text("mine")
    async with _export_server(tmp_path) as server:
        await server.call("new_build")

        await server.error("export_build", to_file=str(target))

    assert target.read_text() == "mine"


async def test_it_should_overwrite_an_exported_file_when_asked(tmp_path):
    target = tmp_path / "keep.xml"
    target.write_text("mine")
    async with _export_server(tmp_path) as server:
        await server.call("new_build")

        await server.call("export_build", to_file=str(target), overwrite=True)

    assert target.read_text() == "<new/>"


async def test_it_should_never_write_an_export_into_the_player_s_builds(tmp_path):
    target = tmp_path / "builds" / "sub" / ".." / "mine.xml"
    async with _export_server(tmp_path) as server:
        await server.call("new_build")

        await server.error("export_build", to_file=str(target), overwrite=True)

    assert not (tmp_path / "builds" / "mine.xml").exists()


async def test_it_should_allow_an_export_to_a_data_folder_kept_inside_the_builds_folder(tmp_path):
    async with _export_server(tmp_path, data="builds/copilot") as server:
        await server.call("new_build")

        await server.call("export_build", to_file="out.xml")

    assert (tmp_path / "builds" / "copilot" / "out.xml").is_file()


async def test_it_should_check_the_export_path_before_exporting_the_build(tmp_path, monkeypatch):
    log = tmp_path / "engine.log"
    monkeypatch.setenv("FAKE_ENGINE_LOG", str(log))
    async with _export_server(tmp_path) as server:
        await server.call("new_build")
        exports = log.read_text().split().count("save_build_xml")

        await server.error("export_build", to_file=str(tmp_path / "builds" / "x.xml"))

    assert log.read_text().split().count("save_build_xml") == exports


async def test_it_should_leave_no_engine_running_when_the_second_compared_build_fails(fake, monkeypatch):
    started = []
    real_start = BridgeProcess.start

    async def start(self):
        if started:
            raise BridgeError("second engine failed")
        await real_start(self)
        started.append(self)

    @asynccontextmanager
    async def lifespan(server):
        yield AppContext(manager=BridgeManager(*fake))

    monkeypatch.setattr(BridgeProcess, "start", start)
    server = MCPServer("test", lifespan=lifespan)
    tools_compare.register(server)
    async with Client(server) as client:
        result = await client.call_tool("compare_builds", {"source_a": "<a/>", "source_b": "<b/>"})

        assert result.is_error
        assert not started[0].running


def _compare_builds_tool(manager: BridgeManager):
    """The compare_builds tool as a plain coroutine, so that the test owns its cancel scope."""
    tools = {}
    tools_compare.register(SimpleNamespace(tool=lambda: lambda fn: tools.setdefault(fn.__name__, fn)))
    lifespan = SimpleNamespace(lifespan_context=AppContext(manager=manager))
    return partial(tools["compare_builds"], SimpleNamespace(request_context=lifespan))


@pytest.mark.parametrize(
    "hang_on, moment, calls",
    [("get_stats", "get_stats", 1), ("nothing", "get_character", 2)],
    ids=["while-measuring", "while-releasing"],
)
async def test_it_should_leave_no_engine_running_when_a_comparison_is_cancelled(
    manager, tmp_path, monkeypatch, hang_on, moment, calls
):
    log = tmp_path / "engine.log"
    monkeypatch.setenv("FAKE_ENGINE_LOG", str(log))
    monkeypatch.setenv("FAKE_ENGINE_HANG_ON", hang_on)
    engines = []
    real_start = BridgeProcess.start

    async def start(self):
        await real_start(self)
        engines.append(self._proc)

    monkeypatch.setattr(BridgeProcess, "start", start)
    compare = _compare_builds_tool(manager)

    async def cancel_at_that_moment(scope: anyio.CancelScope) -> None:
        while not (log.exists() and log.read_text().split().count(moment) >= calls):
            await anyio.sleep(0.05)
        await anyio.sleep(0.3)
        scope.cancel()  # unlike task.cancel(), it cancels again at every later await, as the server does

    async with anyio.create_task_group() as watchers:
        with anyio.CancelScope() as scope:
            watchers.start_soon(cancel_at_that_moment, scope)
            await compare("<a/>", "<b/>")
    await anyio.sleep(0.5)

    alive = [engine for engine in engines if engine.returncode is None]
    for engine in alive:
        engine.kill()
    assert len(engines) == 2 and not alive
