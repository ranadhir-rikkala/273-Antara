"""Create or update Antara's SigNoz dashboards: the operations view that replaced the ops console.

Usage: python3 scripts/signoz_dashboards.py [--signoz http://localhost:8301/signoz]
Standard library only, so it runs on the host without the project's virtualenv. Re-running updates in place.
"""

import argparse
import json
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid

OPS = "Antara operations"
APP_SERVICES = ["api", "gateway", "agent", "tools", "ingest-cpu", "ingest-gpu", "reconciler"]


class Signoz:
    def __init__(self, base: str, email: str, password: str) -> None:
        self.base = base.rstrip("/")
        self.token = self._login(email, password)

    def _call(self, method: str, path: str, body: object | None = None, token: str | None = None) -> dict:
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(f"{self.base}{path}", data=data, method=method)
        request.add_header("content-type", "application/json")
        if token:
            request.add_header("authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                raw = response.read()
        except urllib.error.HTTPError as error:
            raise SystemExit(f"SigNoz {method} {path}: {error.code} {error.read().decode()[:300]}") from error
        return json.loads(raw) if raw else {}

    def _login(self, email: str, password: str) -> str:
        context = self._call("GET", f"/api/v2/sessions/context?{urllib.parse.urlencode({'email': email})}")
        org = context["data"]["orgs"][0]["id"]
        session = self._call(
            "POST", "/api/v2/sessions/email_password", {"email": email, "password": password, "orgId": org}
        )
        return session["data"]["accessToken"]

    def request(self, method: str, path: str, body: object | None = None) -> dict:
        return self._call(method, path, body, self.token)


def field(name: str, context: str = "", data_type: str = "string") -> dict:
    return {"name": name, "signal": "", "fieldContext": context, "fieldDataType": data_type}


def traces(aggregation: str, where: str, group_by: tuple[str, ...] = (), legend: str = "") -> dict:
    return {
        "signal": "traces",
        "aggregations": [{"expression": aggregation}],
        "filter": {"expression": where},
        "groupBy": [field(name, "resource" if name == "service.name" else "") for name in group_by],
        "legend": legend or "".join("{{" + name + "}}" for name in group_by),
    }


def metric(name: str, time: str, space: str, where: str = "", group_by: tuple[str, ...] = (), legend: str = "") -> dict:
    return {
        "signal": "metrics",
        "aggregations": [
            {
                "metricName": name,
                "temporality": "",
                "timeAggregation": time,
                "spaceAggregation": space,
                "reduceTo": "last",
            }
        ],
        "filter": {"expression": where},
        "groupBy": [field(label, "attribute") for label in group_by],
        "legend": legend or "".join("{{" + label + "}}" for label in group_by),
    }


def logs(where: str, columns: list[tuple[str, str]], limit: int = 50) -> dict:
    return {
        "signal": "logs",
        "aggregations": [],
        "filter": {"expression": where},
        "groupBy": [],
        "order": [{"key": {"name": "timestamp"}, "direction": "desc"}],
        "selectFields": [field(name, context) for name, context in columns],
        "limit": limit,
        "legend": "",
    }


PANEL_KINDS = {
    "graph": ("signoz/TimeSeriesPanel", "time_series"),
    "value": ("signoz/NumberPanel", "scalar"),
    "table": ("signoz/TablePanel", "scalar"),
    "list": ("signoz/ListPanel", "raw"),
}


def panel(title: str, kind: str, query: dict, description: str = "", unit: str = "none") -> tuple[str, dict]:
    plugin_kind, query_kind = PANEL_KINDS[kind]
    if kind == "list":
        plugin_spec: dict = {"selectFields": [dict(item, signal=query["signal"]) for item in query["selectFields"]]}
    else:
        plugin_spec = {
            "visualization": {"timePreference": "global_time"},
            "formatting": {"unit": unit, "decimalPrecision": "2"},
            "thresholds": None,
        }
        if kind == "table":
            plugin_spec["formatting"] = {
                "columnUnits": {"A": unit} if unit != "none" else None,
                "decimalPrecision": "2",
            }
        if kind == "graph":
            plugin_spec["legend"] = {"position": "bottom", "mode": "list", "customColors": None}
            plugin_spec["axes"] = {"softMin": 0, "softMax": 0, "isLogScale": False}
    spec = {
        "name": "A",
        "stepInterval": 60,
        "source": "",
        "disabled": False,
        "order": [],
        "having": {"expression": ""},
        "functions": [],
        **query,
    }
    body = {
        "kind": "Panel",
        "spec": {
            "display": {"name": title, "description": description},
            "plugin": {"kind": plugin_kind, "spec": plugin_spec},
            "queries": [
                {"kind": query_kind, "spec": {"name": "A", "plugin": {"kind": "signoz/BuilderQuery", "spec": spec}}}
            ],
            "links": [],
        },
    }
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"antara/{title}")), body


