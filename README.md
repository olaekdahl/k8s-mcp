# mcp-k8s

An **MCP (Model Context Protocol)** server for Kubernetes that provides:

- `gen_manifest_with_gpt`: Generate Kubernetes manifests using an OpenAI model (default **gpt-4.1**).
- `validate_manifest`: Static sanity checks on YAML (required fields, image tags, resources, basic securityContext).
- `policy_check`: Opinionated policy gate (no `:latest`, requests/limits required, `runAsNonRoot`, no hostPath).
- `apply_manifest`: Apply YAML to the current cluster using `kubectl apply -f -`.
- `list_kube_targets`: List kube contexts and namespaces to help target clusters/namespaces.

This server runs over **stdio** using the official MCP Python SDK and is ready for classroom labs and CI experiments.

---

## Features

- Real MCP stdio server implemented with `mcp.server.fastmcp.FastMCP`.
- Typed tools with Pydantic I/O.
- Uses an OpenAI model (default **gpt-4.1**) to synthesize manifests with pinned tags, resources, and basic security hardening.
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
- OpenAI API key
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

## Model selection

By default, the server uses `gpt-4.1`. To select a different model, set the `OPENAI_MODEL` environment variable in the shell that launches the server or your agent:

```bash
export OPENAI_MODEL="gpt-4o-mini"
```

The `gen_manifest_with_gpt` tool will pick up this value automatically.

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
    if "OPENAI_API_KEY" not in os.environ:
        raise SystemExit("Set OPENAI_API_KEY")

    server = MCPServerStdio(
        params={
            "command": sys.executable,
            "args": ["-m", "k8s_mcp.server"],
            "cwd": os.getcwd(),
            "env": dict(os.environ),
        },
        cache_tools_list=True,
        name="k8s-ai-mcp",
        client_session_timeout_seconds=60.0,  # optional read timeout
    )

    # Connect once; no explicit disconnect needed
    await server.connect()

    agent = Agent(
        name="K8s Assistant",
        instructions=("Use tools to generate and validate Kubernetes manifests. "
                      "Validate and pass policy checks before finalizing."),
        mcp_servers=[server],
        model=os.getenv("OPENAI_MODEL", "gpt-4.1"),
        model_settings=ModelSettings(tool_choice="auto"),
    )

    result = await Runner.run(
        agent,
        "Create a Deployment + ClusterIP Service for app 'web', image nginx:1.25.3, port 80, namespace default."
    )
    print("\n=== FINAL OUTPUT ===\n")
    print(result.final_output)
    await asyncio.sleep(0.2)

if __name__ == "__main__":
    asyncio.run(main())
```

Run:

```bash
uv run python3 agent_demo.py
```

> There's a teardown stacktrace at the end of the run that can be ignored.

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

### `apply_manifest`
**Input**

```json
{
    "manifest_yaml": "multi-doc YAML string",
    "namespace": "default",
    "kubeconfig": "/path/to/kubeconfig",
    "context": "my-context",
    "server": "https://api.example:6443",
    "dry_run": false
}
```

**Output**

```json
{ "applied": true, "returncode": 0, "stdout": "...", "stderr": "" }
```

### `list_kube_targets`
**Input**

```json
{
    "kubeconfig": "/path/to/kubeconfig",
    "context": "my-context",
    "server": "https://api.example:6443"
}
```

**Output**

```json
{
    "kubectl_found": true,
    "current_context": "kind-kind",
    "contexts": ["kind-kind", "gke-prod"],
    "namespaces": ["default", "kube-system", "dev"],
    "stderr": ""
}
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
