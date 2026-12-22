"""Rules of the Lua bridge, against a real engine shared by the module."""

from __future__ import annotations

import os

import pytest
import pytest_asyncio
from support import LUAJIT, POB, SKIP_REASON, TREE_QUESTS, tree_quests_only

from pob_mcp.bridge import BridgeError, BridgeProcess
from pob_mcp.locate import locate_pob

pytestmark = [pytest.mark.skipif(bool(SKIP_REASON), reason=SKIP_REASON), pytest.mark.asyncio(loop_scope="module")]

data_quests_only = pytest.mark.skipif(TREE_QUESTS, reason="quest rewards are tree nodes in this PoB")

SPIRIT_NODE = 55625  # free quest reward without options
TATTOO_NODE = 61559  # free choice: Intelligence (first) or Cold tattoo
INTELLIGENCE, COLD = 29191, 37405
JUSTICE_NODE = 64768  # choice with two options of the same name
OTHER_ASCENDANCY_NODE = 18158  # Infernalist, unreachable for a new Ranger
FREE_UNREACHABLE_NODE = 8415  # Sanguimancy: free, but a Blood Mage node

RING = "Rarity: RARE\nTest Ring\nIron Ring\n--------\n+50 to maximum Life\n"
ODD_MOD = "Grants 900% increased Banana Damage"


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def engine():
    proc = BridgeProcess(POB, LUAJIT)
    await proc.start()
    yield proc
    await proc.stop()


@pytest_asyncio.fixture(loop_scope="module")
async def bridge(engine):
    await engine.call("new_build", {"name": "rules test"})
    return engine


async def _fails(bridge, method: str, params: dict) -> str:
    with pytest.raises(BridgeError) as caught:
        await bridge.call(method, params)
    return str(caught.value)


async def _config(bridge) -> dict:
    return (await bridge.call("get_config"))["config"]


async def _stat(bridge, key: str):
    return (await bridge.call("get_stats", {"fields": [key]}))["stats"][key]


async def _item_count(bridge) -> int:
    return (await bridge.call("save_build_xml"))["xml"].count("<Item ")


async def _allocated(bridge) -> set[int]:
    return set((await bridge.call("get_tree_state"))["allocatedNodes"])


async def _far_notable(bridge) -> dict:
    nodes = (await bridge.call("search_tree", {"type": "Notable", "ascendancyName": False, "limit": 3000}))["nodes"]
    return next(n for n in nodes if (n["pathCost"] or 0) >= 3)


async def _add_fireball(bridge) -> None:
    gems = (await bridge.call("list_gems", {"query": "fireball", "onlySupports": False, "limit": 500}))["gems"]
    fireball = next(g for g in gems if g["name"] == "Fireball")
    await bridge.call("add_socket_group", {"label": "main"})
    await bridge.call("add_gem", {"groupIndex": 1, "gemId": fireball["gemId"], "level": 20, "quality": 0})


# Items


@pytest.mark.parametrize("slot, message", [("Nose", "unknown slot Nose"), ("Body Armour", "cannot go in Body Armour")])
async def test_it_should_refuse_an_item_for_a_wrong_slot_without_changing_the_build(bridge, slot, message):
    before = await _item_count(bridge)

    error = await _fails(bridge, "equip_item_raw", {"text": RING, "slot": slot})

    assert message in error
    assert await _item_count(bridge) == before


async def test_it_should_name_the_valid_slots_when_an_item_cannot_go_in_one(bridge):
    error = await _fails(bridge, "equip_item_raw", {"text": RING, "slot": "Body Armour"})

    assert "Ring 1" in error


async def test_it_should_report_the_item_mods_it_could_not_read(bridge):
    result = await bridge.call("equip_item_raw", {"text": RING + ODD_MOD + "\n"})

    assert result["unrecognisedMods"] == [ODD_MOD]


async def test_it_should_report_no_unread_mods_for_a_fully_read_item(bridge):
    result = await bridge.call("equip_item_raw", {"text": RING})

    assert result["unrecognisedMods"] == []


async def test_it_should_describe_an_item_applied_as_a_change(bridge):
    result = await bridge.call("apply_change", {"change": {"type": "item", "text": RING + ODD_MOD + "\n"}})

    assert result.items() >= {"slot": "Ring 1", "unrecognisedMods": [ODD_MOD]}.items()
    assert result["applied"] and "Test Ring" in result["itemName"]


# Config


def _set_config(var, value, path: str) -> tuple[str, dict]:
    if path == "set_config":
        return "set_config", {"var": var, "value": value}
    return "apply_change", {"change": {"type": "config", "var": var, "value": value}}