APP = "service.name IN (" + ", ".join(f"'{name}'" for name in APP_SERVICES) + ")"
SERVER = f"{APP} AND kind_string = 'Server'"
BY_WORKER = ("k8s.pod.name",)

# Sections of the old ops console, each a collapsible row of (panel, width, height).
SECTIONS: list[tuple[str, list[tuple[tuple[str, dict], int, int]]]] = [
    (
        "Overview",
        [
            (
                panel(
                    "Requests",
                    "value",
                    traces("count()", "service.name = 'api' AND kind_string = 'Server'"),
                    "API requests in the selected time range",
                ),
                3,
                4,
            ),
            (
                panel(
                    "Error spans",
                    "value",
                    traces("count()", f"{APP} AND has_error = true"),
                    "Spans that ended in an error, any service",
                ),
                3,
                4,
            ),
            (
                panel(
                    "Rejected (429)",
                    "value",
                    metric("antara_api_rejected_total", "increase", "sum"),
                    "Requests the API turned away under load (backpressure)",
                ),
                3,
                4,
            ),
            (
                panel(
                    "Model busy (429)",
                    "value",
                    metric("antara_gateway_rejected_total", "increase", "sum", "reason = 'busy'"),
                    "Model calls the gateway refused because it was busy",
                ),
                3,
                4,
            ),
        ],
    ),
    (
        "Services",
        [
            (panel("Requests by service", "graph", traces("rate()", SERVER, ("service.name",)), unit="reqps"), 6, 6),
            (
                panel(
                    "p95 latency by service",
                    "graph",
                    traces("p95(duration_nano)", SERVER, ("service.name",)),
                    unit="ns",
                ),
                6,
                6,
            ),
            (
                panel(
                    "Errors by service", "graph", traces("count()", f"{APP} AND has_error = true", ("service.name",))
                ),
                6,
                6,
            ),
            (
                panel(
                    "Slowest operations",
                    "table",
                    traces("p95(duration_nano)", APP, ("service.name", "name"), legend="p95"),
                    "p95 duration per span name",
                    unit="ns",
                ),
                6,
                6,
            ),
        ],
    ),
    (
        "Workers and queues (Temporal)",
        [
            (
                panel(
                    "Temporal calls per second by worker",
                    "graph",
                    metric("temporal_request", "rate", "sum", group_by=BY_WORKER),
                    "Polls, completions and heartbeats each worker sends Temporal",
                    unit="reqps",
                ),
                6,
                6,
            ),
            (
                panel(
                    "Task slots in use by worker",
                    "graph",
                    metric("temporal_worker_task_slots_used", "avg", "sum", group_by=BY_WORKER),
                    "Work in progress on each worker; at the slot limit new tasks wait in the queue",
                ),
                6,
                6,
            ),
            (
                panel(
                    "Activity p95 by worker",
                    "graph",
                    metric("temporal_activity_execution_latency.bucket", "rate", "p95", group_by=BY_WORKER),
                    "How long activities take to run",
                    unit="ms",
                ),
                6,
                6,
            ),
            (
                panel(
                    "Pollers per worker",
                    "graph",
                    metric("temporal_num_pollers", "avg", "sum", group_by=BY_WORKER),
                    "A worker with no pollers is not taking work",
                ),
                6,
                6,
            ),
            (
                panel(
                    "Queue backlog",
                    "graph",
                    metric("antara_queue_backlog", "max", "max", group_by=("queue",)),
                    "Tasks waiting in each of the five Temporal task queues, sampled every 5 s by the API",
                ),
                6,
                6,
            ),
            (
                panel(
                    "Documents processing",
                    "graph",
                    metric("antara_documents_processing", "max", "max"),
                    "Uploaded documents not yet ready or failed; back at 0 when a load test has drained",
                ),
                6,
                6,
            ),
        ],
    ),
    (
        "Model gateway",
        [
            (
                panel(
                    "Model calls",
                    "graph",
                    traces("rate()", "service.name = 'gateway' AND kind_string = 'Server'", ("name",)),
                    unit="reqps",
                ),
                6,
                6,
            ),
            (
                panel(
                    "Model call p95",
                    "graph",
                    metric("antara_gateway_upstream_seconds.bucket", "rate", "p95", group_by=("kind",)),
                    "Time the model server takes per call, chat and embeddings",
                    unit="s",
                ),
                6,
                6,
            ),
            (
                panel(
                    "Model calls in flight",
                    "graph",
                    metric("antara_gateway_inflight", "max", "sum", group_by=("kind",)),
                    "Calls the gateway is holding open; it caps these and queues the rest",
                ),
                12,
                5,
            ),
        ],
    ),
    (
        "Events and logs",
        [
            (
                panel(
                    "Ops event log",
                    "list",
                    logs(
                        "ops.kind EXISTS",
                        [
                            ("timestamp", ""),
                            ("ops.kind", "attribute"),
                            ("ops.actor", "attribute"),
                            ("ops.detail", "attribute"),
                        ],
                    ),
                    "Chaos runs, egress checks, incident updates and reconciler runs, newest first",
                ),
                12,
                7,
            ),
            (
                panel(
                    "Warnings and errors",
                    "list",
                    logs(
                        f"{APP} AND severity_text IN ('WARNING', 'WARN', 'ERROR', 'CRITICAL')",
                        [("timestamp", ""), ("service.name", "resource"), ("body", "")],
                    ),
                ),
                12,
                7,
            ),
        ],
    ),
]


