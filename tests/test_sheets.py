"""Build sheets written next to the exports (no PoB needed: the bridge is faked)."""

import json

import pytest

from pob_mcp import art
from pob_mcp.sheets import save_sheet


@pytest.fixture(autouse=True)
def _art_tables(monkeypatch):
    """No download: item art comes from this table."""
    tables = {
        "bases": {"Shabby Hood": "Art/2DItems/Armours/Helmets/Basetypes/HelmetDex01.dds"},
        "uniques": {"Innsmouth": "Art/2DItems/Armours/Helmets/Uniques/Innsmouth.dds"},
        "ids": {"Metadata/Items/Gems/SupportGemChain": "Art/2DItems/Gems/New/NewSupport/ChainSupportGem.dds"},
    }
    monkeypatch.setattr(art, "_tables", tables)


LAYOUT = {
    "version": "1_0",
    "nodes": [{"id": 7, "x": 0, "y": 0, "icon": "Art/2DArt/SkillIcons/passives/plusdexterity.png"}],
    "links": [],
}


class _Bridge:
    def __init__(self, reply=None, error=None):
        self.reply, self.error = reply, error
        self.layouts = 0

    async def call(self, method, params=None):
        if method == "tree_layout":
            self.layouts += 1
            return json.loads(json.dumps(LAYOUT))
        if method == "save_build_xml":
            return {"xml": "<PathOfBuilding2/>", "name": "x"}
        assert method == "build_sheet"
        if self.error:
            raise self.error
        return json.loads(json.dumps(self.reply))  # a fresh copy, like a real bridge reply


async def test_the_tree_layout_is_written_once_per_tree_version(tmp_path, monkeypatch):
    monkeypatch.setenv("POB_MCP_DATA_DIR", str(tmp_path))
    with_tree = SHEET | {"tree": {"version": "1_0", "allocated": [{"id": 7, "set": None}]}}
    bridge = _Bridge(with_tree)
    await save_sheet(bridge, {}, "import")
    await save_sheet(_Bridge(with_tree | {"name": "other"}), {}, "import")
    layout = json.loads((tmp_path / "trees" / "1_0.json").read_text(encoding="utf-8"))
    assert layout["format"] == 3 and bridge.layouts == 1
    assert layout["nodes"][0]["icon"] == "https://cdn.poe2db.tw/image/Art/2DArt/SkillIcons/passives/plusdexterity.webp"
    (tmp_path / "trees" / "1_0.json").write_text('{"version":"1_0","nodes":[],"links":[]}')
    again = _Bridge(with_tree)
    await save_sheet(again, {}, "import")
    assert again.layouts == 1  # an older file is written again


SHEET = {
    "character": {"className": "Witch", "ascendClassName": "Infernalist", "level": 42},
    "equipment": [
        {"slot": "Helmet", "name": "Innsmouth", "base": "Shabby Hood", "rarity": "UNIQUE"},
        {"slot": "Helmet", "name": "Eagle Crown", "base": "Shabby Hood", "rarity": "RARE"},
        {"slot": "Boots", "name": "Odd Boots", "base": "Unknown Boots", "rarity": "MAGIC"},
    ],
    "skills": [
        {
            "gems": [
                {"name": "Spark", "icon": "Art/2DArt/SkillIcons/SorceressSpark.dds"},
                {"name": "Chain I", "support": True, "gameId": "Metadata/Items/Gems/SupportGemChain"},
            ]
        }
    ],
}


async def test_items_and_gems_get_their_pictures(tmp_path, monkeypatch):
    monkeypatch.setenv("POB_MCP_DATA_DIR", str(tmp_path))
    path = await save_sheet(_Bridge(json.loads(json.dumps(SHEET))), {}, "import")
    sheet = json.loads(open(path, encoding="utf-8").read())
    icons = [i["icon"] for i in sheet["equipment"]]
    assert icons == [
        "https://cdn.poe2db.tw/image/Art/2DItems/Armours/Helmets/Uniques/Innsmouth.webp",
        "https://cdn.poe2db.tw/image/Art/2DItems/Armours/Helmets/Basetypes/HelmetDex01.webp",
        None,
    ]
    spark, chain = sheet["skills"][0]["gems"]
    assert spark["icon"].endswith("/SkillIcons/SorceressSpark.webp")
    assert chain["icon"].endswith("/NewSupport/ChainSupportGem.webp")


async def test_a_sheet_is_written_in_the_data_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("POB_MCP_DATA_DIR", str(tmp_path))
    path = await save_sheet(_Bridge(SHEET), {"Life": 900}, "https://pobb.in/abc")
    sheet = json.loads(open(path, encoding="utf-8").read())
    assert path.startswith(str(tmp_path / "sheets")) and path.endswith("-infernalist-42.json")
    assert sheet["name"] == "Infernalist 42" and sheet["origin"] == "https://pobb.in/abc"
    assert open(path.removesuffix(".json") + ".xml", encoding="utf-8").read() == "<PathOfBuilding2/>"
    assert sheet["stats"] == {"Life": 900} and sheet["equipment"][0]["name"] == "Innsmouth"


async def test_reloading_the_same_build_writes_no_new_sheet(tmp_path, monkeypatch):
    monkeypatch.setenv("POB_MCP_DATA_DIR", str(tmp_path))
    first = await save_sheet(_Bridge(SHEET), {"Life": 900.5}, "import")
    again = await save_sheet(_Bridge(SHEET), {"Life": 900.5}, "https://pobb.in/abc")
    assert again == first and len(list((tmp_path / "sheets").glob("*.json"))) == 1
    changed = SHEET | {"character": SHEET["character"] | {"level": 43}}
    other = await save_sheet(_Bridge(changed), {"Life": 950.0}, "import")
    assert other != first and len(list((tmp_path / "sheets").glob("*.json"))) == 2


async def test_no_folder_or_a_failure_never_breaks_loading(tmp_path, monkeypatch):
    monkeypatch.delenv("POB_MCP_DATA_DIR", raising=False)
    assert await save_sheet(_Bridge(SHEET), {}, "import") is None
    monkeypatch.setenv("POB_MCP_DATA_DIR", str(tmp_path))
    assert await save_sheet(_Bridge(error=RuntimeError("lua")), {}, "import") is None


async def test_it_should_write_nothing_in_the_player_s_builds_folder(tmp_path, monkeypatch):
    monkeypatch.delenv("POB_MCP_DATA_DIR", raising=False)
    monkeypatch.setenv("POB_MCP_BUILDS_DIR", str(tmp_path))

    path = await save_sheet(_Bridge(SHEET), {}, "import")

    assert path is None and list(tmp_path.iterdir()) == []