@pytest.mark.parametrize("path", ["set_config", "apply_change"])
async def test_it_should_refuse_an_unknown_config_option(bridge, path):
    error = await _fails(bridge, *_set_config("noSuchOption", True, path))

    assert "unknown config option noSuchOption; see list_config_options" in error
    assert "noSuchOption" not in await _config(bridge)


@pytest.mark.parametrize("path", ["set_config", "apply_change"])
@pytest.mark.parametrize(
    "var, value",
    [
        ("conditionMoving", "yes"),
        ("multiplierRage", "many"),
        ("enemyPhysicalReduction", 1.5),
        ("linkedSourceRate", True),
        ("resistancePenalty", -15),
    ],
)
async def test_it_should_refuse_a_config_value_of_the_wrong_type(bridge, path, var, value):
    before = await _config(bridge)

    error = await _fails(bridge, *_set_config(var, value, path))

    assert f"invalid value for {var}" in error
    assert await _config(bridge) == before


async def test_it_should_name_the_accepted_values_of_a_list_option(bridge):
    error = await _fails(bridge, "set_config", {"var": "resistancePenalty", "value": -15})

    assert "-10" in error and "-60" in error


async def test_it_should_store_a_list_value_sent_as_text_with_its_own_type(bridge):
    result = await bridge.call("set_config", {"var": "resistancePenalty", "value": "-10"})

    assert result == {"ok": True, "var": "resistancePenalty", "value": -10}
    assert (await _config(bridge))["resistancePenalty"] == -10


async def test_it_should_reset_an_option_to_pob_s_default_when_no_value_is_given(bridge):
    await bridge.call("set_config", {"var": "resistancePenalty", "value": -10})

    result = await bridge.call("set_config", {"var": "resistancePenalty"})

    assert result["value"] == -60
    assert (await _config(bridge))["resistancePenalty"] == -60


async def test_it_should_keep_custom_mods_after_saving_and_reloading(bridge):
    life = await _stat(bridge, "Life")
    await bridge.call("set_config", {"var": "customMods", "value": "+100 to maximum Life"})
    boosted = await _stat(bridge, "Life")
    saved = await bridge.call("save_build_xml")

    await bridge.call("load_build_xml", saved)

    assert boosted > life
    assert await _stat(bridge, "Life") == boosted


async def test_it_should_replace_custom_mods_on_a_second_call(bridge):
    await bridge.call("set_config", {"var": "customMods", "value": "+40 to maximum Life"})
    alone = await _stat(bridge, "Life")
    await bridge.call("set_config", {"var": "customMods", "value": "+100 to maximum Life"})

    await bridge.call("set_config", {"var": "customMods", "value": "+40 to maximum Life"})

    assert await _stat(bridge, "Life") == alone


async def test_it_should_remove_custom_mods_when_no_value_is_given(bridge):
    life = await _stat(bridge, "Life")
    await bridge.call("set_config", {"var": "customMods", "value": "+100 to maximum Life"})

    await bridge.call("set_config", {"var": "customMods"})

    assert await _stat(bridge, "Life") == life


async def test_it_should_refuse_an_unknown_main_skill_group(bridge):
    before = (await bridge.call("get_character"))["mainSocketGroup"]

    error = await _fails(bridge, "set_main_skill", {"index": 7})

    assert "unknown socket group index 7" in error
    assert (await bridge.call("get_character"))["mainSocketGroup"] == before


async def _xml(bridge) -> str:
    return (await bridge.call("save_build_xml"))["xml"]


GEM = {"groupIndex": 1, "level": 20, "quality": 0}


@pytest.mark.parametrize(
    "method, params",
    [
        ("add_gem", GEM | {"gemId": "Metadata/Items/Gems/NoSuchGem"}),
        ("add_gem", GEM | {"skillId": "NoSuchSkill"}),
        ("add_gem", GEM),
        ("add_gem", GEM | {"skillId": "FireballPlayer", "level": 0}),
        ("set_gem", GEM | {"gemIndex": 1, "level": 1.5}),
        ("set_gem", GEM | {"gemIndex": 1, "quality": -1}),
        ("select_class", {"classId": 99}),
        ("select_class", {"ascendClassId": 99}),
        ("select_class", {"secondaryAscendClassId": 99}),
        ("add_socket_group", {"slot": "Nose"}),
    ],
    ids=[
        "unknown-gem", "unknown-skill", "no-gem", "level-0", "fractional-level", "negative-quality",
        "unknown-class", "unknown-ascendancy", "unknown-secondary", "unknown-slot",
    ],
)
async def test_it_should_refuse_bad_input_without_changing_the_build(bridge, method, params):
    await _add_fireball(bridge)
    # A reload rewrites parts of the XML once; a rollback by reload must compare equal.
    await bridge.call("load_build_xml", await bridge.call("save_build_xml"))
    before = await _xml(bridge)

    await _fails(bridge, method, params)

    assert await _xml(bridge) == before