K8S = "Antara Kubernetes"
NS = "k8s.namespace.name = 'antara'"
POD, CONTAINER, NODE = ("k8s.pod.name",), ("k8s.container.name",), ("k8s.node.name",)

# Pods, containers and nodes, from kubeletstats (each node) and k8s_cluster (cluster state).
K8S_SECTIONS: list[tuple[str, list[tuple[tuple[str, dict], int, int]]]] = [
    (
        "Cluster",
        [
            (
                panel(
                    "Nodes ready", "value", metric("k8s.node.condition_ready", "latest", "sum"), "Nodes reporting Ready"
                ),
                3,
                4,
            ),
            (
                panel(
                    "Containers ready",
                    "value",
                    metric("k8s.container.ready", "latest", "sum", NS),
                    "Containers passing their readiness checks",
                ),
                3,
                4,
            ),
            (
                panel(
                    "Container restarts",
                    "value",
                    metric("k8s.container.restarts", "latest", "sum", NS),
                    "Restarts since each container started; a rising number means a crash loop",
                ),
                3,
                4,
            ),
            (
                panel(
                    "Pods",
                    "value",
                    metric("k8s.pod.phase", "latest", "count", NS),
                    "Pods in the antara namespace; the phase table below shows any not running",
                ),
                3,
                4,
            ),
        ],
    ),
    (
        "Nodes",
        [
            (
                panel(
                    "Node CPU",
                    "graph",
                    metric("k8s.node.cpu.usage", "avg", "sum", group_by=NODE),
                    "CPU cores in use on each node",
                ),
                6,
                6,
            ),
            (
                panel(
                    "Node memory",
                    "graph",
                    metric("k8s.node.memory.working_set", "avg", "sum", group_by=NODE),
                    "Memory in use on each node",
                    unit="bytes",
                ),
                6,
                6,
            ),
        ],
    ),
    (
        "Pods",
        [
            (
                panel(
                    "CPU by pod", "graph", metric("k8s.pod.cpu.usage", "avg", "sum", NS, POD), "CPU cores each pod uses"
                ),
                6,
                7,
            ),
            (
                panel(
                    "Memory by pod",
                    "graph",
                    metric("k8s.pod.memory.working_set", "avg", "sum", NS, POD),
                    "Working-set memory, what the kernel counts against limits",
                    unit="bytes",
                ),
                6,
                7,
            ),
            (
                panel(
                    "Network received by pod",
                    "graph",
                    metric("k8s.pod.network.io", "rate", "sum", f"{NS} AND direction = 'receive'", POD),
                    unit="binBps",
                ),
                6,
                6,
            ),
            (
                panel(
                    "Pod phase",
                    "table",
                    metric("k8s.pod.phase", "latest", "max", NS, POD),
                    "1 Pending, 2 Running, 3 Succeeded, 4 Failed, 5 Unknown",
                ),
                6,
                6,
            ),
        ],
    ),
    (
        "Containers",
        [
            (
                panel(
                    "CPU by container",
                    "graph",
                    metric("container.cpu.usage", "avg", "sum", NS, CONTAINER),
                    "CPU cores each container uses",
                ),
                6,
                7,
            ),
            (
                panel(
                    "Memory by container",
                    "graph",
                    metric("container.memory.working_set", "avg", "sum", NS, CONTAINER),
                    unit="bytes",
                ),
                6,
                7,
            ),
            (
                panel(
                    "Memory limit by container",
                    "table",
                    metric("k8s.container.memory_limit", "latest", "max", NS, ("k8s.pod.name", "k8s.container.name")),
                    "The cap each container runs under",
                    unit="bytes",
                ),
                6,
                7,
            ),
            (
                panel(
                    "Restarts by container",
                    "table",
                    metric("k8s.container.restarts", "latest", "max", NS, ("k8s.pod.name", "k8s.container.name")),
                    "Restarts since the pod started",
                ),
                6,
                7,
            ),
        ],
    ),
    (
        "Workloads",
        [
            (
                panel(
                    "Deployments available",
                    "graph",
                    metric("k8s.deployment.available", "latest", "sum", NS, ("k8s.deployment.name",)),
                    "Pods available per deployment; KEDA scales the workers",
                ),
                6,
                6,
            ),
            (
                panel(
                    "StatefulSets ready",
                    "graph",
                    metric("k8s.statefulset.ready_pods", "latest", "sum", NS, ("k8s.statefulset.name",)),
                    "Ready pods per StatefulSet: databases, object store, model server, SigNoz",
                ),
                6,
                6,
            ),
        ],
    ),
]


