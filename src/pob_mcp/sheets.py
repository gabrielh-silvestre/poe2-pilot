"""Build sheets: a JSON snapshot of a build (character, key stats, equipment with mods,
skills with gems) written next to the exports each time a build is loaded or exported.

A host application can show them as a build page (a pobb.in/Maxroll-style view) without
talking to PoB itself: it only reads `<POB_MCP_DATA_DIR>/sheets/*.json`. Nothing is written
when POB_MCP_DATA_DIR is not set.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from .art import gem_picture, item_picture, picture
from .bridge import BridgeError, BridgeProcess
from .locate import data_dir

logger = logging.getLogger(__name__)

SHEETS_FOLDER = "sheets"
TREES_FOLDER = "trees"
LAYOUT_FORMAT = 3
"""Raised when the tree layout file changes: files written in an older format are rewritten."""
SHEET_VERSION = 1


def sheets_dir() -> Path | None:
    data = data_dir()
    return data / SHEETS_FOLDER if data else None


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "build"


async def _save_tree_layout(bridge: BridgeProcess, folder: Path, version: str | None) -> None:
    """The passive tree's geometry for this tree version, written once: `trees/<version>.json`
    (node icons as picture addresses). A sheet only lists its allocated nodes."""
    if not version or not re.fullmatch(r"[0-9A-Za-z_.-]{1,20}", version):
        return
    path = folder / f"{version}.json"
    marker = f'{{"format":{LAYOUT_FORMAT},'
    try:
        with path.open(encoding="utf-8") as existing:
            if existing.read(len(marker)) == marker:
                return
    except OSError:
        pass
    layout = {"format": LAYOUT_FORMAT, **await bridge.call("tree_layout")}
    for node in layout["nodes"]:
        node["icon"] = picture(node.get("icon"))
    folder.mkdir(parents=True, exist_ok=True)
    _copy_class_art(bridge, layout, folder / version)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(layout, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    temporary.replace(path)


def _copy_class_art(bridge: BridgeProcess, layout: dict, target: Path) -> None:
    """The sprite sheets of class portraits and ascendancy backgrounds, copied from PoB's
    TreeData beside the layout (`trees/<version>/<file>`), for a page to draw them."""
    source_dir = getattr(getattr(bridge, "_pob", None), "src_dir", None)
    if source_dir is None:
        return
    arts = [c.get("art") for c in layout.get("classes", [])]
    arts += [a.get("art") for c in layout.get("classes", []) for a in c.get("ascendancies", [])]
    arts += [c.get(key) for c in layout.get("classes", []) for key in ("glow", "frame")]
    arts += list(layout.get("effects", []))
    for file in {a["file"] for a in arts if a and re.fullmatch(r"[\w.-]+\.(webp|png|jpg)", a.get("file", ""))}:
        source = Path(source_dir) / "TreeData" / layout["version"] / file
        try:
            target.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target / file)
        except OSError as exc:
            logger.info("class art %s not copied: %s", file, exc)


def _add_pictures(sheet: dict) -> None:
    """Picture addresses for items and gems (`icon`); gems arrive with their art path."""
    for item in sheet.get("equipment", []):
        item["icon"] = item_picture(item)
    for group in sheet.get("skills", []):
        for gem in group.get("gems", []):
            gem["icon"] = gem_picture(gem)


async def _save_build(bridge: BridgeProcess, sheet: Path) -> None:
    """The build itself (PoB XML) beside its sheet, so the very build shown can be loaded again."""
    xml = (await bridge.call("save_build_xml"))["xml"]
    sheet.with_suffix(".xml").write_text(xml, encoding="utf-8")


def _latest(folder: Path) -> Path | None:
    sheets = sorted(folder.glob("*.json"))
    return sheets[-1] if sheets else None


def _same_build(path: Path, payload: dict) -> bool:
    """Same build as the last sheet (time and origin aside)."""
    try:
        last = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    ignored = {"savedAt", "origin"}
    return {k: v for k, v in last.items() if k not in ignored} == {
        k: v for k, v in payload.items() if k not in ignored
    }


async def save_sheet(bridge: BridgeProcess, stats: dict, origin: str, name: str | None = None) -> str | None:
    """Write the loaded build's sheet; returns its path, or None (no folder, or failure:
    a sheet is a convenience and must never break loading a build)."""
    folder = sheets_dir()
    if folder is None:
        return None
    try:
        sheet = await bridge.call("build_sheet")
        character = sheet["character"]
        label = name or " ".join(
            str(p) for p in (character.get("ascendClassName") or character.get("className"), character.get("level")) if p
        )
        now = datetime.now(timezone.utc)
        payload = {
            "version": SHEET_VERSION,
            "savedAt": now.isoformat(timespec="seconds"),
            "name": label or "build",
            "origin": origin,
            "stats": stats,
            **sheet,
        }
        await asyncio.to_thread(_add_pictures, payload)
        await _save_tree_layout(bridge, folder.parent / TREES_FOLDER, (sheet.get("tree") or {}).get("version"))
        folder.mkdir(parents=True, exist_ok=True)
        previous = _latest(folder)
        if previous is not None and _same_build(previous, payload):
            # Reloaded unchanged (e.g. back to the original after a try): same sheet.
            if not previous.with_suffix(".xml").is_file():
                await _save_build(bridge, previous)
            return str(previous)
        path = folder / f"{now:%Y%m%d-%H%M%S}-{_slug(label)}.json"
        await _save_build(bridge, path)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        return str(path)
    except Exception as exc:  # noqa: BLE001 - never fail the tool for a sheet
        if isinstance(exc, BridgeError) and not bridge.running:
            raise  # the build itself is gone: that is the error to report
        logger.warning("build sheet not saved: %s", exc)
        return None


async def refresh_tree_layout(bridge: BridgeProcess) -> None:
    """The tree layout for the loaded build's tree version, written if missing or outdated,
    without writing a sheet (for a build re-read from the builds folder)."""
    folder = sheets_dir()
    if folder is None:
        return
    try:
        version = ((await bridge.call("build_sheet")).get("tree") or {}).get("version")
        await _save_tree_layout(bridge, folder.parent / TREES_FOLDER, version)
    except Exception as exc:  # noqa: BLE001 - a layout must never break loading a build
        if isinstance(exc, BridgeError) and not bridge.running:
            raise
        logger.warning("tree layout not refreshed: %s", exc)