# Skills


async def _witch(bridge) -> None:
    classes = (await bridge.call("list_classes"))["classes"]
    await bridge.call("select_class", {"classId": next(c["id"] for c in classes if c["name"] == "Witch")})
    await bridge.call("set_progress", {"act": 2, "level": 40})


async def _add_skill(bridge, name: str) -> int:
    gems = (await bridge.call("list_gems", {"query": name, "onlySupports": False, "limit": 500}))["gems"]
    index = (await bridge.call("add_socket_group", {"label": name}))["groupIndex"]
    gem_id = next(g["gemId"] for g in gems if g["name"] == name)
    await bridge.call("add_gem", {"groupIndex": index, "gemId": gem_id, "level": 10, "quality": 0})
    return index


@pytest.mark.parametrize("name", ["Essence Drain", "Contagion"])
async def test_it_should_activate_a_skill_with_a_global_effect(bridge, name):
    await _witch(bridge)

    await _add_skill(bridge, name)

    assert (await _stat(bridge, "ManaCost") or 0) > 0


async def test_it_should_keep_a_global_effect_skill_active_after_saving_and_reloading(bridge):
    await _witch(bridge)
    unarmed = await _stat(bridge, "TotalDPS")
    await _add_skill(bridge, "Essence Drain")

    await bridge.call("load_build_xml", await bridge.call("save_build_xml"))

    assert (await _stat(bridge, "ManaCost") or 0) > 0
    assert await _stat(bridge, "TotalDPS") != unarmed


async def test_it_should_refuse_a_partial_gem_name_that_matches_several(bridge):
    before = await _xml(bridge)

    error = await _fails(bridge, "apply_change", {"change": {"type": "skill", "gem": "ball"}})

    assert "Fireball" in error or error.count(",") >= 2
    assert await _xml(bridge) == before


async def test_it_should_move_the_main_skill_when_its_group_is_removed(bridge):
    await _add_skill(bridge, "Fireball")
    await _add_skill(bridge, "Contagion")
    await bridge.call("set_main_skill", {"index": 1})

    await bridge.call("apply_change", {"change": {"type": "remove_skill", "group": 1}})

    assert (await bridge.call("get_stats"))["assumptions"]["mainSkill"] == "Contagion"


async def test_it_should_refuse_to_remove_the_only_active_skill(bridge):
    await _add_skill(bridge, "Fireball")
    before = await _xml(bridge)

    await _fails(bridge, "apply_change", {"change": {"type": "remove_skill", "group": 1}})

    assert await _xml(bridge) == before


async def test_it_should_name_the_skill_pob_calculates_as_the_main_one(bridge):
    index = await _add_skill(bridge, "Fireball")
    gems = (await bridge.call("list_gems", {"query": "Spark", "onlySupports": False}))["gems"]
    spark = next(g["gemId"] for g in gems if g["name"] == "Spark")
    await bridge.call("add_gem", {"groupIndex": index, "gemId": spark, "level": 10, "quality": 0})
    saved = await bridge.call("save_build_xml")
    assert 'mainActiveSkill="1"' in saved["xml"]

    await bridge.call("load_build_xml", saved | {"xml": saved["xml"].replace('mainActiveSkill="1"', 'mainActiveSkill="2"')})

    assert (await bridge.call("get_stats"))["assumptions"]["mainSkill"] == "Spark"


async def test_it_should_include_the_custom_mods_in_the_config(bridge):
    await bridge.call("set_config", {"var": "customMods", "value": "+40 to maximum Life"})

    assert (await _config(bridge))["customMods"] == "+40 to maximum Life"


# Skill parts

DOT = "Damage over Time"


async def _essence_drain(bridge) -> None:
    await _witch(bridge)
    await _add_skill(bridge, "Essence Drain")


async def _active_gem(bridge) -> dict:
    [group] = (await bridge.call("get_skills"))["socketGroups"]
    return group["gems"][0]


async def test_it_should_list_the_parts_of_a_skill_and_the_chosen_one(bridge):
    await _essence_drain(bridge)

    gem = await _active_gem(bridge)

    assert gem["parts"] == [{"index": 1, "label": "Projectile"}, {"index": 2, "label": DOT}]
    assert gem["part"] == 1


@pytest.mark.parametrize("part", [2, "damage over TIME"])
async def test_it_should_choose_a_skill_part_by_index_or_label(bridge, part):
    await _essence_drain(bridge)

    await bridge.call("set_main_skill", {"index": 1, "part": part})

    assert (await _active_gem(bridge))["part"] == 2