def build(name: str, description: str, sections: list) -> dict:
    panels, layouts = {}, []
    for title, items in sections:
        grid, x, y, line = [], 0, 0, 0
        for (key, body), width, height in items:
            if x + width > 12:
                x, y, line = 0, y + line, 0
            panels[key] = body
            grid.append({"x": x, "y": y, "width": width, "height": height, "content": {"$ref": f"#/spec/panels/{key}"}})
            x, line = x + width, max(line, height)
        layouts.append(
            {"kind": "Grid", "spec": {"display": {"title": title, "collapse": {"open": True}}, "items": grid}}
        )
    return {
        "schemaVersion": "v6",
        "image": "/assets/Icons/eight-ball",
        "generateName": True,
        "tags": [],
        "spec": {
            "display": {"name": name, "description": description},
            "variables": [],
            "panels": panels,
            "layouts": layouts,
            "duration": "1h",
            "refreshInterval": "30s",
            "links": [],
        },
    }


def operations_dashboard() -> dict:
    return build(
        OPS,
        "Live view of the Antara stack: traffic, latency, errors, Temporal workers, the model gateway and the ops "
        "event log. Actions (chaos, egress, incidents) are on the helpdesk's Operations page.",
        SECTIONS,
    )


def node_section(label: str, node: str, note: str) -> tuple[str, list]:
    on_node = f"k8s.node.name = '{node}'"
    return (
        f"{label} · {node}" + (f" · {note}" if note else ""),
        [
            (
                panel(
                    f"{label} ready",
                    "value",
                    metric("k8s.node.condition_ready", "latest", "sum", on_node),
                    f"1 when {node} reports Ready, 0 when it is down",
                ),
                2,
                4,
            ),
            (
                panel(
                    f"{label} Antara pods",
                    "value",
                    metric("k8s.pod.phase", "latest", "count", f"{NS} AND {on_node}"),
                    "Antara pods on this node; a drained node keeps only its log collector",
                ),
                2,
                4,
            ),
            (
                panel(
                    f"{label} CPU cores",
                    "value",
                    metric("k8s.node.cpu.usage", "avg", "sum", on_node),
                    "CPU cores in use on this node",
                ),
                2,
                4,
            ),
            (
                panel(
                    f"{label} Antara pods over time",
                    "graph",
                    metric("k8s.pod.phase", "latest", "count", f"{NS} AND {on_node}", legend=label),
                    "Falls when the node is drained and its pods move to the other nodes",
                ),
                6,
                4,
            ),
        ],
    )


