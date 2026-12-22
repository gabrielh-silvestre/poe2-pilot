"""export_build path rules, with a scripted engine and temporary folders only."""

from __future__ import annotations

import json
import platform
from contextlib import asynccontextmanager

import pytest
from mcp import Client
from mcp.server.mcpserver import MCPServer
from support import write_fake_engine

from pob_mcp import locate, tools_export, tools_inspect
from pob_mcp.app_context import AppContext
from pob_mcp.bridge import BridgeManager
from pob_mcp.locate import locate_pob


@pytest.fixture
def home(tmp_path, monkeypatch):
    """data/, builds/ and an engine log; nothing can auto-locate a folder outside tmp_path."""
    root = tmp_path.resolve()
    (root / "builds").mkdir()
    (root / "data").mkdir()
    (root / "engine.log").touch()
    monkeypatch.setenv("HOME", str(root / "home"))
    monkeypatch.setenv("POB_MCP_BUILDS_DIR", str(root / "builds"))
    monkeypatch.setenv("POB_MCP_DATA_DIR", str(root / "data"))
    monkeypatch.setenv("FAKE_ENGINE_LOG", str(root / "engine.log"))
    monkeypatch.setattr(locate, "WSL_USERS_ROOT", root / "Users")
    return root


@pytest.fixture
def server(tmp_path):
    source, engine = write_fake_engine(tmp_path)

    @asynccontextmanager
    async def lifespan(_):
        manager = BridgeManager(locate_pob(source_dir=str(source)), str(engine))
        try:
            yield AppContext(manager=manager)
        finally:
            await manager.close()

    server = MCPServer("test", lifespan=lifespan)
    tools_inspect.register(server)
    tools_export.register(server)
    return server


async def _export(server: MCPServer, **arguments):
    async with Client(server) as client:
        await client.call_tool("new_build", {})
        return await client.call_tool("export_build", arguments)


def _saved_to(result) -> str:
    assert not result.is_error, result.content[0].text
    return json.loads(result.content[0].text)["savedTo"]


def _names(root) -> set[str]:
    return {str(p.relative_to(root)) for p in root.rglob("*")}


def _exports(root) -> int:
    return (root / "engine.log").read_text().split().count("save_build_xml")


def _leaves_data(root):
    return "../x.xml"


def _leaves_data_from_a_new_folder(root):
    return "new/../../x.xml"


def _leaves_data_through_a_link(root):
    (root / "outside").mkdir()
    (root / "data" / "out").symlink_to(root / "outside")
    return "out/x.xml"


def _wrong_suffix(root):
    return str(root / "new" / "x.pth")


def _double_suffix(root):
    return "new/x.xml.bak"


def _no_suffix(root):
    return "new/x"


def _inside_builds(root):
    return str(root / "builds" / "new" / "x.xml")


def _link_to_the_builds_folder(root):
    (root / "link").symlink_to(root / "builds")
    return str(root / "link" / "new" / "x.xml")


def _link_to_a_build(root):
    (root / "builds" / "mine.xml").write_text("mine")
    (root / "data" / "innocent.xml").symlink_to(root / "builds" / "mine.xml")
    return "innocent.xml"


REFUSED = [
    _leaves_data, _leaves_data_from_a_new_folder, _leaves_data_through_a_link, _wrong_suffix, _double_suffix,
    _no_suffix, _inside_builds, _link_to_the_builds_folder, _link_to_a_build,
]


@pytest.mark.parametrize("case", REFUSED)
async def test_it_should_refuse_a_forbidden_export_path(home, server, case):
    result = await _export(server, to_file=case(home), overwrite=True)

    assert result.is_error


@pytest.mark.parametrize("case", REFUSED)
async def test_it_should_create_nothing_when_an_export_is_refused(home, server, case):
    to_file = case(home)
    before = _names(home)

    await _export(server, to_file=to_file, overwrite=True)

    assert _names(home) == before


@pytest.mark.parametrize("case", REFUSED)
async def test_it_should_not_export_the_build_when_the_path_is_refused(home, server, case):
    to_file = case(home)
    async with Client(server) as client:
        await client.call_tool("new_build", {})
        before = _exports(home)

        await client.call_tool("export_build", {"to_file": to_file, "overwrite": True})

        assert _exports(home) == before


@pytest.mark.parametrize("name", ["x.XML", "x.txt", "x.Txt"])
async def test_it_should_accept_xml_and_text_names_in_any_case(home, server, name):
    result = await _export(server, to_file=name)

    assert _saved_to(result) == str(home / "data" / name)


async def test_it_should_return_the_resolved_path_it_wrote(home, server):
    (home / "alias").symlink_to(home / "data")

    result = await _export(server, to_file=str(home / "alias" / "sub" / ".." / "x.xml"))

    assert _saved_to(result) == str(home / "data" / "x.xml")
    assert (home / "data" / "x.xml").read_text() == "<new/>"


async def test_it_should_create_no_folder_in_the_builds_folder_for_a_path_crossing_it(home, server):
    result = await _export(server, to_file=str(home / "builds" / "new" / ".." / ".." / "out" / "x.xml"))

    assert _saved_to(result) == str(home / "out" / "x.xml")
    assert list((home / "builds").iterdir()) == []


@pytest.mark.parametrize("location", ["portable", "windows"])
async def test_it_should_protect_an_auto_located_builds_folder(home, server, tmp_path, monkeypatch, location):
    monkeypatch.delenv("POB_MCP_BUILDS_DIR")
    monkeypatch.setattr(platform, "release", lambda: "6.6.0-microsoft-standard-WSL2")
    if location == "portable":
        builds = tmp_path / "fake-pob" / "src" / "Builds"
    else:
        builds = home / "Users" / "ana" / "Documents" / "Path of Building (PoE2)" / "Builds"
    builds.mkdir(parents=True)

    result = await _export(server, to_file=str(builds / "x.xml"), overwrite=True)

    assert result.is_error
    assert list(builds.iterdir()) == []


@pytest.mark.parametrize("data", ["builds", "."], ids=["equal", "above"])
async def test_it_should_protect_the_builds_when_the_data_folder_is_not_inside_them(home, server, monkeypatch, data):
    monkeypatch.setenv("POB_MCP_DATA_DIR", str(home / data))

    result = await _export(server, to_file=str(home / "builds" / "x.xml"), overwrite=True)

    assert result.is_error
    assert not (home / "builds" / "x.xml").exists()


async def test_it_should_refuse_the_builds_outside_a_data_folder_kept_inside_them(home, server, monkeypatch):
    monkeypatch.setenv("POB_MCP_DATA_DIR", str(home / "builds" / "copilot"))

    result = await _export(server, to_file=str(home / "builds" / "x.xml"), overwrite=True)

    assert result.is_error
    assert _names(home / "builds") == set()


async def test_it_should_allow_an_absolute_path_inside_a_data_folder_kept_in_the_builds(home, server, monkeypatch):
    monkeypatch.setenv("POB_MCP_DATA_DIR", str(home / "builds" / "copilot"))

    result = await _export(server, to_file=str(home / "builds" / "copilot" / "x.xml"))

    assert _saved_to(result) == str(home / "builds" / "copilot" / "x.xml")