@pytest.mark.parametrize("skill, part", [("Essence Drain", "Banana"), ("Essence Drain", 3), ("Contagion", 1)])
async def test_it_should_refuse_a_part_the_skill_does_not_have(bridge, skill, part):
    await _witch(bridge)
    await _add_skill(bridge, skill)
    await bridge.call("load_build_xml", await bridge.call("save_build_xml"))
    before = await _xml(bridge)

    await _fails(bridge, "set_main_skill", {"index": 1, "part": part})

    assert await _xml(bridge) == before


@pytest.mark.parametrize(
    "skill, part, others", [("Essence Drain", "Projectile", [DOT]), ("Contagion", None, [])]
)
async def test_it_should_state_which_skill_part_the_numbers_cover(bridge, skill, part, others):
    await _witch(bridge)
    await _add_skill(bridge, skill)

    assumptions = (await bridge.call("get_stats"))["assumptions"]

    assert (assumptions["mainSkillPart"], assumptions["mainSkillOtherParts"]) == (part, others)


@pytest.mark.parametrize("part, has_damage_over_time", [("Projectile", False), (DOT, True)])
async def test_it_should_count_damage_over_time_only_for_that_part(bridge, part, has_damage_over_time):
    await _essence_drain(bridge)

    await bridge.call("set_main_skill", {"index": 1, "part": part})

    assert ((await _stat(bridge, "TotalDotDPS") or 0) > 0) is has_damage_over_time


async def test_it_should_keep_the_chosen_skill_part_after_saving_and_reloading(bridge):
    await _essence_drain(bridge)
    await bridge.call("set_main_skill", {"index": 1, "part": 2})

    await bridge.call("load_build_xml", await bridge.call("save_build_xml"))

    assert (await bridge.call("get_stats"))["assumptions"]["mainSkillPart"] == DOT


# Item slots

JEWEL = "Rarity: RARE\nTest Jewel\nRuby\n--------\n+10 to maximum Life\n"


@pytest.mark.parametrize("path", ["equip_item_raw", "apply_change"])
async def test_it_should_put_an_item_in_the_first_empty_slot_that_takes_it(bridge, path):
    await bridge.call("equip_item_raw", {"text": RING})
    params = {"text": RING} if path == "equip_item_raw" else {"change": {"type": "item", "text": RING}}

    result = await bridge.call(path, params)

    assert result["slot"] == "Ring 2"


@pytest.mark.parametrize("slot", [None, "unallocated socket"])
async def test_it_should_refuse_a_jewel_without_an_allocated_socket(bridge, slot):
    params = {"text": JEWEL}
    if slot:
        slots = (await bridge.call("list_slots"))["slots"]
        params["slot"] = next(s["slot"] for s in slots if s["slot"].startswith("Jewel"))
    before = await _xml(bridge)

    await _fails(bridge, "equip_item_raw", params)

    assert await _xml(bridge) == before


# Hidden slots

CHARM = "Rarity: MAGIC\nThawing Charm\n--------\n"
CLUB = "Rarity: RARE\nTest Stick\nWooden Club\n--------\n+10 to maximum Life\n"


async def test_it_should_replace_the_first_ring_when_a_third_one_is_equipped(bridge):
    await bridge.call("equip_item_raw", {"text": RING})
    await bridge.call("equip_item_raw", {"text": RING})

    result = await bridge.call("equip_item_raw", {"text": RING})

    assert result["slot"] == "Ring 1"


@pytest.mark.parametrize("text, slot", [(RING, "Ring 3"), (CHARM, "Charm 3")], ids=["third-ring", "charm-over-limit"])
async def test_it_should_refuse_a_slot_the_build_does_not_have(bridge, text, slot):
    before = await _xml(bridge)

    await _fails(bridge, "equip_item_raw", {"text": text, "slot": slot})

    assert await _xml(bridge) == before


async def test_it_should_not_list_a_slot_the_build_does_not_have(bridge):
    slots = [s["slot"] for s in (await bridge.call("list_slots"))["slots"]]

    assert "Ring 2" in slots and "Ring 3" not in slots


async def test_it_should_accept_the_inactive_weapon_set_when_asked(bridge):
    result = await bridge.call("equip_item_raw", {"text": CLUB, "slot": "Weapon 1 Swap"})

    assert result["slot"] == "Weapon 1 Swap"


@tree_quests_only
async def test_it_should_refuse_to_remove_a_passive_by_an_option_that_is_not_chosen(bridge):
    await bridge.call("alloc_node", {"id": TATTOO_NODE, "option": INTELLIGENCE})
    before = await _xml(bridge)
    change = {"type": "remove_passive", "node": "Cold Tattoo of Tasalio"}

    await _fails(bridge, "apply_change", {"change": change})

    assert await _xml(bridge) == before


# Choice nodes by name


