# mcp-k8s

An **MCP (Model Context Protocol)** server for Kubernetes that provides:

- `gen_manifest_with_gpt`: Generate Kubernetes manifests using **GPT-5-mini**.
- `validate_manifest`: Static sanity checks on YAML (required fields, image tags, resources, basic securityContext).
- `policy_check`: Opinionated policy gate (no `:latest`, requests/limits required, `runAsNonRoot`, no hostPath).

This server runs over **stdio** using the official MCP Python SDK and is ready for classroom labs and CI experiments.

---

## Features

- Real MCP stdio server implemented with `mcp.server.fastmcp.FastMCP`.
- Typed tools with Pydantic I/O.
- Uses OpenAI **GPT-5-mini** to synthesize manifests with pinned tags, resources, and basic security hardening.
- Works great with MCP Inspector and MCP-aware agents.
- Optional: can be adapted to streamable HTTP if you want a CI-friendly endpoint.

---

## Project Layout

```text
mcp-k8s/
├─ agent_demo.py
├─ pyproject.toml
├─ src/
│  └─ k8s_mcp/
│     ├─ __init__.py
│     ├─ server.py          # MCP stdio server (registers tools)
│     └─ k8s_checks.py      # YAML parsing and policy helpers
└─ README.md
```

### `pyproject.toml` (key parts)

```toml
[project]
name = "mcp-k8s"
version = "0.1.0"
requires-python = ">=3.10"
dependencies = [
  "mcp[cli]>=1.13.1",
  "pyyaml>=6.0.2",
  "pydantic>=2.11.7",
  "openai>=1.107.0",
  "openai-agents>=0.2.11"
]

[project.scripts]
k8s-mcp = "k8s_mcp.server:main"   # optional convenience entrypoint

[build-system]
requires = ["setuptools>=69", "wheel"]
build-backend = "setuptools.build_meta"

[tool.setuptools]
package-dir = {"" = "src"}

[tool.setuptools.packages.find]
where = ["src"]
```

---

## Prerequisites

- Python 3.10+
- [`uv`](https://github.com/astral-sh/uv) (recommended) or `pip`
- OpenAI API key with access to **gpt-5-mini**
- Optional: `kubectl` on PATH (for your own dry-runs outside the server)

---

## Install

```bash
cd mcp-k8s
UV_VENV_CLEAR=1 uv venv
source .venv/bin/activate
uv pip install -e .
```

Set your API key (same shell session):
```bash
export OPENAI_API_KEY="sk-..."
```

Windows PowerShell:
```powershell
$env:OPENAI_API_KEY="sk-..."
```

---

## Run with MCP Inspector (recommended for first test)

```bash
uv run mcp dev src/k8s_mcp/server.py
```

In the Inspector:

1. **List Tools** → you should see `gen_manifest_with_gpt`, `validate_manifest`, `policy_check`.
2. Call **`gen_manifest_with_gpt`** (example params):

   ```json
   {
     "app_name": "web",
     "kind": "Deployment",
     "image": "nginx:1.25.3",
     "port": 80,
     "expose_service": true,
     "namespace": "default",
     "replicas": 2,
     "notes": "add readiness/liveness probes; set cpu/mem requests/limits; runAsNonRoot"
   }
   ```

3. Take the returned YAML → call **`validate_manifest`**:

   ```json
   { "manifest_yaml": "<paste the YAML here>" }
   ```

4. Call **`policy_check`** (strict is default):

   ```json
   { "manifest_yaml": "<paste the YAML here>", "strict": true }
   ```

5. Iterate until `ok=true`. Then apply to your cluster if desired (outside the server):

   ```bash
   kubectl apply --dry-run=client -f manifest.yaml
   ```

---

## Run as a stdio MCP server (for agents/clients)

```bash
uv run python -m k8s_mcp.server
```

An MCP-aware client/agent can now spawn this process over stdio and call its tools.

---

## Using with an OpenAI Agents workflow

Create `agent_demo.py` in the repo root if you want a minimal agent that calls your MCP tools automatically:

```python
# agent_demo.py
import asyncio, os, sys
from agents import Agent, Runner
from agents.model_settings import ModelSettings
from agents.mcp import MCPServerStdio

async def main():
    if not os.getenv("OPENAI_API_KEY"):
        raise SystemExit("Set OPENAI_API_KEY in your environment.")

    # Start your MCP server as a subprocess via this venv's Python
    server = MCPServerStdio(
        name="k8s-ai-mcp",
        params={
            "command": sys.executable,           # use current venv's python
            "args": ["-m", "mcp_k8s.server"],    # runs src/mcp_k8s/server.py
            "cwd": os.getcwd(),                  # project root
        },
        # optional: increase timeouts if your model calls are slow
        connect_timeout=30_000,   # ms
        call_timeout=120_000,     # ms
    )

    # 1) connect before using; 2) disconnect at the end
    await server.connect()
    try:
        agent = Agent(
            name="K8s Assistant",
            instructions=("Use tools to generate and validate Kubernetes manifests. "
                          "Generate YAML, then run validate_manifest and policy_check before finalizing."),
            mcp_servers=[server],
            model="gpt-5-mini",
            model_settings=ModelSettings(tool_choice="auto"),
        )

        result = await Runner.run(
            agent,
            "Create a Deployment + ClusterIP Service for app 'web', image nginx:1.25.3, port 80, namespace default."
        )
        print("\n=== FINAL OUTPUT ===\n")
        print(result.final_output)
    finally:
        await server.disconnect()

if __name__ == "__main__":
    asyncio.run(main())
```

Run:

```bash
uv run python3 agent_demo.py
```

> Ensure `OPENAI_API_KEY` is set. The Agents SDK is a separate dependency; add it if you use this path.

---

## Tools Reference

### `gen_manifest_with_gpt`
**Input**
```json
{
  "app_name": "string",
  "kind": "Deployment|StatefulSet|Job|...",
  "image": "repo:tag",
  "port": 80,
  "expose_service": true,
  "namespace": "default",
  "replicas": 2,
  "notes": "freeform requirements"
}
```
**Output**
```json
{ "yaml": "multi-doc YAML string" }
```

### `validate_manifest`
**Input**
```json
{ "manifest_yaml": "YAML string" }
```
**Output**
```json
{ "ok": true, "findings": [ { "level": "warn|error|info", "path": "...", "message": "..." } ] }
```

### `policy_check`
**Input**
```json
{ "manifest_yaml": "YAML string", "strict": true }
```
**Output**
```json
{ "ok": false, "findings": [ ... ] }
```

---

## Streamable HTTP (optional)

This project defaults to stdio. If you prefer HTTP (for CI):
- In `server.py`, change the entrypoint to: `mcp.run(transport="streamable-http")`.
- Then call tools via the MCP HTTP endpoint or wrap with a thin HTTP facade for simple POSTs.

---

## Troubleshooting

- **Editable install error (multiple top-level modules):** You’re already using the `src/` layout to avoid this.
- **`gen_manifest_with_gpt` fails:** Ensure `OPENAI_API_KEY` is exported in the same shell.
- **Nothing happens in stdio mode:** Do not print to stdout in a stdio MCP server; it corrupts JSON-RPC.
- **kubectl checks:** This server doesn’t shell out to `kubectl`. Use `kubectl --dry-run=client` locally if you want schema checks without modifying the server.
