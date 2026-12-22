"""save_advice: recommendations written next to the build sheets, checked first."""

import json

import pytest
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from pob_mcp import tools_advice
from pob_mcp.tools_advice import Advice, complete_paths


async def _save(**arguments):
    server = MCPServer("test")
    tools_advice.register(server)
    return await server.call_tool("save_advice", arguments)


async def test_advice_is_saved_and_tied_to_the_latest_sheet(tmp_path, monkeypatch):
    monkeypatch.setenv("POB_MCP_DATA_DIR", str(tmp_path))
    (tmp_path / "sheets").mkdir()
    (tmp_path / "sheets" / "20261214-145816-witch-20.json").write_text("{}")
    await _save(
        summary="Résistances trop basses.",
        advice=[
            {"title": "Monter Spark niveau 6", "kind": "gem", "gains": {"TotalDPS": 9.5}},
            {"title": "Bague de résistances", "kind": "purchase", "gains": {"FireResist": 20}, "priority": 1},
        ],
    )
    [saved] = (tmp_path / "advice").glob("*.json")
    data = json.loads(saved.read_text(encoding="utf-8"))
    assert data["sheet"] == "20261214-145816-witch-20" and data["summary"] == "Résistances trop basses."
    assert [a["id"] for a in data["advice"]] == [1, 2]
    assert data["advice"][1]["status"] is None and data["advice"][1]["priority"] == 1


async def test_advice_without_a_measured_gain_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("POB_MCP_DATA_DIR", str(tmp_path))
    with pytest.raises(ToolError, match="Retirer les minions"):
        await _save(
            summary="x",
            advice=[
                {"title": "Monter Spark", "gains": {"TotalDPS": 3}},
                {"title": "Retirer les minions", "kind": "gem", "gains": {}},
            ],
        )
    assert not (tmp_path / "advice").exists()


async def test_no_folder_or_no_advice_is_refused(tmp_path, monkeypatch):
    monkeypatch.delenv("POB_MCP_DATA_DIR", raising=False)
    with pytest.raises(ToolError):
        await _save(summary="x", advice=[{"title": "abc", "gains": {"Life": 1}}])
    monkeypatch.setenv("POB_MCP_DATA_DIR", str(tmp_path))
    with pytest.raises(ToolError):
        await _save(summary="x", advice=[])


class _Tree:
    """Node 3894 is 3 steps away (path 3894, 2, 1), 7 is allocated, 99 is unknown."""

    async def call(self, method, params=None):
        assert method == "node_paths"
        known = {
            3894: {"known": True, "allocated": False, "reachable": True, "path": [3894, 2, 1]},
            5: {"known": True, "allocated": False, "reachable": True, "path": [5, 1]},
            7: {"known": True, "allocated": True, "reachable": True, "path": []},
        }
        return {"nodes": [{"id": i, **known.get(i, {"known": False})} for i in params["ids"]]}


async def test_a_far_passive_gets_its_whole_path():
    advice = [Advice(title="Eldritch Will", kind="passive", gains={"Life": 82}, take_nodes=[3894, 5])]
    assert await complete_paths(_Tree(), advice) == []
    assert advice[0].take_nodes == [3894, 2, 1, 5] and advice[0].cost == "4 points"


async def test_unknown_allocated_or_unrefundable_passives_are_reported():
    advice = [
        Advice(title="Take A", gains={"Life": 1}, take_nodes=[99]),
        Advice(title="Take B", gains={"Life": 1}, take_nodes=[7]),
        Advice(title="Drop C", gains={"Life": 1}, drop_nodes=[5]),
    ]
    problems = await complete_paths(_Tree(), advice)
    assert len(problems) == 3 and "does not exist" in problems[0]
    assert "already allocated" in problems[1] and "not allocated" in problems[2]


async def test_calls_close_together_add_to_the_same_list(tmp_path, monkeypatch):
    monkeypatch.setenv("POB_MCP_DATA_DIR", str(tmp_path))
    await _save(summary="Premier.", advice=[{"title": "Monter Spark", "gains": {"TotalDPS": 3}}])
    await _save(summary="Bilan complet.", advice=[{"title": "Prendre Melding", "gains": {"EnergyShield": 99}}])
    [saved] = (tmp_path / "advice").glob("*.json")
    data = json.loads(saved.read_text(encoding="utf-8"))
    assert data["summary"] == "Bilan complet."
    assert [(a["id"], a["title"]) for a in data["advice"]] == [(1, "Monter Spark"), (2, "Prendre Melding")]
    await _save(summary="Nouvelle.", advice=[{"title": "Autre chose", "gains": {"Life": 5}}], new_list=True)
    assert len(list((tmp_path / "advice").glob("*.json"))) == 2
