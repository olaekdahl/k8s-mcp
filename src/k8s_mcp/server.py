import os
from typing import List, Dict, Any
from dataclasses import asdict

from mcp.server.fastmcp import FastMCP, Context
from mcp.server.session import ServerSession
from pydantic import BaseModel, Field
from openai import OpenAI

try:
    # when run as a package/module: python -m k8s_mcp.server
    from .k8s_checks import load_multi_yaml, basics, policy, Finding
except ImportError:
    # fallback if someone runs the file directly by path
    from k8s_mcp.k8s_checks import load_multi_yaml, basics, policy, Finding

# --- MCP server ---
mcp = FastMCP("k8s-ai-mcp")

def _client() -> OpenAI:
    # Requires OPENAI_API_KEY in env (or use Azure OpenAI base_url if you prefer)
    return OpenAI()

def _model() -> str:
    """
    Resolve the OpenAI model to use for text generation.

    Order of precedence:
    - `OPENAI_MODEL` environment variable if set
    - Fallback default: `gpt-4.1`
    """
    return os.getenv("OPENAI_MODEL", "gpt-4.1")

class ValidateIn(BaseModel):
    manifest_yaml: str = Field(..., description="Kubernetes YAML (one or more docs)")

class ValidateOut(BaseModel):
    ok: bool
    findings: List[Dict[str, Any]]

class PolicyIn(BaseModel):
    manifest_yaml: str
    strict: bool = True

class GenIn(BaseModel):
    app_name: str = Field(..., description="Logical app/service name")
    kind: str = Field(default="Deployment", description="K8s kind to generate")
    image: str = Field(default="nginx:1.25.3", description="Container image (pin tag!)")
    port: int = Field(default=80, description="Container port")
    expose_service: bool = Field(default=True, description="Also return a Service?")
    namespace: str = Field(default="default")
    replicas: int = Field(default=2)
    notes: str = Field(default="", description="Any extra requirements (resources, probes, env, etc.)")

class GenOut(BaseModel):
    yaml: str

# ---------- Tool: generate manifest with OpenAI model (default gpt-4.1) ----------
@mcp.tool()
def gen_manifest_with_gpt(params: GenIn) -> GenOut:
    """
    Generate a Kubernetes manifest using the selected OpenAI model.

    - Defaults to `gpt-4.1` unless `OPENAI_MODEL` environment variable is set.
    - Produces Deployment (and optional Service) YAML only, in a fenced block.

    Parameters
    - params: GenIn containing app name, kind, image, port, and options

    Returns
    - GenOut: YAML string for the generated resources
    """
    sys = (
        "You are a Kubernetes YAML generator. "
        "ONLY output YAML in a single fenced code block. "
        "Pin image tags (no ':latest'). "
        "Include resource requests/limits and securityContext (runAsNonRoot). "
        "If expose_service=true, add a ClusterIP Service. "
        "Namespace must be included. Avoid comments."
    )
    user = (
        f"Generate a {params.kind} for app '{params.app_name}' in namespace '{params.namespace}'. "
        f"Image: {params.image}. Replicas: {params.replicas}. Port: {params.port}. "
        f"Expose service: {params.expose_service}. Extra requirements: {params.notes}"
    )

    rsp = _client().responses.create(
        model=_model(),
        input=f"{sys}\n\n{user}"
    )

    text = rsp.output_text or ""
    # Extract YAML between ``` fences if present
    yaml_text = text
    if "```" in text:
        blocks = text.split("```")
        # Try to find the first fenced block
        for b in blocks:
            if b.strip().startswith("yaml") or b.strip().startswith("yml"):
                yaml_text = "\n".join(b.splitlines()[1:])
                break
            if "\n" in b and not b.strip().startswith(("yaml","yml","json","bash")):
                yaml_text = b
                break

    return GenOut(yaml=yaml_text.strip())

# ---------- Tool: validate (static checks) ----------
@mcp.tool()
def validate_manifest(params: ValidateIn) -> ValidateOut:
    """
    Run lightweight static checks on one or more Kubernetes YAML documents.

    Parameters
    - params: ValidateIn with `manifest_yaml` string (may include multi-doc YAML)

    Returns
    - ValidateOut: ok flag and list of findings (level, path, message)
    """
    try:
        docs = load_multi_yaml(params.manifest_yaml)
    except Exception as e:
        return ValidateOut(ok=False, findings=[{"level":"error","path":"<yaml>","message":f"YAML parse error: {e}"}])

    findings: List[Finding] = []
    for i, d in enumerate(docs):
        findings.extend(basics(d, i))
    ok = all(x.level != "error" for x in findings)
    return ValidateOut(ok=ok, findings=[asdict(x) for x in findings])

# ---------- Tool: policy gate (opinionated) ----------
@mcp.tool()
def policy_check(params: PolicyIn) -> ValidateOut:
    """
    Apply opinionated policy checks to Kubernetes YAML.

    Parameters
    - params: PolicyIn with `manifest_yaml` and `strict` flag (default True)

    Returns
    - ValidateOut: ok flag and list of findings from the policy gate
    """
    try:
        docs = load_multi_yaml(params.manifest_yaml)
    except Exception as e:
        return ValidateOut(ok=False, findings=[{"level":"error","path":"<yaml>","message":f"YAML parse error: {e}"}])

    findings: List[Finding] = []
    for i, d in enumerate(docs):
        findings.extend(policy(d, i, params.strict))
    ok = all(x.level != "error" for x in findings)
    return ValidateOut(ok=ok, findings=[asdict(x) for x in findings])

# ---------- Entrypoint ----------
def main():
    mcp.run()

if __name__ == "__main__":
    main()
