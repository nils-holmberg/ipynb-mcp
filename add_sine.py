"""Connect to the already-running JupyterLab and add a sine curve plot."""
import asyncio, sys
sys.path.insert(0, "src")

from ipynb_mcp.jupyter import JupyterServer

PATH = "sample.ipynb"
TOKEN = "13033833bc0641f085d2e240d5a6d890"

async def main():
    server = JupyterServer(notebook_dir="/tmp/comm/simm59", port=8888)
    server.token = TOKEN
    server.base_url = "http://localhost:8888"  # reuse existing session — no start() needed

    # Add a markdown heading
    server.add_cell(PATH, "markdown", "## Sine curve\nA simple matplotlib visualization.")

    # Add the plot code
    plot_src = """\
import numpy as np
import matplotlib.pyplot as plt

x = np.linspace(0, 2 * np.pi, 300)
y = np.sin(x)

fig, ax = plt.subplots(figsize=(8, 3))
ax.plot(x, y, color="steelblue", linewidth=2)
ax.set_title("Sine curve")
ax.set_xlabel("x")
ax.set_ylabel("sin(x)")
ax.grid(True, alpha=0.3)
plt.tight_layout()
plt.show()
"""
    r = server.add_cell(PATH, "code", plot_src)
    cell_id = r["id"]
    print(f"Added code cell: {cell_id}")

    # Execute it
    print("Running cell...")
    result = await server.run_cell(PATH, cell_id, timeout=30)
    print(f"Status: {result['status']}")
    for o in result["outputs"]:
        if o["type"] == "error":
            print(f"  ERROR: {o['ename']}: {o['evalue']}")
        else:
            print(f"  output type: {o['type']}")

asyncio.run(main())
