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
            "args": ["-m", "k8s_mcp.server"],    # runs src/k8s_mcp/server.py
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