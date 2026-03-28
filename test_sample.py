"""
Quick smoke-test for ipynb-mcp.
Starts JupyterLab, creates a notebook, adds cells, runs code, prints output.
"""
import asyncio
import sys
sys.path.insert(0, "src")

from ipynb_mcp.jupyter import JupyterServer


async def main():
    server = JupyterServer(notebook_dir="/tmp/comm/simm59", port=8888)

    print("Starting JupyterLab...")
    url = await server.start()
    print(f"  Server: {url}")

    print("\nOpening notebook...")
    result = server.open_notebook("sample.ipynb")
    path = result["path"]
    print(f"  Path: {path}")

    print("\nAdding cells...")
    server.add_cell(path, "markdown", "# Sample notebook\nCreated by ipynb-mcp test.")
    c1 = server.add_cell(path, "code", "x = 6 * 7\nprint(f'The answer is {x}')")
    c2 = server.add_cell(path, "code", "import sys\nprint(sys.version)")
    print("  Done.")

    cells = server.get_cells(path)
    print(f"\nNotebook has {len(cells)} cells:")
    for c in cells:
        print(f"  [{c['index']}] {c['cell_type']:8s} id={c['id']}  {c['source'][:50]!r}")

    print("\nRunning code cells...")
    for c in cells:
        if c["cell_type"] == "code":
            result = await server.run_cell(path, c["id"], timeout=30)
            print(f"  cell {c['id']} → status={result['status']}")
            for o in result["outputs"]:
                if o["type"] == "stream":
                    print(f"    stdout: {o['text'].strip()}")
                elif o["type"] == "error":
                    print(f"    ERROR: {o['ename']}: {o['evalue']}")

    print("\nDone. JupyterLab is running — visit:")
    print(f"  {url}/lab?token={server.token}")
    print("\nCtrl-C to stop the server.")
    try:
        await asyncio.sleep(3600)   # keep alive for up to 1 hour
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    server.stop()
    print("Server stopped.")


asyncio.run(main())
