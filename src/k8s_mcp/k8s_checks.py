from dataclasses import dataclass
from typing import Any, Dict, List, Optional
import yaml

@dataclass
class Finding:
    level: str  # "error" | "warn" | "info"
    path: str
    message: str

def load_multi_yaml(text: str) -> List[dict]:
    docs = list(yaml.safe_load_all(text))
    return [d for d in docs if d]

def _dig(d: dict, path: List[str]) -> Optional[Any]:
    cur = d
    for p in path:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(p)
        if cur is None:
            return None
    return cur

def _has_latest_tag(image: str) -> bool:
    return (":" not in image) or image.endswith(":latest")

def _is_deprecated(api: str, kind: str) -> bool:
    return (api, kind) in {
        ("extensions/v1beta1", "Ingress"),
        ("apps/v1beta1", "Deployment"),
        ("apps/v1beta2", "Deployment"),
        ("batch/v1beta1", "CronJob"),
    }

def basics(doc: dict, idx: int) -> List[Finding]:
    f: List[Finding] = []
    api = doc.get("apiVersion")
    kind = doc.get("kind")
    meta = doc.get("metadata") or {}
    name = meta.get("name")

    if not api:  f.append(Finding("error", f"[{idx}].apiVersion", "apiVersion is required"))
    if not kind: f.append(Finding("error", f"[{idx}].kind", "kind is required"))
    if not name: f.append(Finding("error", f"[{idx}].metadata.name", "metadata.name is required"))
    if api and kind and _is_deprecated(api, kind):
        f.append(Finding("warn", f"[{idx}].apiVersion", f"Deprecated apiVersion for {kind}: {api}"))

    pod_spec = None
    if kind in ("Deployment","StatefulSet","DaemonSet","ReplicaSet","Job","CronJob"):
        pod_spec = _dig(doc, ["spec","template","spec"])
    elif kind == "Pod":
        pod_spec = _dig(doc, ["spec"])

    if pod_spec:
        containers = (pod_spec.get("containers") or []) + (pod_spec.get("initContainers") or [])
        if not containers:
            f.append(Finding("warn", f"[{idx}].spec.template.spec.containers", "No containers found"))
        for ci, c in enumerate(containers):
            image = c.get("image")
            if not image:
                f.append(Finding("error", f"[{idx}].containers[{ci}].image", "Container image is required"))
            elif _has_latest_tag(image):
                f.append(Finding("warn", f"[{idx}].containers[{ci}].image", "Avoid ':latest' or missing tag"))
            resources = c.get("resources") or {}
            if not resources.get("requests"):
                f.append(Finding("warn", f"[{idx}].containers[{ci}].resources.requests", "Set resource requests"))
            if not resources.get("limits"):
                f.append(Finding("warn", f"[{idx}].containers[{ci}].resources.limits", "Set resource limits"))
            sc = c.get("securityContext") or {}
            if sc.get("runAsNonRoot") is not True and sc.get("runAsUser") in (None, 0):
                f.append(Finding("warn", f"[{idx}].containers[{ci}].securityContext",
                                 "Recommend runAsNonRoot: true and non-root UID"))

        for vi, v in enumerate(pod_spec.get("volumes") or []):
            if "hostPath" in v:
                f.append(Finding("warn", f"[{idx}].spec.volumes[{vi}].hostPath", "hostPath discouraged"))
    return f

def policy(doc: dict, idx: int, strict: bool) -> List[Finding]:
    f: List[Finding] = []
    kind = doc.get("kind")
    pod_spec = None
    if kind in ("Deployment","StatefulSet","DaemonSet","ReplicaSet","Job","CronJob"):
        pod_spec = _dig(doc, ["spec","template","spec"])
    elif kind == "Pod":
        pod_spec = _dig(doc, ["spec"])
    if not pod_spec:
        return f

    containers = (pod_spec.get("containers") or []) + (pod_spec.get("initContainers") or [])
    for ci, c in enumerate(containers):
        image = c.get("image") or ""
        if _has_latest_tag(image):
            f.append(Finding("error" if strict else "warn", f"[{idx}].containers[{ci}].image",
                             "Policy: explicit, non-latest image tags required"))
        resources = c.get("resources") or {}
        if not resources.get("requests") or not resources.get("limits"):
            f.append(Finding("error" if strict else "warn", f"[{idx}].containers[{ci}].resources",
                             "Policy: requests and limits must be set"))
        sc = c.get("securityContext") or {}
        if not sc.get("runAsNonRoot", False):
            f.append(Finding("error" if strict else "warn", f"[{idx}].containers[{ci}].securityContext",
                             "Policy: runAsNonRoot: true required"))
        if sc.get("allowPrivilegeEscalation") is not False:
            f.append(Finding("error" if strict else "warn", f"[{idx}].containers[{ci}].securityContext",
                             "Policy: allowPrivilegeEscalation: false required"))

    for vi, v in enumerate(pod_spec.get("volumes") or []):
        if "hostPath" in v:
            f.append(Finding("error" if strict else "warn",
                             f"[{idx}].spec.volumes[{vi}].hostPath",
                             "Policy: hostPath volumes are not allowed"))
    return f
