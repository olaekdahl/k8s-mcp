import os
import shutil
import subprocess
import json
from typing import List, Dict, Any, Optional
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
    manifest_yaml: str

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

    return GenOut(manifest_yaml=yaml_text.strip())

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

# ---------- Tool: apply manifest (executes kubectl) ----------
class ApplyIn(BaseModel):
    manifest_yaml: str = Field(..., description="Kubernetes YAML to apply (one or more docs)")
    namespace: Optional[str] = Field(default=None, description="Target namespace (optional)")
    kubeconfig: Optional[str] = Field(default=None, description="Path to kubeconfig (overrides env)")
    context: Optional[str] = Field(default=None, description="Kubeconfig context name (optional)")
    server: Optional[str] = Field(default=None, description="API server URL (optional)")
    dry_run: bool = Field(default=False, description="If true, uses --dry-run=client")

class ApplyOut(BaseModel):
    applied: bool
    returncode: int
    stdout: str
    stderr: str

@mcp.tool()
def apply_manifest(params: ApplyIn) -> ApplyOut:
    """
    Apply Kubernetes resources to the current cluster using `kubectl apply -f -`.

    - Reads YAML from stdin (`-f -`) so multi-doc is supported.
    - Optional flags: namespace, context, kubeconfig, server, and dry-run.

    Parameters
    - params: ApplyIn with `manifest_yaml` and optional targeting flags

    Returns
    - ApplyOut: success flag, return code, and captured stdout/stderr
    """
    if shutil.which("kubectl") is None:
        return ApplyOut(
            applied=False,
            returncode=127,
            stdout="",
            stderr="kubectl not found on PATH"
        )

    cmd = ["kubectl", "apply", "-f", "-"]
    if params.namespace:
        cmd += ["-n", params.namespace]
    if params.context:
        cmd += ["--context", params.context]
    if params.kubeconfig:
        cmd += ["--kubeconfig", params.kubeconfig]
    if params.server:
        cmd += ["--server", params.server]
    if params.dry_run:
        cmd += ["--dry-run=client"]

    try:
        proc = subprocess.run(
            cmd,
            input=params.manifest_yaml,
            text=True,
            capture_output=True,
            check=False,
            env=os.environ.copy(),
        )
        return ApplyOut(
            applied=(proc.returncode == 0),
            returncode=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
        )
    except Exception as e:
        return ApplyOut(
            applied=False,
            returncode=1,
            stdout="",
            stderr=f"kubectl apply failed: {e}"
        )

class KubeTargetsIn(BaseModel):
    kubeconfig: Optional[str] = Field(default=None, description="Path to kubeconfig (optional)")
    context: Optional[str] = Field(default=None, description="Kubeconfig context name (optional)")
    server: Optional[str] = Field(default=None, description="API server URL (optional)")

class KubeTargetsOut(BaseModel):
    kubectl_found: bool
    current_context: Optional[str]
    contexts: List[str]
    namespaces: List[str]
    stderr: str

@mcp.tool()
def list_kube_targets(params: KubeTargetsIn) -> KubeTargetsOut:
    """
    List available Kubernetes contexts and namespaces using kubectl.

    - Returns the current context, all context names, and namespace names.
    - Optional flags: kubeconfig, context, server.

    Parameters
    - params: KubeTargetsIn with optional targeting flags

    Returns
    - KubeTargetsOut: presence of kubectl, current context, lists, and stderr
    """
    if shutil.which("kubectl") is None:
        return KubeTargetsOut(
            kubectl_found=False,
            current_context=None,
            contexts=[],
            namespaces=[],
            stderr="kubectl not found on PATH",
        )

    base_flags: List[str] = []
    if params.context:
        base_flags += ["--context", params.context]
    if params.kubeconfig:
        base_flags += ["--kubeconfig", params.kubeconfig]
    if params.server:
        base_flags += ["--server", params.server]

    stderr_parts: List[str] = []

    # current context
    current_ctx = None
    try:
        p = subprocess.run(
            ["kubectl", "config", "current-context", *base_flags],
            text=True,
            capture_output=True,
            check=False,
        )
        if p.returncode == 0:
            current_ctx = p.stdout.strip() or None
        else:
            stderr_parts.append(p.stderr.strip())
    except Exception as e:
        stderr_parts.append(f"current-context error: {e}")

    # contexts
    contexts: List[str] = []
    try:
        p = subprocess.run(
            ["kubectl", "config", "get-contexts", "-o", "name", *base_flags],
            text=True,
            capture_output=True,
            check=False,
        )
        if p.returncode == 0:
            contexts = [ln.strip() for ln in p.stdout.splitlines() if ln.strip()]
        else:
            stderr_parts.append(p.stderr.strip())
    except Exception as e:
        stderr_parts.append(f"get-contexts error: {e}")

    # namespaces
    namespaces: List[str] = []
    try:
        p = subprocess.run(
            ["kubectl", "get", "namespaces", "-o", "json", *base_flags],
            text=True,
            capture_output=True,
            check=False,
        )
        if p.returncode == 0:
            data = json.loads(p.stdout) if p.stdout else {}
            items = data.get("items", []) if isinstance(data, dict) else []
            for it in items:
                md = it.get("metadata", {})
                name = md.get("name")
                if name:
                    namespaces.append(name)
        else:
            stderr_parts.append(p.stderr.strip())
    except Exception as e:
        stderr_parts.append(f"get namespaces error: {e}")

    return KubeTargetsOut(
        kubectl_found=True,
        current_context=current_ctx,
        contexts=contexts,
        namespaces=namespaces,
        stderr="\n".join([s for s in stderr_parts if s]),
    )

# ---------- Entrypoint ----------
def main():
    mcp.run()

if __name__ == "__main__":
    main()
