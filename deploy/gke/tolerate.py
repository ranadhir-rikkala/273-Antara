import json
import sys

ARM = {"key": "kubernetes.io/arch", "operator": "Equal", "value": "arm64", "effect": "NoSchedule"}
EVERYWHERE = {"operator": "Exists"}


def pod_specs(item):
    kind = item.get("kind")
    spec = item.get("spec", {})
    if kind in ("Deployment", "StatefulSet", "DaemonSet", "Job", "ReplicaSet"):
        yield kind, spec.get("template", {}).get("spec")
    elif kind == "CronJob":
        yield kind, spec.get("jobTemplate", {}).get("spec", {}).get("template", {}).get("spec")
    elif kind == "ClickHouseInstallation":
        for template in spec.get("templates", {}).get("podTemplates", []):
            yield kind, template.get("spec")


def tolerate(item):
    for kind, spec in pod_specs(item):
        if spec is None:
            continue
        tolerations = spec.setdefault("tolerations", [])
        wanted = EVERYWHERE if kind == "DaemonSet" else ARM
        if wanted not in tolerations:
            tolerations.append(wanted)
    return item


def documents(text):
    decoder = json.JSONDecoder()
    position = 0
    while True:
        while position < len(text) and text[position].isspace():
            position += 1
        if position >= len(text):
            return
        document, position = decoder.raw_decode(text, position)
        yield from document["items"] if document.get("kind") == "List" else [document]


items = [tolerate(item) for item in documents(sys.stdin.read())]
json.dump({"apiVersion": "v1", "kind": "List", "items": items}, sys.stdout)
