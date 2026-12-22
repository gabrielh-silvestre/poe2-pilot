"""analyze_build: ranking of what PoB measured (the measuring itself runs in the bridge)."""

import pytest

from pob_mcp.tools_analyze import summarise

RAW = {
    "base": {"TotalDPS": 100.0, "Life": 300.0, "EnergyShield": 100.0},
    "passives": [
        {"id": 1, "name": "Far damage", "type": "Notable", "cost": 6, "stats": [], "gains": {"TotalDPS": 12.0}},
        {"id": 2, "name": "Near damage", "type": "Notable", "cost": 2, "stats": [], "gains": {"TotalDPS": 6.0}},
        {"id": 3, "name": "Life", "type": "Notable", "cost": 3, "stats": [], "gains": {"Life": 30.0}},
        {"id": 4, "name": "Nothing", "type": "Notable", "cost": 1, "stats": [], "gains": {}},
    ],
    "mainSkill": {
        "current": [{"index": 2, "name": "Rapid Casting I", "gains": {"TotalDPS": -8.0}}],
        "additions": [
            {"gemId": "a", "name": "Chain I", "gains": {"TotalDPS": 3.0}},
            {"gemId": "b", "name": "Controlled Destruction", "gains": {"TotalDPS": 9.0}},
            {"gemId": "c", "name": "Worse", "gains": {"TotalDPS": -1.0}},
            {"gemId": "d", "name": "Rakiata's Flow", "gains": {"TotalDPS": 90.0}, "lineage": True},
        ],
    },
    "quests": [
        {"chapter": "Act 1", "quest": "Beira", "var": "q", "option": None, "gains": {"Life": 0.0}},
        {"chapter": "Act 1", "quest": "Candlemass", "var": "q2", "option": None, "gains": {"Life": 20.0}},
    ],
}


def test_passives_are_ranked_per_point_and_useless_ones_dropped():
    result = summarise(RAW)
    assert [p["name"] for p in result["passives_for_damage"]] == ["Near damage", "Far damage"]
    assert [p["name"] for p in result["passives_for_defence"]] == ["Life"]


def test_supports_keep_only_real_gains():
    result = summarise(RAW)
    assert [s["name"] for s in result["main_skill_supports_to_add"]] == ["Controlled Destruction", "Chain I"]
    assert result["main_skill_supports_now"][0]["name"] == "Rapid Casting I"
    assert result["dps_key"] == "TotalDPS"
    assert [s["name"] for s in result["lineage_supports_to_add"]] == ["Rakiata's Flow"]


def test_deltas_keep_only_real_changes():
    from pob_mcp.tools_analyze import _delta

    assert _delta({"Life": 300, "TotalDPS": 80.0}, {"Life": 300, "TotalDPS": 92.4}) == {"TotalDPS": 12.4}


def test_it_should_keep_quest_rewards_that_measured_no_gain():
    result = summarise(RAW)

    assert [q["quest"] for q in result["quest_rewards_not_counted"]] == ["Beira", "Candlemass"]


@pytest.mark.parametrize("error", [None, "no quest reward data in this PoB"])
def test_it_should_carry_why_quest_rewards_are_missing(error):
    raw = RAW if error is None else RAW | {"quests": None, "questsError": error}

    result = summarise(raw)

    assert result["quest_rewards_error"] == error


def test_it_should_explain_both_ways_to_count_a_quest_reward():
    notes = summarise(RAW)["notes"]

    assert all(word in notes for word in ("set_config", "alloc_node", "nodeId", "option"))