@tree_quests_only
@pytest.mark.parametrize("name", ["Tattoo of Tasalio", "Cold Tattoo of Tasalio"])
async def test_it_should_find_a_choice_node_by_name_after_an_option_was_chosen(bridge, name):
    await bridge.call("alloc_node", {"id": TATTOO_NODE, "option": INTELLIGENCE})
    change = {"type": "remove_passive", "node": "Intelligence Tattoo of Tasalio" if name.startswith("Cold") else name}
    if name.startswith("Cold"):
        await bridge.call("alloc_node", {"id": TATTOO_NODE, "option": COLD})
        change["node"] = name

    await bridge.call("apply_change", {"change": change})

    assert TATTOO_NODE not in await _allocated(bridge)


@tree_quests_only
async def test_it_should_describe_the_option_taken_in_the_applied_text(bridge):
    change = {"type": "passive", "node": "Tattoo of Tasalio", "option": COLD}

    result = await bridge.call("apply_change", {"change": change})

    assert "Cold Tattoo of Tasalio" in result["applied"]


# Quest rewards


async def test_it_should_list_quest_rewards_on_the_build_sheet(bridge):
    sheet = await bridge.call("build_sheet")

    assert sheet["quests"]


@data_quests_only
async def test_it_should_keep_data_quest_options_as_text(bridge):
    quests = (await bridge.call("build_sheet"))["quests"]

    options = [o for q in quests for o in q["options"]]

    assert options and all(isinstance(o, str) for o in options)


@tree_quests_only
async def test_it_should_describe_an_untaken_tree_reward(bridge):
    quests = (await bridge.call("build_sheet"))["quests"]

    [entry] = [q for q in quests if q["nodeId"] == SPIRIT_NODE]

    assert len(quests) == 19
    assert entry == {
        "nodeId": SPIRIT_NODE, "quest": "Gemcrust Skull", "reward": "+40 to Spirit", "options": [], "points": 0,
        "taken": False, "chosen": None, "act": None, "chapter": None, "area": None, "areaLevel": None,
    }


@tree_quests_only
async def test_it_should_show_the_chosen_option_under_the_quest_s_own_name(bridge):
    await bridge.call("alloc_node", {"id": TATTOO_NODE, "option": COLD})

    quests = (await bridge.call("build_sheet"))["quests"]

    [entry] = [q for q in quests if q["nodeId"] == TATTOO_NODE]
    assert (entry["quest"], entry["taken"], entry["reward"]) == ("Tattoo of Tasalio", True, None)
    assert entry["chosen"]["effectId"] == COLD
    assert [o["effectId"] for o in entry["options"]] == [INTELLIGENCE, COLD]


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def analysis(engine):
    await engine.call("new_build", {"name": "rules test"})
    before = await _allocated(engine)
    raw = await engine.call("analyze_build", {"maxCost": 2, "limit": 3}, timeout=120)
    return raw, before, await _allocated(engine)


async def test_it_should_measure_the_uncounted_quest_rewards(analysis):
    raw, _, _ = analysis

    assert raw["quests"]


async def test_it_should_leave_the_tree_as_it_was_after_an_analysis(analysis):
    _, before, after = analysis

    assert after == before


@tree_quests_only
async def test_it_should_measure_each_option_of_a_choice_reward(analysis):
    raw, _, _ = analysis

    options = [q["option"]["effectId"] for q in raw["quests"] if q["nodeId"] == TATTOO_NODE]

    assert options == [INTELLIGENCE, COLD]


@tree_quests_only
async def test_it_should_list_every_untaken_reward_even_without_gains(analysis):
    raw, _, _ = analysis

    assert len({q["nodeId"] for q in raw["quests"]}) == 19


@tree_quests_only
async def test_it_should_keep_quest_nodes_out_of_the_passive_ranking(analysis):
    raw, _, _ = analysis

    assert not {p["id"] for p in raw["passives"]} & {SPIRIT_NODE, TATTOO_NODE, JUSTICE_NODE}


def _without_quests(tmp_path):
    """A copy (by links) of this PoB whose tree flags no quest reward."""
    root = POB.src_dir.parent
    changed = POB.src_dir / "TreeData" / "1_0" / "tree.lua"

    def mirror(real, copy):
        copy.mkdir()
        for entry in real.iterdir():
            if entry == changed:
                (copy / entry.name).write_text(entry.read_text().replace("isQuestReward", "isNotAReward"))
            elif entry in changed.parents:
                mirror(entry, copy / entry.name)
            else:
                os.symlink(entry, copy / entry.name)

    mirror(root, tmp_path / "pob")
    return locate_pob(source_dir=str(tmp_path / "pob"))


