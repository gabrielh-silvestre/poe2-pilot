"""Move-generator tests using a scripted fake bridge (no real luajit/PoB
process needed) -- verifies filtering/exclusion logic and that each move's
apply() calls the RPC methods it's supposed to."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from typing import Any, Callable

import pytest
from mcp import Client
from mcp.server.mcpserver import MCPServer

from pob_mcp.app_context import AppContext
from pob_mcp.optimizer import tool
from pob_mcp.optimizer.engine import optimize
from pob_mcp.optimizer.moves import generate_gem_moves, generate_item_moves, generate_tree_moves


class ScriptedBridge:
    def __init__(self, responses: dict[str, Any]):
        self._responses = responses
        self.calls: list[tuple[str, dict]] = []

    async def call(self, method: str, params: dict | None = None, timeout: float = 30.0) -> Any:
        self.calls.append((method, params or {}))
        response = self._responses.get(method)
        if response is None:
            raise AssertionError(f"unscripted call to {method!r}")
        if isinstance(response, Callable):
            return response(params or {})
        return response


@pytest.mark.asyncio
async def test_generate_tree_moves_filters_by_radius_and_allocation() -> None:
    bridge = ScriptedBridge(
        {
            "search_tree": lambda params: {
                "nodes": [
                    {"id": 1, "name": "Far Notable", "allocated": False, "pathCost": 20},
                    {"id": 2, "name": "Near Notable", "allocated": False, "pathCost": 2},
                    {"id": 3, "name": "Allocated Notable", "allocated": True, "pathCost": 0},
                    {"id": 4, "name": "Unreachable Notable", "allocated": False, "pathCost": None},
                ]
            },
            "alloc_node": {"ok": True},
        }
    )
    moves = await generate_tree_moves(bridge, search_radius=5, limit=40)
    labels = [m.label for m in moves]
    assert any("Near Notable" in label for label in labels)
    assert not any("Far Notable" in label for label in labels)
    assert not any("Allocated Notable" in label for label in labels)
    assert not any("Unreachable Notable" in label for label in labels)

    await moves[0].apply(bridge)
    assert bridge.calls[-1][0] == "alloc_node"
    assert bridge.calls[-1][1]["id"] == 2


@pytest.mark.asyncio
async def test_generate_gem_moves_skips_main_gem_and_self_swap() -> None:
    bridge = ScriptedBridge(
        {
            "get_skills": {
                "socketGroups": [
                    {
                        "index": 1,
                        "enabled": True,
                        "gems": [
                            {"index": 1, "gemId": "Fireball", "level": 20, "quality": 0},
                            {"index": 2, "gemId": "SupportA", "level": 20, "quality": 0},
                        ],
                    }
                ]
            },
            "list_valid_supports": {
                "supports": [
                    {"gemId": "SupportA", "name": "Support A"},
                    {"gemId": "SupportB", "name": "Support B"},
                ]
            },
            "remove_gem": {"ok": True},
            "add_gem": {"ok": True, "gemIndex": 2},
        }
    )
    moves = await generate_gem_moves(bridge)
    assert moves, "expected at least one candidate gem swap"
    assert all("gem #2" in m.label for m in moves), "must never touch the group's first/main gem"
    assert any("Support B" in m.label for m in moves)
    assert not any("Support A" in m.label for m in moves), "must not offer swapping a gem for itself"

    await moves[0].apply(bridge)
    methods_called = [c[0] for c in bridge.calls[-2:]]
    assert methods_called == ["remove_gem", "add_gem"]


@pytest.mark.asyncio
async def test_generate_item_moves_skips_currently_equipped() -> None:
    bridge = ScriptedBridge(
        {
            "list_slots": {"slots": [{"slot": "Amulet", "itemId": 5, "itemName": "The Anvil"}]},
            "list_uniques_for_slot": {
                "items": [
                    {"name": "The Anvil", "raw": "raw-anvil"},
                    {"name": "Other Amulet", "raw": "raw-other"},
                ],
                "total": 2,
            },
            "equip_item_raw": {"ok": True},
        }
    )
    moves = await generate_item_moves(bridge)
    assert len(moves) == 1
    assert "Other Amulet" in moves[0].label

    await moves[0].apply(bridge)
    assert bridge.calls[-1][0] == "equip_item_raw"
    assert bridge.calls[-1][1] == {"text": "raw-other", "slot": "Amulet"}


def _node(node_id: int, name: str, cost: int) -> dict:
    return {"id": node_id, "name": name, "allocated": False, "pathCost": cost}


def _tree_search(nodes: list[dict]):
    return lambda params: {"nodes": nodes if params.get("type") == "Notable" else []}


async def test_it_should_order_tree_moves_by_cost_before_applying_the_limit():
    nodes = [_node(1, "Alpha", 5), _node(2, "Zulu", 1), _node(3, "Mike", 2)]
    bridge = ScriptedBridge({"search_tree": _tree_search(nodes)})

    moves = await generate_tree_moves(bridge, search_radius=8, limit=2)

    assert [m.cost for m in moves] == [1, 2]
    assert "Zulu" in moves[0].label


async def test_it_should_search_only_the_main_tree():
    bridge = ScriptedBridge({"search_tree": _tree_search([])})

    await generate_tree_moves(bridge, search_radius=8)

    assert all(params["ascendancyName"] is False for _, params in bridge.calls)


async def test_it_should_order_item_moves_by_label():
    bridge = ScriptedBridge(
        {
            "list_slots": {"slots": [{"slot": "Ring 1"}, {"slot": "Amulet"}]},
            "list_uniques_for_slot": {"items": [{"name": "B", "raw": "b"}, {"name": "A", "raw": "a"}]},
        }
    )

    labels = [m.label for m in await generate_item_moves(bridge)]

    assert labels == sorted(labels)


class SearchBridge:
    """Offers tree, gem and item moves; no move ever changes the stats."""

    running = True

    def __init__(self, tree_nodes: list[dict], available: int | None = None):
        self.available = available
        self.applied: list[tuple[str, dict]] = []
        gems = [{"index": i, "gemId": f"gem{i}", "level": 1, "quality": 0} for i in range(1, 7)]
        self.replies = {
            "search_tree": _tree_search(tree_nodes),
            "get_skills": {"socketGroups": [{"index": 1, "enabled": True, "gems": gems}]},
            "list_valid_supports": {"supports": [{"gemId": f"s{i}", "name": f"S{i}"} for i in range(8)]},
            "list_slots": {"slots": [{"slot": "Amulet", "itemName": None}]},
            "list_uniques_for_slot": {"items": [{"name": f"U{i}", "raw": f"u{i}"} for i in range(12)]},
        }

    async def call(self, method: str, params: dict | None = None, timeout: float = 30.0):
        if method == "get_stats":
            stats = {"Life": 100, "TotalDPS": 100, "TotalEHP": 100}
            return {"stats": stats, "assumptions": {}, "missingFields": []}
        if method == "get_tree_state":
            return {"points": {"used": 10, "available": self.available}}
        if method in ("alloc_node", "add_gem", "equip_item_raw"):
            self.applied.append((method, params or {}))
        if method not in self.replies:
            return {"ok": True}
        reply = self.replies[method]
        return reply(params or {}) if callable(reply) else reply

    async def snapshot(self):
        return {"xml": "<x/>", "name": "x"}

    async def restore(self, snapshot) -> None:
        pass


async def _tried(bridge: SearchBridge, scope: list[str]) -> list[tuple[str, dict]]:
    await optimize(bridge, "damage", scope, max_iterations=1)
    return bridge.applied


MANY_NODES = [_node(i, f"N{i:03}", 1) for i in range(200)]


async def test_it_should_give_every_scope_its_turn_when_candidates_exceed_the_cap():
    bridge = SearchBridge(MANY_NODES)

    tried = await _tried(bridge, ["tree", "gems", "items"])

    methods = [m for m, _ in tried]
    assert len(methods) == 80
    # 40 tree + 40 gem + 12 item moves offered: the items run out, the other two share the rest
    assert [methods.count(m) for m in ("alloc_node", "add_gem", "equip_item_raw")] == [34, 34, 12]


async def test_it_should_try_the_same_candidates_every_time():
    first = await _tried(SearchBridge(MANY_NODES), ["tree", "gems", "items"])

    second = await _tried(SearchBridge(MANY_NODES), ["tree", "gems", "items"])

    assert first == second


@pytest.mark.parametrize("available, tried_ids", [(12, [1, 2]), (None, [1, 2, 3])])
async def test_it_should_drop_tree_moves_the_free_points_cannot_pay(available, tried_ids):
    nodes = [_node(1, "A", 1), _node(2, "B", 2), _node(3, "C", 3)]

    tried = await _tried(SearchBridge(nodes, available), ["tree"])

    assert [params["id"] for _, params in tried] == tried_ids


def _optimizer_server(bridge: SearchBridge) -> MCPServer:
    class Manager:
        @asynccontextmanager
        async def operation(self, mode: str = "read", needs_build: bool = True):
            yield bridge

    @asynccontextmanager
    async def lifespan(_):
        yield AppContext(manager=Manager())

    server = MCPServer("test", lifespan=lifespan)
    tool.register(server)
    return server


async def _optimize(bridge: SearchBridge, scope: list[str]) -> dict:
    async with Client(_optimizer_server(bridge)) as client:
        result = await client.call_tool("optimize_build", {"goal": "damage", "scope": scope})

    assert not result.is_error, result.content[0].text
    return json.loads(result.content[0].text)


async def test_it_should_count_the_tree_moves_cut_by_the_limit():
    bridge = SearchBridge(MANY_NODES[:50])

    result = await _optimize(bridge, ["tree"])

    assert result["candidates"] == {"tree": {"tried": 40, "available": 50}}


async def test_it_should_count_the_supports_cut_by_the_per_gem_limit():
    bridge = SearchBridge([])
    gems = [{"index": i, "gemId": f"gem{i}", "level": 1, "quality": 0} for i in (1, 2)]
    bridge.replies["get_skills"] = {"socketGroups": [{"index": 1, "enabled": True, "gems": gems}]}
    bridge.replies["list_valid_supports"] = {"supports": [{"gemId": f"s{i}", "name": f"S{i}"} for i in range(20)]}

    result = await _optimize(bridge, ["gems"])

    assert result["candidates"] == {"gems": {"tried": 8, "available": 20}}


async def test_it_should_count_the_uniques_cut_by_the_per_slot_limit():
    uniques = [{"name": f"U{i:02}", "raw": f"u{i}"} for i in range(30)]
    bridge = SearchBridge([])
    bridge.replies["list_uniques_for_slot"] = lambda params: {
        "items": uniques[: params.get("limit", 30)], "total": 30
    }

    result = await _optimize(bridge, ["items"])

    assert result["candidates"] == {"items": {"tried": 12, "available": 30}}


async def test_it_should_count_each_scope_s_moves_cut_by_the_overall_cap():
    bridge = SearchBridge(MANY_NODES)

    result = await _optimize(bridge, ["tree", "gems", "items"])

    assert result["candidates"] == {
        "tree": {"tried": 34, "available": 200},
        "gems": {"tried": 34, "available": 40},
        "items": {"tried": 12, "available": 12},
    }


async def test_it_should_count_only_tree_moves_within_the_radius_and_the_points_left():
    nodes = [_node(1, "A", 1), _node(2, "B", 2), _node(3, "C", 3), _node(4, "D", 20)]

    result = await _optimize(SearchBridge(nodes, available=12), ["tree"])

    assert result["candidates"] == {"tree": {"tried": 2, "available": 2}}


async def test_it_should_say_that_only_the_tried_candidates_did_not_improve():
    result = await _optimize(SearchBridge(MANY_NODES[:3]), ["tree"])

    assert result["stoppedReason"] == "no improving move found among the candidates tried"


async def test_it_should_no_longer_say_the_point_budget_is_not_enforced():
    async with Client(_optimizer_server(SearchBridge([]))) as client:
        [optimizer] = (await client.list_tools()).tools

    assert "not an enforcement" not in " ".join(optimizer.description.split())