def kubernetes_dashboard(nodes: list[tuple[str, str, str]] = ()) -> dict:
    sections = K8S_SECTIONS[:1] + [node_section(*node) for node in nodes] + K8S_SECTIONS[1:]
    return build(
        K8S,
        "Nodes, pods and containers of the antara namespace: health, CPU, memory, network and restarts.",
        sections,
    )


def parse_node(text: str) -> tuple[str, str, str]:
    label, node, *note = text.split("=", 2)
    return label, node, note[0] if note else ""


def upsert(signoz: Signoz, board: dict) -> str:
    """Replace any dashboard with the same name, so re-running never leaves duplicates."""
    name = board["spec"]["display"]["name"]
    existing = signoz.request("GET", "/api/v2/dashboards").get("data", {}).get("dashboards") or []
    for item in existing:
        if ((item.get("spec") or {}).get("display") or {}).get("name") == name:
            signoz.request("DELETE", f"/api/v2/dashboards/{item['id']}")
    return str(signoz.request("POST", "/api/v2/dashboards", board)["data"]["id"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--signoz", default=os.environ.get("SIGNOZ_PUBLIC_URL", "http://localhost:8301/signoz"))
    parser.add_argument("--email", default=os.environ.get("SIGNOZ_EMAIL", "admin@antara.local"))
    parser.add_argument("--password", default=os.environ.get("SIGNOZ_PASSWORD", "Antara-Observe-2026!"))
    parser.add_argument("--kubernetes", action="store_true", help="also create the pods and containers dashboard")
    parser.add_argument(
        "--node", action="append", default=[], type=parse_node, help="LABEL=NODE[=NOTE]: a section for one node"
    )
    args = parser.parse_args()
    signoz = Signoz(args.signoz, args.email, args.password)
    boards = [operations_dashboard()] + ([kubernetes_dashboard(args.node)] if args.kubernetes else [])
    for board in boards:
        board_id = upsert(signoz, board)
        print(f"SigNoz dashboard '{board['spec']['display']['name']}': {args.signoz.rstrip('/')}/dashboard/{board_id}")


if __name__ == "__main__":
    main()
