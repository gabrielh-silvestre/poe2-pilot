"""Greedy local-search optimizer loop.

Each iteration: snapshot the build, generate candidate moves for the
requested scope, try each one (recalculating via PoB's real engine),
score it, roll back to the snapshot, then commit whichever single move
scored best -- if any did better than the current score. Stops when no
move improves the score, or after max_iterations. This is a heuristic
hill-climb, not a global optimum: it only ever adds tree nodes or swaps
one gem/item at a time, never explores deallocating/respeccing, and can
get stuck in a local optimum a wider search might escape.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import zip_longest

from ..bridge import BridgeProcess
from .goals import make_scorer
from .moves import Move, generate_gem_moves, generate_item_moves, generate_tree_moves

MAX_CANDIDATES_PER_ITERATION = 80
MAX_TREE_CANDIDATES = 40
NO_LIMIT = 100_000
VALID_SCOPES = {"tree", "gems", "items"}


@dataclass
class OptimizeResult:
    goal: str
    baseline_stats: dict
    final_stats: dict
    baseline_score: float
    final_score: float
    applied_moves: list[str]
    iterations_run: int
    stopped_reason: str
    candidates: dict[str, dict[str, int]]  # per scope, in the last iteration run


async def _affordable(bridge: BridgeProcess, moves: list[Move]) -> list[Move]:
    """Drop the tree moves that cost more passive points than the build has left."""
    points = (await bridge.call("get_tree_state"))["points"]
    if points["available"] is None:
        return moves
    left = points["available"] - points["used"]
    return [move for move in moves if move.cost <= left]


async def _generate_candidates(
    bridge: BridgeProcess, scope: list[str], tree_search_radius: int
) -> tuple[list[Move], dict[str, dict[str, int]]]:
    """The moves to try, and per scope how many of them are tried out of all that exist."""
    groups: dict[str, list[Move]] = {}
    available: dict[str, int] = {}
    if "tree" in scope:
        moves = await _affordable(bridge, await generate_tree_moves(bridge, tree_search_radius, limit=NO_LIMIT))
        available["tree"] = len(moves)
        groups["tree"] = moves[:MAX_TREE_CANDIDATES]
    if "gems" in scope:
        groups["gems"] = await generate_gem_moves(bridge, available=available)
    if "items" in scope:
        groups["items"] = await generate_item_moves(bridge, available=available)

    candidates = [move for group in groups.values() for move in group]
    if len(candidates) > MAX_CANDIDATES_PER_ITERATION:
        # One move of each scope in turn, so that no scope is starved by the cap.
        in_turns = [move for turn in zip_longest(*groups.values()) for move in turn if move is not None]
        candidates = in_turns[:MAX_CANDIDATES_PER_ITERATION]
    tried = {id(move) for move in candidates}
    counts = {
        name: {"tried": sum(id(move) in tried for move in group), "available": available[name]}
        for name, group in groups.items()
    }
    return candidates, counts


async def optimize(
    bridge: BridgeProcess,
    goal: str,
    scope: list[str],
    max_iterations: int = 15,
    dps_weight: float = 0.5,
    defence_weight: float = 0.5,
    tree_search_radius: int = 8,
) -> OptimizeResult:
    unknown = set(scope) - VALID_SCOPES
    if unknown:
        raise ValueError(f"unknown scope entries: {sorted(unknown)} (expected any of {sorted(VALID_SCOPES)})")

    baseline_stats = (await bridge.call("get_stats"))["stats"]
    scorer = make_scorer(goal, baseline_stats, dps_weight, defence_weight)
    baseline_score = scorer(baseline_stats)
    current_score = baseline_score
    applied: list[str] = []
    stopped_reason = "reached max_iterations"
    iterations_run = 0
    counts: dict[str, dict[str, int]] = {}

    for iteration in range(max_iterations):
        iterations_run = iteration + 1
        snapshot = await bridge.snapshot()
        candidates, counts = await _generate_candidates(bridge, scope, tree_search_radius)

        if not candidates:
            stopped_reason = "no candidate moves available for the requested scope"
            break

        best_move: Move | None = None
        best_score = current_score
        for move in candidates:
            score: float | None
            try:
                await move.apply(bridge)
                stats = (await bridge.call("get_stats"))["stats"]
                score = scorer(stats)
            except Exception:
                if not bridge.running:
                    raise
                score = None
            await bridge.restore(snapshot)
            if score is not None and score > best_score:
                best_score = score
                best_move = move

        if best_move is None:
            stopped_reason = "no improving move found among the candidates tried"
            break

        await best_move.apply(bridge)
        current_score = best_score
        applied.append(best_move.label)

    final_stats = (await bridge.call("get_stats"))["stats"]
    return OptimizeResult(
        goal=goal,
        baseline_stats=baseline_stats,
        final_stats=final_stats,
        baseline_score=baseline_score,
        final_score=current_score,
        applied_moves=applied,
        iterations_run=iterations_run,
        stopped_reason=stopped_reason,
        candidates=counts,
    )