@tree_quests_only
@pytest.mark.parametrize("method", ["build_sheet", "analyze_build"])
async def test_it_should_say_why_quests_are_missing_when_pob_has_none(tmp_path, method):
    proc = BridgeProcess(_without_quests(tmp_path), LUAJIT)
    await proc.start()
    await proc.call("new_build", {"name": "rules test"})

    result = await proc.call(method, {"maxCost": 1, "limit": 1}, timeout=120)
    await proc.stop()

    assert result["quests"] is None
    assert isinstance(result["questsError"], str)


# Choice nodes


@tree_quests_only
@pytest.mark.parametrize("option", [COLD, "cold tattoo of TASALIO"])
async def test_it_should_allocate_the_requested_option(bridge, option):
    result = await bridge.call("alloc_node", {"id": TATTOO_NODE, "option": option})

    assert result["chosen"]["effectId"] == COLD
    assert result["chosen"]["name"] == "Cold Tattoo of Tasalio" and result["chosen"]["stats"]


@tree_quests_only
async def test_it_should_take_the_first_option_when_none_is_given(bridge):
    result = await bridge.call("alloc_node", {"id": TATTOO_NODE})

    assert result["chosen"]["effectId"] == INTELLIGENCE


@tree_quests_only
async def test_it_should_change_the_option_of_an_allocated_choice(bridge):
    await bridge.call("alloc_node", {"id": TATTOO_NODE, "option": INTELLIGENCE})
    cold = await _stat(bridge, "ColdResist")

    result = await bridge.call("alloc_node", {"id": TATTOO_NODE, "option": COLD})

    assert result["chosen"]["effectId"] == COLD
    assert await _stat(bridge, "ColdResist") == cold + 5


@pytest.mark.parametrize("path", ["alloc_node", "apply_change"])
@tree_quests_only
async def test_it_should_refuse_an_unknown_option_listing_the_real_ones(bridge, path):
    params = {"id": TATTOO_NODE, "option": "Banana"}
    if path == "apply_change":
        params = {"change": {"type": "passive", "node": TATTOO_NODE, "option": "Banana"}}

    error = await _fails(bridge, path, params)

    assert "Cold Tattoo of Tasalio" in error and "Intelligence Tattoo of Tasalio" in error
    assert TATTOO_NODE not in await _allocated(bridge)


@tree_quests_only
async def test_it_should_refuse_an_option_name_shared_by_two_options(bridge):
    error = await _fails(bridge, "alloc_node", {"id": JUSTICE_NODE, "option": "Goddess of Justice"})

    assert "ambiguous option" in error and "37114" in error and "57480" in error
    assert JUSTICE_NODE not in await _allocated(bridge)


@tree_quests_only
async def test_it_should_refuse_an_option_for_a_node_without_options(bridge):
    error = await _fails(bridge, "alloc_node", {"id": SPIRIT_NODE, "option": "anything"})

    assert "has no options" in error
    assert SPIRIT_NODE not in await _allocated(bridge)


@tree_quests_only
async def test_it_should_accept_an_option_for_a_passive_change(bridge):
    cold = await _stat(bridge, "ColdResist")

    await bridge.call("apply_change", {"change": {"type": "passive", "node": TATTOO_NODE, "option": COLD}})

    assert await _stat(bridge, "ColdResist") == cold + 5


async def test_it_should_refuse_to_allocate_an_allocated_node_again(bridge):
    node = await _far_notable(bridge)
    await bridge.call("alloc_node", {"id": node["id"]})

    error = await _fails(bridge, "alloc_node", {"id": node["id"]})

    assert "already allocated" in error


async def test_it_should_refuse_a_node_without_a_path(bridge):
    error = await _fails(bridge, "alloc_node", {"id": OTHER_ASCENDANCY_NODE})

    assert "cannot be reached" in error
    assert OTHER_ASCENDANCY_NODE not in await _allocated(bridge)


@tree_quests_only
async def test_it_should_report_no_cost_for_a_free_node_in_node_info(bridge):
    assert (await bridge.call("node_info", {"id": SPIRIT_NODE}))["pathCost"] == 0


@tree_quests_only
async def test_it_should_report_no_cost_for_a_free_node_in_node_path_cost(bridge):
    assert (await bridge.call("node_path_cost", {"id": SPIRIT_NODE}))["cost"] == 0


@tree_quests_only
async def test_it_should_report_no_cost_for_a_free_node_in_tree_search(bridge):
    nodes = (await bridge.call("search_tree", {"query": "Gemcrust Skull"}))["nodes"]

    assert [n["pathCost"] for n in nodes if n["id"] == SPIRIT_NODE] == [0]


async def test_it_should_report_no_path_cost_for_a_free_node_without_a_path(bridge):
    assert (await bridge.call("node_info", {"id": FREE_UNREACHABLE_NODE}))["pathCost"] is None


