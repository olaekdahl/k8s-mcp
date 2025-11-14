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