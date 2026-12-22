"""The real server over stdio, with a real engine."""

from __future__ import annotations

import asyncio
import os
import re
import signal

import pytest
import pytest_asyncio
from support import SKIP_REASON, engine_pids, serve, serve_in_task, server_env, tree_quests_only

from pob_mcp.tools_inspect import KEY_STATS

pytestmark = [pytest.mark.skipif(bool(SKIP_REASON), reason=SKIP_REASON), pytest.mark.asyncio(loop_scope="module")]

RING = "Rarity: RARE\nTest Ring\nIron Ring\n--------\n+50 to maximum Life\n"


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def folders(tmp_path_factory):
    root = tmp_path_factory.mktemp("server")
    (root / "builds").mkdir()
    (root / "builds" / "mine.xml").write_text("<PathOfBuilding2/>")
    return root


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def running(folders):
    env = server_env(folders, POB_MCP_BUILDS_DIR=str(folders / "builds"), POB_MCP_DATA_DIR=str(folders / "data"))
    async with serve_in_task(env) as server:
        yield server


@pytest_asyncio.fixture(loop_scope="module")
async def server(running):
    await running.call("new_build", name="stdio test")
    return running


def _snapshot(folder) -> dict:
    return {str(p.relative_to(folder)): p.read_bytes() if p.is_file() else None for p in folder.rglob("*")}


async def test_it_should_ask_for_a_build_when_none_is_loaded(tmp_path):
    async with serve(server_env(tmp_path)) as fresh:
        message = await fresh.error("get_stats")

    assert "no build is loaded; call load_build or new_build first" in message


async def test_it_should_list_classes_without_a_build(tmp_path):
    async with serve(server_env(tmp_path)) as fresh:
        result = await fresh.session.call_tool("list_classes", {})

    assert not result.is_error


async def test_it_should_mention_the_new_features_in_its_instructions(running):
    for word in ("set_progress", "assumptions", "unrecognisedMods"):
        assert word in running.instructions


async def test_it_should_return_stats_with_their_assumptions_and_missing_fields(server):
    result = await server.call("get_stats", fields=["Life", "NoSuchStat"])

    assert set(result) == {"stats", "assumptions", "missingFields"}
    assert list(result["stats"]) == ["Life"] and result["missingFields"] == ["NoSuchStat"]


async def test_it_should_return_only_key_stats_from_a_setter(server):
    result = await server.call("set_config", var="conditionMoving", value=True)

    assert set(result["stats"]) <= KEY_STATS
    assert result["assumptions"]["campaignStage"]


@pytest.mark.parametrize(
    "tool, arguments",
    [
        ("analyze_build", {"max_points": 1, "limit": 1}),
        ("try_changes", {"changes": [{"type": "config", "var": "conditionMoving", "value": True}]}),
        ("optimize_build", {"goal": "damage", "scope": ["gems"]}),
    ],
)
async def test_it_should_report_assumptions_with_every_measurement(server, tool, arguments):
    result = await server.call(tool, **arguments)

    assert result["assumptions"]["campaignStage"] == "Endgame (-60%)"


async def test_it_should_give_the_same_build_after_the_engine_crashes(server):
    await server.call("equip_item_raw", item_text=RING)
    before = (await server.call("get_stats", fields=["Life"]))["stats"]

    for pid in engine_pids():
        os.kill(pid, signal.SIGKILL)
    await asyncio.sleep(0.5)

    assert (await server.call("get_stats", fields=["Life"]))["stats"] == before


async def test_it_should_keep_a_config_set_while_an_analysis_runs(server):
    await asyncio.gather(
        server.call("analyze_build", max_points=2, limit=5),
        server.call("set_config", var="resistancePenalty", value=-10),
    )

    assert (await server.call("get_config"))["resistancePenalty"] == -10


async def test_it_should_report_the_unread_mods_of_an_item(server):
    result = await server.call("equip_item_raw", item_text=RING + "Grants 900% increased Banana Damage\n")

    assert result["unrecognisedMods"] == ["Grants 900% increased Banana Damage"]


async def test_it_should_set_progress_through_the_tool(server):
    result = await server.call("set_progress", act=2, level=20, boss=True)

    assert result["assumptions"].items() >= {
        "level": 20, "campaignStage": "Act 2 (-10%)", "enemy": "Standard Boss"
    }.items()


@tree_quests_only
async def test_it_should_allocate_a_node_option_through_the_tool(server):
    tattoo = await server.call("node_info", node_id=61559)

    result = await server.call("alloc_node", node_id=61559, option=tattoo["options"][1]["name"])

    assert result["chosen"]["effectId"] == tattoo["options"][1]["effectId"]