@tree_quests_only
async def test_it_should_list_the_options_of_a_choice_node(bridge):
    options = (await bridge.call("node_info", {"id": TATTOO_NODE}))["options"]

    assert [(o["effectId"], o["name"]) for o in options] == [
        (INTELLIGENCE, "Intelligence Tattoo of Tasalio"),
        (COLD, "Cold Tattoo of Tasalio"),
    ]


async def test_it_should_list_no_options_for_a_plain_node(bridge):
    node = await _far_notable(bridge)

    assert (await bridge.call("node_info", {"id": node["id"]}))["options"] == []


# Passive points


@pytest.mark.parametrize("method", ["get_tree_state", "alloc_node", "dealloc_node", "passive", "remove_passive"])
async def test_it_should_report_points_without_a_budget_while_the_level_is_automatic(bridge, method):
    node = await _far_notable(bridge)
    if method in ("dealloc_node", "remove_passive"):
        await bridge.call("alloc_node", {"id": node["id"]})
    params = {"id": node["id"]}
    name = method
    if method in ("passive", "remove_passive"):
        name, params = "apply_change", {"change": {"type": method, "node": node["id"]}}

    result = await bridge.call(name, params)

    assert result["points"].items() >= {"available": None, "overBudget": False, "levelAuto": True}.items()
    assert "warning" not in result


async def test_it_should_count_the_points_a_path_uses(bridge):
    node = await _far_notable(bridge)
    before = (await bridge.call("get_tree_state"))["points"]["used"]

    result = await bridge.call("alloc_node", {"id": node["id"]})

    assert result["points"]["used"] == before + node["pathCost"]


async def test_it_should_derive_the_available_points_from_a_fixed_level(bridge):
    await bridge.call("set_progress", {"act": 1, "level": 50})

    points = (await bridge.call("get_tree_state"))["points"]

    assert points["levelAuto"] is False
    assert 49 <= points["available"] <= 49 + 30


async def test_it_should_allow_going_over_budget_with_a_warning_about_quest_points(bridge):
    await bridge.call("set_progress", {"act": 1, "level": 1})
    node = await _far_notable(bridge)

    result = await bridge.call("alloc_node", {"id": node["id"]})

    assert result["points"]["overBudget"] is True
    assert "quest" in result["warning"].lower()
    assert node["id"] in await _allocated(bridge)


# Assumptions and progress


async def test_it_should_state_the_assumptions_behind_the_stats(bridge):
    assumptions = (await bridge.call("get_stats"))["assumptions"]

    assert assumptions.items() >= {
        "levelAuto": True, "resistancePenalty": -60, "campaignStage": "Endgame (-60%)", "mainSkill": None
    }.items()
    assert isinstance(assumptions["enemy"], str) and "level" in assumptions


async def test_it_should_name_the_main_skill_in_the_assumptions(bridge):
    await _add_fireball(bridge)

    assert (await bridge.call("get_stats"))["assumptions"]["mainSkill"] == "Fireball"


async def test_it_should_list_requested_stats_it_does_not_have(bridge):
    result = await bridge.call("get_stats", {"fields": ["Life", "NoSuchStat"]})

    assert list(result["stats"]) == ["Life"]
    assert result["missingFields"] == ["NoSuchStat"]


async def test_it_should_report_no_missing_fields_when_none_are_requested(bridge):
    assert (await bridge.call("get_stats"))["missingFields"] == []


@pytest.mark.parametrize("act, stage", [(2, "Act 2 (-10%)"), ("endgame", "Endgame (-60%)")])
async def test_it_should_set_the_campaign_stage(bridge, act, stage):
    result = await bridge.call("set_progress", {"act": act})

    assert result["ok"] is True
    assert result["assumptions"]["campaignStage"] == stage
    assert result["assumptions"]["levelAuto"] is True


@pytest.mark.parametrize("boss, label", [(True, "Standard Boss"), (False, "No")])
async def test_it_should_set_the_enemy_from_the_boss_flag(bridge, boss, label):
    result = await bridge.call("set_progress", {"act": 1, "boss": boss})

    assert result["assumptions"]["enemy"] == label


@pytest.mark.parametrize("params", [{"act": 7}, {"act": "later"}, {"act": 1, "level": 101}, {"act": 1, "level": 0}])
async def test_it_should_refuse_invalid_progress_without_changing_the_build(bridge, params):
    before = (await bridge.call("get_stats"))["assumptions"]

    error = await _fails(bridge, "set_progress", params)

    assert "unknown method" not in error
    assert (await bridge.call("get_stats"))["assumptions"] == before


