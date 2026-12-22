"""compare_skills stops at its time limit and says so."""

from __future__ import annotations

import pytest
from mcp.server.mcpserver import MCPServer
from support import LUAJIT, POB, SKIP_REASON

from pob_mcp import tools_analyze
from pob_mcp.bridge import BridgeProcess

needs_engine = pytest.mark.skipif(bool(SKIP_REASON), reason=SKIP_REASON)

MAIN_TAGS = {"Projectile", "Chaos", "Duration", "Repeatable"}  # Essence Drain


@pytest.fixture
async def bridge():
    """A level 20 build with Essence Drain as main; an engine of its own, as a timeout kills it."""
    proc = BridgeProcess(POB, LUAJIT)
    await proc.start()
    await proc.call("new_build", {"name": "compare test"})
    await proc.call("set_progress", {"act": 1, "level": 20})
    [gem] = (await proc.call("list_gems", {"query": "Essence Drain", "onlySupports": False}))["gems"]
    await proc.call("add_socket_group", {})
    await proc.call("add_gem", {"groupIndex": 1, "gemId": gem["gemId"], "level": 5, "quality": 0})
    yield proc
    await proc.stop()


async def _compare(bridge: BridgeProcess, seconds: float) -> dict:
    return await bridge.call("compare_skills", {"limit": 1000, "maxSeconds": seconds}, timeout=seconds + 30)


def _measured(result: dict) -> list[dict]:
    return result["candidates"] + result["conditionalCandidates"]


@needs_engine
async def test_it_should_return_a_partial_comparison_when_the_time_runs_out(bridge):
    result = await _compare(bridge, 2)

    assert 0 < result["measured"] < result["total"]
    assert result["complete"] is False
    assert str(result["total"] - result["measured"]) in result["note"]


@needs_engine
async def test_it_should_leave_the_build_as_it_was_after_a_partial_comparison(bridge):
    await bridge.call("load_build_xml", await bridge.call("save_build_xml"))
    before = (await bridge.call("save_build_xml"))["xml"]

    await _compare(bridge, 2)

    assert (await bridge.call("save_build_xml"))["xml"] == before


@needs_engine
async def test_it_should_measure_the_same_skills_first_every_time(bridge):
    # conditionalCandidates keeps only the top few by DPS, so a longer run may push earlier ones out.
    short = {s["name"] for s in (await _compare(bridge, 2))["candidates"]}

    long = {s["name"] for s in (await _compare(bridge, 4))["candidates"]}

    assert short and (short <= long or long <= short)


@needs_engine
async def test_it_should_measure_skills_that_share_tags_with_the_main_one_first(bridge):
    measured = _measured(await _compare(bridge, 2))

    unrelated = [s["name"] for s in measured if not MAIN_TAGS & set((s["tags"] or "").split(", "))]
    assert measured and not unrelated


async def test_it_should_tell_how_long_a_comparison_takes_and_what_complete_means():
    server = MCPServer("test")
    tools_analyze.register(server)

    [doc] = [" ".join(t.description.split()) for t in await server.list_tools() if t.name == "compare_skills"]

    assert "four minutes" in doc and "complete" in doc and "about a minute" not in doc
