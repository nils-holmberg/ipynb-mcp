"""
ipynb-mcp — agent-agnostic MCP server for local JupyterLab notebook development.

Exposes notebook tools over stdio so any MCP-compatible agent (Claude Code,
OpenAI Codex, etc.) can drive a local JupyterLab session.
"""

from __future__ import annotations

import os
from typing import Any

from fastmcp import FastMCP

from .jupyter import JupyterServer

# ---------------------------------------------------------------------------
# Server and shared JupyterServer instance
# ---------------------------------------------------------------------------

mcp = FastMCP("ipynb-mcp")

_jupyter = JupyterServer(
    notebook_dir=os.environ.get("IPYNB_MCP_NOTEBOOK_DIR"),
    port=int(os.environ.get("IPYNB_MCP_PORT", "8888")),
)


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


@mcp.tool()
async def start_jupyter(notebook_dir: str | None = None) -> dict[str, Any]:
    """
    Start a local JupyterLab server and open it in the browser.

    Args:
        notebook_dir: Directory to use as the notebook root.
                      Defaults to the current working directory.

    Returns:
        {"url": str, "status": "started"|"already_running"}
    """
    if notebook_dir:
        _jupyter.notebook_dir = __import__("pathlib").Path(notebook_dir)

    try:
        url = await _jupyter.start()
        return {"url": url, "status": "started"}
    except RuntimeError as exc:
        return {"url": "", "status": "error", "detail": str(exc)}


@mcp.tool()
def open_notebook(path: str | None = None) -> dict[str, Any]:
    """
    Create a new notebook or open an existing one, then display it in the browser.

    Args:
        path: Notebook path relative to the notebook root, e.g. "analysis.ipynb".
              A timestamped name is generated if omitted.

    Returns:
        {"path": str, "cell_count": int}
    """
    result = _jupyter.open_notebook(path)
    nb = result["notebook"]
    return {
        "path": result["path"],
        "cell_count": len(nb.get("cells", [])),
    }


@mcp.tool()
def get_cells(path: str) -> list[dict[str, Any]]:
    """
    Return all cells in a notebook.

    Args:
        path: Notebook path relative to the notebook root.

    Returns:
        List of cell dicts with keys: index, id, cell_type, source, outputs.
    """
    return _jupyter.get_cells(path)


@mcp.tool()
def add_code_cell(path: str, source: str, index: int | None = None) -> dict[str, Any]:
    """
    Add a Python code cell to a notebook.

    Args:
        path:   Notebook path.
        source: Python source code for the cell.
        index:  Insertion position (0-based). Appends at the end if omitted.

    Returns:
        {"id": str, "index": int}
    """
    return _jupyter.add_cell(path, "code", source, index)


@mcp.tool()
def add_text_cell(path: str, source: str, index: int | None = None) -> dict[str, Any]:
    """
    Add a Markdown text cell to a notebook.

    Args:
        path:   Notebook path.
        source: Markdown source for the cell.
        index:  Insertion position (0-based). Appends at the end if omitted.

    Returns:
        {"id": str, "index": int}
    """
    return _jupyter.add_cell(path, "markdown", source, index)


@mcp.tool()
def update_cell(path: str, cell_id: str, source: str) -> dict[str, Any]:
    """
    Replace the source of an existing cell (clears any previous outputs).

    Args:
        path:    Notebook path.
        cell_id: The cell's id string (from get_cells).
        source:  New source content.

    Returns:
        {"id": str, "updated": bool}
    """
    return _jupyter.update_cell(path, cell_id, source)


@mcp.tool()
def delete_cell(path: str, cell_id: str) -> dict[str, Any]:
    """
    Delete a cell from a notebook.

    Args:
        path:    Notebook path.
        cell_id: The cell's id string (from get_cells).

    Returns:
        {"id": str, "deleted": bool}
    """
    return _jupyter.delete_cell(path, cell_id)


@mcp.tool()
def move_cell(path: str, cell_id: str, new_index: int) -> dict[str, Any]:
    """
    Move a cell to a different position in the notebook.

    Args:
        path:      Notebook path.
        cell_id:   The cell's id string (from get_cells).
        new_index: Target position (0-based).

    Returns:
        {"id": str, "new_index": int}
    """
    return _jupyter.move_cell(path, cell_id, new_index)


@mcp.tool()
async def run_code_cell(
    path: str, cell_id: str, timeout: int = 60
) -> dict[str, Any]:
    """
    Execute a code cell on a live Jupyter kernel. Starts a kernel automatically
    if one isn't running for this notebook yet.

    Args:
        path:    Notebook path.
        cell_id: The cell's id string (from get_cells).
        timeout: Maximum seconds to wait for execution to finish (default 60).

    Returns:
        {"cell_id": str, "status": "ok"|"error"|"timeout", "outputs": [...]}
    """
    return await _jupyter.run_cell(path, cell_id, timeout)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    """Start the MCP server over stdio (works with any MCP-compatible client)."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