async def test_it_should_keep_the_chosen_level_after_saving_and_reloading(bridge):
    await bridge.call("set_progress", {"act": 2, "level": 23})
    saved = await bridge.call("save_build_xml")

    await bridge.call("load_build_xml", saved)

    assert (await bridge.call("get_stats"))["assumptions"].items() >= {"level": 23, "levelAuto": False}.items()


# Sanity check


async def _resistance_warnings(bridge) -> list[str]:
    return [w for w in (await bridge.call("sanity_check"))["warnings"] if "Resist" in w]


async def test_it_should_warn_below_the_cap_in_endgame_naming_the_stage(bridge):
    warnings = await _resistance_warnings(bridge)

    assert len(warnings) == 3 and all("Endgame" in w and "75" in w for w in warnings)


async def test_it_should_not_warn_about_non_negative_resistances_during_the_campaign(bridge):
    await bridge.call("set_config", {"var": "resistancePenalty", "value": 0})

    assert await _resistance_warnings(bridge) == []


async def test_it_should_name_the_stage_in_a_negative_resistance_warning(bridge):
    await bridge.call("set_config", {"var": "resistancePenalty", "value": -20})

    warnings = await _resistance_warnings(bridge)

    assert len(warnings) == 3 and all("Act 3" in w for w in warnings)


async def test_it_should_name_the_stage_in_a_chaos_resistance_warning(bridge):
    await bridge.call("set_config", {"var": "resistancePenalty", "value": 0})
    await bridge.call("set_config", {"var": "customMods", "value": "-20% to Chaos Resistance"})

    [warning] = await _resistance_warnings(bridge)

    assert "Chaos" in warning and "Act 1" in warning


# Specs


@pytest.mark.parametrize("active, deleted, expected", [(2, 1, "B"), (3, 1, "C"), (2, 2, "A"), (3, 3, "B")])
async def test_it_should_keep_the_right_spec_active_after_deleting_one(bridge, active, deleted, expected):
    await bridge.call("rename_spec", {"index": 1, "title": "A"})
    for title in ("B", "C"):
        await bridge.call("create_spec", {"title": title})
    await bridge.call("select_spec", {"index": active})

    await bridge.call("delete_spec", {"index": deleted})

    specs = (await bridge.call("list_specs"))["specs"]
    assert [s["title"] for s in specs if s["active"]] == [expected]


# Stable ordering


async def test_it_should_search_the_tree_cheapest_first_before_applying_the_limit(bridge):
    every = (await bridge.call("search_tree", {"type": "Notable", "limit": 100000}))["nodes"]
    ordered = sorted(every, key=lambda n: (n["pathCost"] is None, n["pathCost"] or 0, n["id"]))

    limited = (await bridge.call("search_tree", {"type": "Notable", "limit": 5}))["nodes"]

    assert limited == ordered[:5]


@pytest.mark.parametrize("extra, truncated", [(-1, True), (0, False)])
async def test_it_should_report_the_total_and_truncate_only_when_more_exist(bridge, extra, truncated):
    total = len((await bridge.call("search_tree", {"type": "Keystone", "limit": 100000}))["nodes"])

    result = await bridge.call("search_tree", {"type": "Keystone", "limit": total + extra})

    assert (result["total"], result["truncated"]) == (total, truncated)


async def test_it_should_sort_gems_by_name_before_applying_the_limit(bridge):
    every = (await bridge.call("list_gems", {"limit": 100000}))["gems"]
    ordered = sorted(every, key=lambda g: (g["name"], g["gemId"]))

    limited = (await bridge.call("list_gems", {"limit": 7}))["gems"]

    assert limited == ordered[:7]


async def test_it_should_sort_valid_supports_by_name(bridge):
    await _add_fireball(bridge)

    supports = (await bridge.call("list_valid_supports", {"groupIndex": 1}))["supports"]

    assert supports and supports == sorted(supports, key=lambda g: (g["name"], g["gemId"]))


async def test_it_should_sort_uniques_before_applying_the_limit(bridge):
    every = (await bridge.call("list_uniques_for_slot", {"slot": "Amulet", "limit": 1000}))["items"]
    ordered = sorted(every, key=lambda u: u["raw"])

    limited = (await bridge.call("list_uniques_for_slot", {"slot": "Amulet", "limit": 3}))["items"]

    assert limited == ordered[:3]


# Build name


async def test_it_should_return_the_build_name_with_the_saved_xml(bridge):
    assert (await bridge.call("save_build_xml"))["name"] == "rules test"


async def test_it_should_report_the_build_name_with_the_character(bridge):
    assert (await bridge.call("get_character"))["buildName"] == "rules test"


async def test_it_should_keep_the_build_name_after_a_refused_class_change(bridge):
    await _fails(bridge, "select_class", {"classId": 99})

    assert (await bridge.call("get_character"))["buildName"] == "rules test"