async def test_it_should_compare_two_builds_stat_by_stat(server, folders):
    exported = await server.call("export_build")
    (folders / "other.xml").write_text(exported["content"])
    await server.call("equip_item_raw", item_text=RING)
    with_ring = (await server.call("export_build"))["content"]

    result = await server.call("compare_builds", source_a=str(folders / "other.xml"), source_b=with_ring)

    assert result["diff"]["Life"]["delta"] > 0


async def test_it_should_keep_tried_ideas_in_the_data_ideas_folder(server, folders):
    result = await server.call("try_changes", changes=[{"type": "config", "var": "conditionMoving", "value": True}])

    assert os.path.dirname(result["savedTo"]) == str(folders / "data" / "ideas")


async def test_it_should_leave_the_player_s_builds_folder_untouched(server, folders):
    builds = folders / "builds"
    before = _snapshot(builds)

    exported = await server.call("export_build")
    (builds.parent / "source.xml").write_text(exported["content"])
    await server.call("load_build", source=str(builds.parent / "source.xml"))
    await server.call("try_changes", changes=[{"type": "config", "var": "conditionMoving", "value": True}])
    await server.call("save_advice", summary="x", advice=[{"title": "abc", "gains": {"Life": 1}}])
    await server.call("export_build", to_file="copy.xml", overwrite=True)

    assert _snapshot(builds) == before


async def test_it_should_write_no_new_sheet_for_a_build_loaded_from_the_data_folder(server, folders):
    exported = await server.call("export_build")
    source = folders / "data" / "from-data.xml"
    source.parent.mkdir(exist_ok=True)
    source.write_text(exported["content"])
    before = sorted((folders / "data").glob("sheets/*.json"))
    await server.call("set_progress", act=3, level=33)

    await server.call("load_build", source=str(source))

    assert sorted((folders / "data").glob("sheets/*.json")) == before


async def test_it_should_save_nothing_without_a_data_folder(tmp_path):
    (tmp_path / "builds").mkdir()
    async with serve(server_env(tmp_path, POB_MCP_BUILDS_DIR=str(tmp_path / "builds"))) as fresh:
        await fresh.call("new_build")

        tried = await fresh.call("try_changes", changes=[{"type": "config", "var": "conditionMoving", "value": True}])
        message = await fresh.error("save_advice", summary="x", advice=[{"title": "abc", "gains": {"Life": 1}}])

    assert tried["savedTo"] is None
    assert "POB_MCP_DATA_DIR" in message
    assert list((tmp_path / "builds").iterdir()) == []


POE1_BUILD = (
    '<PathOfBuilding><Build level="90" className="Witch" targetVersion="3_0" mainSocketGroup="1"/>'
    '<Tree activeSpec="1"><Spec treeVersion="3_25" classId="3" ascendClassId="1" nodes="100,200"/></Tree>'
    "<Items/><Skills/></PathOfBuilding>"
)
LOAD_FAILURE = re.compile(r"(could not|cannot|can't|failed to)\b.*\bload|load\w*\b.*\bfail", re.IGNORECASE)


async def _numbers(server) -> tuple:
    stats = (await server.call("get_stats", fields=["Life", "Mana"]))["stats"]
    return stats, await server.call("get_character")


@pytest.mark.parametrize("position", ["load_build", "source_a", "source_b"])
async def test_it_should_refuse_a_build_pob_cannot_open_and_keep_the_current_one(server, folders, position):
    await server.call("equip_item_raw", item_text=RING)
    good = folders / "good.xml"
    good.write_text((await server.call("export_build"))["content"])
    poe1 = folders / "poe1.xml"
    poe1.write_text(POE1_BUILD)
    before = await _numbers(server)

    if position == "load_build":
        message = await server.error("load_build", source=str(poe1))
    else:
        sources = {"source_a": str(good), "source_b": str(good), position: str(poe1)}
        message = await server.error("compare_builds", **sources)

    assert LOAD_FAILURE.search(message), message
    assert await _numbers(server) == before


async def test_it_should_check_an_idea_s_slot_like_the_setter_does(server):
    await server.call("try_changes", changes=[])  # the reload a trial ends with rewrites the XML once
    before = (await server.call("export_build"))["content"]

    [result] = (await server.call("try_changes", changes=[{"type": "skill", "gem": "Fireball", "slot": "Nose"}]))[
        "results"
    ]

    assert "Nose" in result["error"]
    assert (await server.call("export_build"))["content"] == before


async def test_it_should_keep_the_engine_healthy_after_a_refused_load(server, folders):
    good = folders / "healthy.xml"
    good.write_text((await server.call("export_build"))["content"])
    poe1 = folders / "poe1.xml"
    poe1.write_text(POE1_BUILD)

    await server.error("load_build", source=str(poe1))

    await server.call("export_build")
    await server.call("set_progress", act=2)
    await server.call("load_build", source=str(good))
    await server.call("export_build")
