"""
JupyterServer — manages a local JupyterLab subprocess and exposes notebook
operations via the Jupyter REST API and kernel WebSocket protocol.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import time
import uuid
import webbrowser
from pathlib import Path
from typing import Any

import requests
import websockets


class JupyterServer:
    """
    Starts a JupyterLab server as a subprocess and provides methods for
    notebook CRUD operations and kernel code execution.

    Usage:
        server = JupyterServer()
        await server.start()                        # launches jupyterlab
        nb_path = await server.open_notebook()      # creates + opens a notebook
        cells = await server.get_cells(nb_path)
        await server.add_cell(nb_path, "code", "print('hello')")
        result = await server.run_cell(nb_path, cell_id)
    """

    def __init__(self, notebook_dir: str | None = None, port: int = 8888):
        self.notebook_dir = Path(notebook_dir or os.getcwd())
        self.port = port
        self.token: str = ""
        self.base_url: str = ""
        self._process: subprocess.Popen | None = None
        # kernel_id cache per notebook path
        self._kernels: dict[str, str] = {}

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> str:
        """
        Launch JupyterLab and open the browser.
        Returns the server URL.
        Raises RuntimeError if server doesn't come up within 30 s.
        """
        if self._process and self._process.poll() is None:
            return self.base_url

        self.token = uuid.uuid4().hex

        # Use sys.executable so JupyterLab runs in the same venv as ipynb-mcp.
        # When installed into ~/lib/python/uv-osm (via uv pip install -e .)
        # this will automatically be the uv-osm interpreter — no separate
        # activation step needed inside the subprocess.
        cmd = [
            sys.executable, "-m", "jupyterlab",
            "--no-browser",
            f"--port={self.port}",
            f"--NotebookApp.token={self.token}",
            f"--notebook-dir={self.notebook_dir}",
            "--ServerApp.open_browser=False",
        ]

        self._process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )

        self.base_url = f"http://localhost:{self.port}"
        await self._wait_for_server(timeout=30)

        lab_url = f"{self.base_url}/lab?token={self.token}"
        webbrowser.open(lab_url)
        return self.base_url

    async def _wait_for_server(self, timeout: int = 30) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                r = requests.get(
                    f"{self.base_url}/api",
                    headers=self._auth_headers(),
                    timeout=2,
                )
                if r.status_code == 200:
                    return
            except requests.ConnectionError:
                pass
            await asyncio.sleep(1)
        raise RuntimeError(
            f"JupyterLab did not start within {timeout}s on port {self.port}"
        )

    def stop(self) -> None:
        if self._process:
            self._process.terminate()
            try:
                self._process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._process.kill()
            self._process = None

    # ------------------------------------------------------------------
    # Auth helpers
    # ------------------------------------------------------------------

    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"token {self.token}"}

    def _api(self, path: str) -> str:
        return f"{self.base_url}/api/{path.lstrip('/')}"

    # ------------------------------------------------------------------
    # Notebook CRUD via Jupyter Contents API
    # ------------------------------------------------------------------

    def open_notebook(self, path: str | None = None) -> dict[str, Any]:
        """
        Create a new notebook (or open an existing one).
        Returns the full notebook content dict.
        `path` is relative to notebook_dir, e.g. "work/analysis.ipynb".
        """
        if path is None:
            path = f"notebook_{int(time.time())}.ipynb"

        # Normalise: always end with .ipynb
        if not path.endswith(".ipynb"):
            path += ".ipynb"

        url = self._api(f"contents/{path}")
        r = requests.get(url, headers=self._auth_headers())

        if r.status_code == 404:
            # Create a fresh notebook
            nb = _empty_notebook()
            r = requests.put(
                url,
                headers=self._auth_headers(),
                json={"type": "notebook", "content": nb},
            )
            r.raise_for_status()

        r = requests.get(url, headers=self._auth_headers())
        r.raise_for_status()
        content = r.json()

        # Open in browser
        lab_url = f"{self.base_url}/lab/tree/{path}?token={self.token}"
        webbrowser.open(lab_url)

        return {"path": path, "notebook": content["content"]}

    def get_cells(self, path: str) -> list[dict[str, Any]]:
        """Return a simplified list of cells for the notebook at `path`."""
        nb = self._fetch_notebook(path)
        result = []
        for i, cell in enumerate(nb["cells"]):
            result.append({
                "index": i,
                "id": cell.get("id", ""),
                "cell_type": cell["cell_type"],
                "source": "".join(cell["source"]),
                "outputs": _summarise_outputs(cell.get("outputs", [])),
            })
        return result

    def add_cell(
        self,
        path: str,
        cell_type: str,
        source: str,
        index: int | None = None,
    ) -> dict[str, Any]:
        """
        Add a new cell to the notebook.
        `cell_type`: "code" | "markdown"
        `index`: insertion position (appends if None).
        Returns the new cell dict.
        """
        nb = self._fetch_notebook(path)
        cell = _make_cell(cell_type, source)
        if index is None or index >= len(nb["cells"]):
            nb["cells"].append(cell)
        else:
            nb["cells"].insert(index, cell)
        self._save_notebook(path, nb)
        return {"id": cell["id"], "index": index or len(nb["cells"]) - 1}

    def update_cell(self, path: str, cell_id: str, source: str) -> dict[str, Any]:
        """Replace the source of the cell with the given id."""
        nb = self._fetch_notebook(path)
        for cell in nb["cells"]:
            if cell.get("id") == cell_id:
                cell["source"] = _to_source_list(source)
                cell["outputs"] = []
                cell["execution_count"] = None
                self._save_notebook(path, nb)
                return {"id": cell_id, "updated": True}
        raise ValueError(f"Cell {cell_id!r} not found in {path}")

    def delete_cell(self, path: str, cell_id: str) -> dict[str, Any]:
        """Delete the cell with the given id."""
        nb = self._fetch_notebook(path)
        before = len(nb["cells"])
        nb["cells"] = [c for c in nb["cells"] if c.get("id") != cell_id]
        if len(nb["cells"]) == before:
            raise ValueError(f"Cell {cell_id!r} not found in {path}")
        self._save_notebook(path, nb)
        return {"id": cell_id, "deleted": True}

    def move_cell(self, path: str, cell_id: str, new_index: int) -> dict[str, Any]:
        """Move a cell to a new position (0-based)."""
        nb = self._fetch_notebook(path)
        cells = nb["cells"]
        idx = next((i for i, c in enumerate(cells) if c.get("id") == cell_id), None)
        if idx is None:
            raise ValueError(f"Cell {cell_id!r} not found in {path}")
        cell = cells.pop(idx)
        new_index = max(0, min(new_index, len(cells)))
        cells.insert(new_index, cell)
        self._save_notebook(path, nb)
        return {"id": cell_id, "new_index": new_index}

    # ------------------------------------------------------------------
    # Kernel execution
    # ------------------------------------------------------------------

    async def run_cell(self, path: str, cell_id: str, timeout: int = 60) -> dict[str, Any]:
        """
        Execute a code cell by cell_id.
        Starts a kernel for the notebook if one doesn't exist yet.
        Returns {"outputs": [...], "status": "ok"|"error"}.
        """
        nb = self._fetch_notebook(path)
        cell = next((c for c in nb["cells"] if c.get("id") == cell_id), None)
        if cell is None:
            raise ValueError(f"Cell {cell_id!r} not found in {path}")
        if cell["cell_type"] != "code":
            return {"outputs": [], "status": "ok", "note": "not a code cell"}

        source = "".join(cell["source"])
        kernel_id = await self._get_or_start_kernel(path)
        outputs, status = await self._execute_on_kernel(kernel_id, source, timeout)

        # Write outputs back to notebook
        cell["outputs"] = outputs
        cell["execution_count"] = None
        self._save_notebook(path, nb)

        return {
            "cell_id": cell_id,
            "status": status,
            "outputs": _summarise_outputs(outputs),
        }

    async def _get_or_start_kernel(self, path: str) -> str:
        if path in self._kernels:
            kid = self._kernels[path]
            r = requests.get(self._api(f"kernels/{kid}"), headers=self._auth_headers())
            if r.status_code == 200:
                return kid

        # Create a new kernel via sessions API
        r = requests.post(
            self._api("sessions"),
            headers=self._auth_headers(),
            json={
                "path": path,
                "type": "notebook",
                "kernel": {"name": "python3"},
            },
        )
        r.raise_for_status()
        session = r.json()
        kid = session["kernel"]["id"]
        self._kernels[path] = kid
        return kid

    async def _execute_on_kernel(
        self, kernel_id: str, code: str, timeout: int
    ) -> tuple[list[dict], str]:
        """
        Send execute_request over kernel WebSocket, collect outputs.
        Returns (outputs_list, "ok"|"error").
        """
        ws_url = (
            f"ws://localhost:{self.port}/api/kernels/{kernel_id}/channels"
            f"?token={self.token}"
        )
        msg_id = uuid.uuid4().hex
        request = {
            "header": {
                "msg_id": msg_id,
                "msg_type": "execute_request",
                "username": "ipynb-mcp",
                "session": uuid.uuid4().hex,
                "date": "",
                "version": "5.3",
            },
            "parent_header": {},
            "metadata": {},
            "content": {
                "code": code,
                "silent": False,
                "store_history": True,
                "user_expressions": {},
                "allow_stdin": False,
            },
            "channel": "shell",
        }

        outputs: list[dict] = []
        status = "ok"

        async with websockets.connect(ws_url) as ws:
            await ws.send(json.dumps(request))
            try:
                async with asyncio.timeout(timeout):
                    while True:
                        raw = await ws.recv()
                        msg = json.loads(raw)
                        parent_id = msg.get("parent_header", {}).get("msg_id", "")
                        if parent_id != msg_id:
                            continue

                        msg_type = msg.get("msg_type", "")
                        content = msg.get("content", {})

                        if msg_type == "stream":
                            outputs.append({
                                "output_type": "stream",
                                "name": content.get("name", "stdout"),
                                "text": content.get("text", ""),
                            })
                        elif msg_type == "execute_result":
                            outputs.append({
                                "output_type": "execute_result",
                                "data": content.get("data", {}),
                                "metadata": content.get("metadata", {}),
                                "execution_count": content.get("execution_count"),
                            })
                        elif msg_type == "display_data":
                            outputs.append({
                                "output_type": "display_data",
                                "data": content.get("data", {}),
                                "metadata": content.get("metadata", {}),
                            })
                        elif msg_type == "error":
                            status = "error"
                            outputs.append({
                                "output_type": "error",
                                "ename": content.get("ename", ""),
                                "evalue": content.get("evalue", ""),
                                "traceback": content.get("traceback", []),
                            })
                        elif msg_type == "status":
                            if content.get("execution_state") == "idle":
                                break
            except TimeoutError:
                status = "timeout"

        return outputs, status

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _fetch_notebook(self, path: str) -> dict[str, Any]:
        r = requests.get(
            self._api(f"contents/{path}"),
            headers=self._auth_headers(),
        )
        if r.status_code == 404:
            raise FileNotFoundError(f"Notebook not found: {path}")
        r.raise_for_status()
        return r.json()["content"]

    def _save_notebook(self, path: str, nb: dict[str, Any]) -> None:
        r = requests.put(
            self._api(f"contents/{path}"),
            headers=self._auth_headers(),
            json={"type": "notebook", "content": nb},
        )
        r.raise_for_status()


# ------------------------------------------------------------------
# Notebook format helpers
# ------------------------------------------------------------------

def _empty_notebook() -> dict[str, Any]:
    return {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {
            "kernelspec": {
                "display_name": "Python 3",
                "language": "python",
                "name": "python3",
            },
            "language_info": {"name": "python"},
        },
        "cells": [],
    }


def _make_cell(cell_type: str, source: str) -> dict[str, Any]:
    cell: dict[str, Any] = {
        "id": uuid.uuid4().hex[:8],
        "cell_type": cell_type,
        "metadata": {},
        "source": _to_source_list(source),
    }
    if cell_type == "code":
        cell["outputs"] = []
        cell["execution_count"] = None
    return cell


def _to_source_list(source: str) -> list[str]:
    """Split source into lines, preserving newlines as nbformat requires."""
    if not source:
        return []
    lines = source.splitlines(keepends=True)
    # Last line should not have a trailing newline in nbformat convention
    return lines


def _summarise_outputs(outputs: list[dict]) -> list[dict]:
    """Return a compact representation of cell outputs for MCP responses."""
    result = []
    for o in outputs:
        ot = o.get("output_type", "")
        if ot == "stream":
            result.append({"type": "stream", "name": o.get("name"), "text": o.get("text", "")})
        elif ot in ("execute_result", "display_data"):
            data = o.get("data", {})
            result.append({
                "type": ot,
                "text": data.get("text/plain", ""),
                "html": data.get("text/html", ""),
            })
        elif ot == "error":
            result.append({
                "type": "error",
                "ename": o.get("ename"),
                "evalue": o.get("evalue"),
                "traceback": "\n".join(
                    re.sub(r"\x1b\[[0-9;]*m", "", line)
                    for line in o.get("traceback", [])
                ),
            })
    return result
