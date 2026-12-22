"""Export the currently loaded build back to PoB XML or a shareable code."""

from __future__ import annotations

import os
from pathlib import Path

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from .app_context import get_manager
from .locate import PobInstall, data_dir, locate_builds_dir


def _inside(path: Path, folder: Path) -> bool:
    """True when `path` is below `folder`, not the folder itself. `path` must be resolved."""
    folder = folder.expanduser().resolve()
    if folder in path.parents:
        return True
    # Windows drives seen from WSL ignore letter case, so also compare the folders themselves.
    return folder.exists() and any(p.exists() and p.samefile(folder) for p in path.parents)


def _target_path(to_file: str, overwrite: bool, pob: PobInstall) -> Path:
    """The fully resolved path to write `to_file` to, or ToolError. Creates nothing."""
    data = data_dir()
    data = data.resolve() if data else None
    path = Path(to_file).expanduser()
    if path.is_absolute():
        target = path.resolve()
    else:
        if data is None:
            raise ToolError("to_file is relative: set POB_MCP_DATA_DIR, or give an absolute path.")
        target = (data / path).resolve()
        if not target.is_relative_to(data):
            raise ToolError(f"{to_file} leaves POB_MCP_DATA_DIR: give a path inside it, or an absolute path.")
    if not target.name.lower().endswith((".xml", ".txt")):
        raise ToolError(f"{target}: the file name must end in .xml or .txt.")
    # A configured folder stays protected even while it does not exist yet.
    builds = os.environ.get("POB_MCP_BUILDS_DIR") or locate_builds_dir(pob)
    if builds and _inside(target, Path(builds)):
        in_data_subfolder = data and _inside(data, Path(builds)) and _inside(target, data)
        if not in_data_subfolder:
            raise ToolError(f"{target} is inside the player's builds folder ({builds}), which is read only.")
    if target.exists() and not overwrite:
        raise ToolError(f"{target} already exists: pass overwrite=True to replace it.")
    return target


def register(mcp: MCPServer) -> None:
    @mcp.tool()
    async def export_build(
        ctx: Context, format: str = "xml", to_file: str | None = None, overwrite: bool = False
    ) -> dict:
        """Export the currently loaded build.

        format="xml" (default) returns full PoB build XML. format="code" returns a shareable PoB
        import code (the text you'd paste into PoB's Import tab or another pobb.in-style site);
        this requires zlib to be available to the bridge -- if it isn't, use format="xml" instead.
        If `to_file` is given, the result is also written to that local path; a relative path
        goes into POB_MCP_DATA_DIR and may not leave it. The name must end in .xml or .txt.
        An existing file is kept unless overwrite=True. Nothing is written into the player's
        builds folder (POB_MCP_BUILDS_DIR, or the auto-located one), except inside
        POB_MCP_DATA_DIR when that is a subfolder of it.
        """
        if format not in ("xml", "code"):
            raise ValueError("format must be 'xml' or 'code'")
        manager = get_manager(ctx)
        target = _target_path(to_file, overwrite, manager.pob) if to_file else None
        async with manager.operation() as bridge:
            if format == "xml":
                content = (await bridge.call("save_build_xml"))["xml"]
            else:
                content = (await bridge.call("save_build_code"))["code"]
        if target:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        return {"format": format, "content": content, "savedTo": str(target) if target else None}
