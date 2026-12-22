"""Export the currently loaded build back to PoB XML or a shareable code."""

from __future__ import annotations

import os
from pathlib import Path

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from .app_context import get_manager
from .locate import data_dir


def _inside(path: Path, folder: Path) -> bool:
    folder = folder.expanduser().resolve()
    if path.is_relative_to(folder):
        return True
    # Windows drives seen from WSL ignore letter case, so also compare the folders themselves.
    return folder.exists() and any(p.exists() and p.samefile(folder) for p in path.parents)


def _target_path(to_file: str, overwrite: bool) -> Path:
    """Where `to_file` is written, refusing the player's builds folder and silent overwrites."""
    data = data_dir()
    target = Path(to_file).expanduser()
    if not target.is_absolute():
        if data is None:
            raise ToolError("to_file is relative: set POB_MCP_DATA_DIR, or give an absolute path.")
        target = data / target
    resolved = target.resolve()
    builds = os.environ.get("POB_MCP_BUILDS_DIR")
    if builds and _inside(resolved, Path(builds)) and not (data and _inside(resolved, data)):
        raise ToolError(f"{target} is inside POB_MCP_BUILDS_DIR, the player's builds folder, which is read only.")
    if resolved.exists() and not overwrite:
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
        goes into POB_MCP_DATA_DIR. An existing file is kept unless overwrite=True, and nothing
        is ever written into the player's builds folder (POB_MCP_BUILDS_DIR).
        """
        if format not in ("xml", "code"):
            raise ValueError("format must be 'xml' or 'code'")
        target = _target_path(to_file, overwrite) if to_file else None
        async with get_manager(ctx).operation() as bridge:
            if format == "xml":
                content = (await bridge.call("save_build_xml"))["xml"]
            else:
                content = (await bridge.call("save_build_code"))["code"]
        if target:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        return {"format": format, "content": content, "savedTo": str(target) if target else None}
