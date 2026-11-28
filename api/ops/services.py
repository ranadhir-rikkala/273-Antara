import asyncio
import html
import ipaddress
import re
import uuid
from collections.abc import Awaitable
from datetime import datetime, timedelta
from typing import Any

from agent.triage import SYSTEMS
from api.ops.ports import (
    BoundaryLog,
    Cluster,
    EgressProbe,
    IncidentDesk,
    MetricsReader,
    ModelControl,
    OpsStore,
    QueueReader,
    ReconcilerTrigger,
    TextEmbedder,
    WorkflowReader,
)
from common.models import UserContext
from common.queues import AGENT, INGEST_CPU, INGEST_GPU, RECONCILER, TOOLS

QUEUES = (INGEST_CPU, INGEST_GPU, AGENT, TOOLS, RECONCILER)
KILLABLE = ("agent", "tools", "ingest-cpu", "ingest-gpu", "reconciler", "api", "gateway")
GPU_LANE = "ingest-gpu"
AGENT_WORKERS = "agent"
REBALANCE = (
    "api",
    "agent",
    "tools",
    "ingest-cpu",
    "ingest-gpu",
    "reconciler",
    "gateway",
    "temporal",
    "temporal-ui",
    "otel-collector",
)
STATELESS_OWNER = "ReplicaSet"
JOB_OWNER = "Job"
OPERATOR_GROUP = "operators"
MIN_OUTAGE_SECONDS, MAX_OUTAGE_SECONDS = 5, 300
MAX_FLOOD_DOCS, MAX_FLOOD_QUESTIONS = 300, 100
RECENT_WORKFLOWS, OPEN_INCIDENTS, RECENT_EVENTS = 40, 50, 25
REJECTED_QUERY = "sum(antara_api_rejected_total)"
MODEL_BUSY_QUERY = 'sum(antara_gateway_rejected_total{reason="busy"})'
POD_LABEL = "k8s.pod.name"
THROUGHPUT_QUERY = f'sum by ("{POD_LABEL}") (rate({{"temporal_activity_execution_latency.count"}}[1m]))'


class ChaosError(Exception):
    pass


class NothingToBreakError(Exception):
    pass


def can_operate(user: UserContext) -> bool:
    return OPERATOR_GROUP in user.groups


async def _safe[T](call: Awaitable[T]) -> tuple[T | None, str | None]:
    try:
        return await call, None
    except Exception as error:
        return None, f"{type(error).__name__}: {error}"


def summarize(
    pods: list[dict[str, Any]], queues: list[dict[str, Any]], workflows: list[dict[str, Any]], counts: dict[str, Any]
) -> dict[str, Any]:
    return {
        "pods_ready": sum(1 for pod in pods if pod["ready"] and not pod["terminating"]),
        "pods_total": len(pods),
        "backlog": sum(queue.get("backlog", 0) for queue in queues),
        "workflows_running": sum(1 for workflow in workflows if workflow["status"] == "RUNNING"),
        "approvals_pending": counts.get("approvals_pending", 0),
        "incidents_open": counts.get("incidents_open", 0),
    }


async def snapshot(
    queues: QueueReader,
    workflows: WorkflowReader,
    cluster: Cluster,
    model: ModelControl,
    metrics: MetricsReader,
    store: OpsStore,
) -> dict[str, Any]:
    queue_results = await asyncio.gather(*(_safe(queues.stats(name)) for name in QUEUES))
    queue_rows = [
        {"name": name, "backlog": stats.backlog, "pollers": stats.pollers}
        if stats is not None
        else {"name": name, "error": error}
        for name, (stats, error) in zip(QUEUES, queue_results, strict=True)
    ]
    (pods, pods_error), (recent, workflows_error), (health, model_error), (nodes, _) = await asyncio.gather(
        _safe(cluster.pods()), _safe(workflows.recent(RECENT_WORKFLOWS)), _safe(model.health()), _safe(cluster.nodes())
    )
    (rejected, _), (model_busy, _), (throughput, _) = await asyncio.gather(
        _safe(metrics.scalar(REJECTED_QUERY)),
        _safe(metrics.scalar(MODEL_BUSY_QUERY)),
        _safe(metrics.by_label(THROUGHPUT_QUERY, POD_LABEL)),
    )
    counts, incidents, events = await asyncio.gather(
        store.counts(), store.open_incidents(OPEN_INCIDENTS), store.events(RECENT_EVENTS)
    )
    pods = [pod for pod in pods or [] if pod.get("phase") != "Succeeded" and pod.get("owner") != JOB_OWNER]
    recent = recent or []
    return {
        "summary": summarize(pods, queue_rows, recent, counts),
        "queues": queue_rows,
        "pods": pods,
        "nodes": nodes or [],
        "workflows": recent,
        "model": health or {"ok": False},
        "metrics": {
            "rejected_429": rejected,
            "model_busy_429": model_busy,
            "activities_per_second": throughput or {},
        },
        "counts": counts,
        "incidents": incidents,
        "events": events,
        "errors": {
            key: value
            for key, value in (("pods", pods_error), ("workflows", workflows_error), ("model", model_error))
            if value
        },
    }


def pick_pod(pods: list[dict[str, Any]], target: str) -> str:
    for pod in pods:
        if pod["app"] == target and pod["ready"] and not pod["terminating"]:
            return pod["name"]
    raise NothingToBreakError(f"No running {target} pod to kill")


async def kill_worker(target: str, cluster: Cluster, store: OpsStore, actor: str) -> str:
    if target not in KILLABLE:
        raise ChaosError(f"Choose one of {', '.join(KILLABLE)}")
    name = pick_pod(await cluster.pods(), target)
    await cluster.delete_pod(name)
    await store.record("chaos.kill-worker", actor, {"target": target, "pod": name})
    return name


async def model_outage(seconds: float, model: ModelControl, store: OpsStore, actor: str) -> None:
    if not MIN_OUTAGE_SECONDS <= seconds <= MAX_OUTAGE_SECONDS:
        raise ChaosError(f"Outage must last {MIN_OUTAGE_SECONDS}-{MAX_OUTAGE_SECONDS} seconds")
    await model.fail_for(seconds)
    await store.record("chaos.model-outage", actor, {"seconds": seconds})


async def gpu_lane(down: bool, cluster: Cluster, store: OpsStore, actor: str) -> None:
    await cluster.pause_scaling(GPU_LANE, 0 if down else None)
    await store.record("chaos.gpu-lane-down" if down else "chaos.gpu-lane-restored", actor, {"lane": GPU_LANE})


async def agent_workers(down: bool, cluster: Cluster, store: OpsStore, actor: str) -> None:
    await cluster.pause_scaling(AGENT_WORKERS, 0 if down else None)
    kind = "chaos.agent-workers-stopped" if down else "chaos.agent-workers-restored"
    await store.record(kind, actor, {"workers": AGENT_WORKERS})


async def worker_node(down: bool, cluster: Cluster, store: OpsStore, actor: str) -> dict[str, Any]:
    workers = [node["name"] for node in await cluster.nodes() if not node["control_plane"]]
    if not workers:
        raise NothingToBreakError("This cluster has no worker node")
    node = workers[0]
    await cluster.cordon(node, down)
    if not down:
        for deployment in REBALANCE:
            await cluster.restart(deployment)
        await store.record("chaos.node-restored", actor, {"node": node})
        return {"node": node, "moved": []}
    pods = await cluster.pods()
    moved = [pod["name"] for pod in pods if pod.get("node") == node and pod.get("owner") == STATELESS_OWNER]
    for name in moved:
        await cluster.delete_pod(name)
    await store.record("chaos.node-drained", actor, {"node": node, "moved": len(moved)})
    return {"node": node, "moved": moved}


async def corrupt_index(store: OpsStore, actor: str) -> dict[str, Any]:
    document = await store.corrupt_latest_document()
    if document is None:
        raise NothingToBreakError("No READY document to corrupt")
    await store.record("chaos.corrupt-index", actor, document)
    return document


async def run_reconciler(trigger: ReconcilerTrigger, store: OpsStore, actor: str) -> None:
    await trigger.run_now()
    await store.record("ops.reconciler-triggered", actor, {})


def validate_flood(docs: int, questions: int) -> tuple[int, int]:
    if not (0 <= docs <= MAX_FLOOD_DOCS and 0 <= questions <= MAX_FLOOD_QUESTIONS) or docs + questions == 0:
        raise ChaosError(f"Flood with 1-{MAX_FLOOD_DOCS} documents and 0-{MAX_FLOOD_QUESTIONS} questions")
    return docs, questions


OUTSIDE_SERVICES = (
    ("api.openai.com", 443),
    ("api.anthropic.com", 443),
    ("huggingface.co", 443),
    ("1.1.1.1", 443),
)


WEB_PORTS = {"http": 80, "https": 443}
HOSTNAME = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)*[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
EVERYWHERE = "anywhere on the internet"
EGRESS_WINDOW = "egress-open-window"
OPEN_UNTIL = "antara.dev/open-until"
EGRESS_WINDOW_SECONDS = 60
CLUSTER_DNS = {"k8s-app": "kube-dns"}


class EgressTargetError(Exception):
    pass


def parse_egress_target(text: str) -> tuple[str, int]:
    value = text.strip().lower()
    port = WEB_PORTS["https"]
    if "://" in value:
        scheme, value = value.split("://", 1)
        if scheme not in WEB_PORTS:
            raise EgressTargetError("Use a web address (http or https)")
        port = WEB_PORTS[scheme]
    host = value.split("/", 1)[0]
    if host.count(":") == 1:
        host, typed_port = host.split(":")
        if typed_port not in {str(number) for number in WEB_PORTS.values()}:
            raise EgressTargetError("Only web ports 80 and 443 can be tried")
        port = int(typed_port)
    if not HOSTNAME.match(host):
        raise EgressTargetError("Type a host name such as example.com, or a public IP address")
    return host, port


TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def describe_response(raw: bytes, certificate: str | None) -> dict[str, Any]:
    head, _, body = raw.decode("latin-1").partition("\r\n\r\n")
    lines = head.split("\r\n")
    if not lines[0].startswith("HTTP/"):
        return {"status": None, "server": None, "location": None, "title": None, "certificate": certificate}
    headers = {name.strip().lower(): value.strip() for name, _, value in (line.partition(":") for line in lines[1:])}
    title = TITLE.search(body)
    return {
        "status": lines[0].strip(),
        "server": headers.get("server"),
        "location": headers.get("location"),
        "title": html.unescape(title.group(1)).strip() if title else None,
        "certificate": certificate,
    }


async def _attempt(probe: EgressProbe, host: str, port: int, address: str | None) -> dict[str, Any]:
    if address is None:
        reachable, detail, ms = False, "name did not resolve", 0.0
    else:
        reachable, detail, ms = await probe.connect(address, port)
    return {"host": host, "port": port, "address": address, "reachable": reachable, "detail": detail, "ms": ms}


async def check_egress(
    probe: EgressProbe, store: OpsStore, actor: str, origin: dict[str, str], target: str | None = None
) -> dict[str, Any]:
    targets = [parse_egress_target(target)] if target is not None else list(OUTSIDE_SERVICES)
    addresses = await asyncio.gather(*(probe.resolve(host) for host, _ in targets))
    if target is not None and addresses[0] is not None and not ipaddress.ip_address(addresses[0]).is_global:
        raise EgressTargetError(f"{addresses[0]} is an address inside the network; try a public one")
    results = await asyncio.gather(
        *(_attempt(probe, host, port, address) for (host, port), address in zip(targets, addresses, strict=True))
    )
    if target is not None:
        result = results[0]
        result["proof"] = (
            describe_response(*await probe.fetch(result["host"], result["address"], result["port"]))
            if result["reachable"]
            else None
        )
    reachable = [result["host"] for result in results if result["reachable"]]
    detail: dict[str, Any] = {
        "blocked": len(results) - len(reachable),
        "total": len(results),
        "reachable": reachable,
        "origin": origin,
    }
    if target is not None:
        detail["target"] = targets[0][0]
    await store.record("ops.egress-check", actor, detail)
    return {"origin": origin, "results": list(results), "blocked": detail["blocked"], "total": detail["total"]}


BOUNDARY_STALE_AFTER = timedelta(minutes=15)


async def boundary_status(log: BoundaryLog, now: datetime) -> dict[str, Any]:
    check = await log.latest_boundary_check()
    if check is None:
        return {"state": "unchecked", "checked_at": None}
    if check["blocked"] < check["total"]:
        state = "open"
    elif now - check["at"] > BOUNDARY_STALE_AFTER:
        state = "stale"
    else:
        state = "sealed"
    return {"state": state, "checked_at": check["at"].isoformat(), "blocked": check["blocked"], "total": check["total"]}


def _applies_to(selector: dict[str, Any]) -> str:
    labels = selector.get("matchLabels") or {}
    expressions = selector.get("matchExpressions") or []
    if not labels and not expressions:
        return "every pod"
    if not expressions and set(labels) == {"app"}:
        return f"{labels['app']} pods"
    if (
        not labels
        and len(expressions) == 1
        and expressions[0].get("key") == "app"
        and expressions[0].get("operator") == "In"
    ):
        return f"{', '.join(expressions[0]['values'])} pods"
    return "selected pods"


def _peer(peer: dict[str, Any]) -> tuple[str, bool]:
    if "ipBlock" in peer:
        cidr = peer["ipBlock"]["cidr"]
        network = ipaddress.ip_network(cidr, strict=False)
        if network.prefixlen == 0:
            return EVERYWHERE, True
        if network.is_private:
            return f"private network {cidr}", False
        return f"internet addresses {cidr}", True
    if "namespaceSelector" in peer:
        if (peer.get("podSelector") or {}).get("matchLabels") == CLUSTER_DNS:
            return "the cluster DNS server", False
        return "pods in other namespaces", False
    return ("some Antara pods" if peer["podSelector"] else "other Antara pods"), False


def explain_egress_policies(items: list[dict[str, Any]]) -> dict[str, Any]:
    policies = []
    window_until = None
    for item in items:
        spec = item["spec"]
        if "Egress" not in spec.get("policyTypes", ["Egress"] if "egress" in spec else []):
            continue
        if item["name"] == EGRESS_WINDOW:
            if not spec.get("egress"):
                continue
            window_until = (item.get("annotations") or {}).get(OPEN_UNTIL)
        allows, opens = [], False
        for rule in spec.get("egress", []):
            peers = [_peer(peer) for peer in rule.get("to", [])] or [(EVERYWHERE, True)]
            allows += [text for text, _ in peers]
            opens = opens or any(open_ for _, open_ in peers)
        policies.append(
            {
                "name": item["name"],
                "since": item["created"],
                "applies_to": _applies_to(spec.get("podSelector") or {}),
                "allows": allows,
                "opens": opens,
            }
        )
    default_deny = any(policy["applies_to"] == "every pod" and not policy["allows"] for policy in policies)
    return {
        "policies": policies,
        "default_deny": default_deny,
        "sealed": default_deny and not any(policy["opens"] for policy in policies),
        "window_until": window_until,
    }


async def open_egress_window(cluster: Cluster, store: OpsStore, actor: str, now: datetime) -> dict[str, Any]:
    until = (now + timedelta(seconds=EGRESS_WINDOW_SECONDS)).isoformat()
    await cluster.set_egress_window(True, until)
    await store.record("chaos.egress-opened", actor, {"seconds": EGRESS_WINDOW_SECONDS})
    return {"open": True, "until": until}


async def seal_egress_window(cluster: Cluster, store: OpsStore, actor: str) -> dict[str, Any]:
    await cluster.set_egress_window(False, None)
    await store.record("chaos.egress-sealed", actor, {})
    return {"open": False, "until": None}


def egress_window_expired(items: list[dict[str, Any]], now: datetime) -> bool:
    for item in items:
        until = (item.get("annotations") or {}).get(OPEN_UNTIL)
        if item["name"] == EGRESS_WINDOW and item["spec"].get("egress") and until:
            return datetime.fromisoformat(until) <= now
    return False


INCIDENT_UPDATE_LENGTH = 1000
OPEN, RESOLVED = "OPEN", "RESOLVED"


class IncidentNotFoundError(Exception):
    pass


class IncidentUpdateError(Exception):
    pass


async def incident_detail(incident_id: str, desk: IncidentDesk) -> dict[str, Any]:
    try:
        key = str(uuid.UUID(incident_id))
    except ValueError as error:
        raise IncidentNotFoundError("No such incident") from error
    incident = await desk.incident(key)
    if incident is None:
        raise IncidentNotFoundError("No such incident")
    return incident


INCIDENT_SYSTEMS = tuple(name for name, _ in SYSTEMS)
INCIDENT_TITLE_LENGTH = 200


def _incident_fields(title: str, system: str | None) -> tuple[str, str | None]:
    heading = title.strip()
    if not 5 <= len(heading) <= INCIDENT_TITLE_LENGTH:
        raise IncidentUpdateError(f"Write a title of 5-{INCIDENT_TITLE_LENGTH} characters")
    if system and system not in INCIDENT_SYSTEMS:
        raise IncidentUpdateError(f"System must be one of {', '.join(INCIDENT_SYSTEMS)}")
    return heading, system or None


async def open_incident(
    title: str, system: str | None, desk: IncidentDesk, embedder: TextEmbedder, store: OpsStore, actor: str
) -> dict[str, Any]:
    heading, name = _incident_fields(title, system)
    [embedding] = await embedder.embed([heading])
    key = await desk.open(heading, name, embedding)
    await store.record("incident.opened", actor, {"incident_id": key, "title": heading})
    return await incident_detail(key, desk)


async def edit_incident(
    incident_id: str,
    title: str,
    system: str | None,
    desk: IncidentDesk,
    embedder: TextEmbedder,
    store: OpsStore,
    actor: str,
) -> dict[str, Any]:
    heading, name = _incident_fields(title, system)
    incident = await incident_detail(incident_id, desk)
    if incident["status"] != OPEN:
        raise IncidentUpdateError("This incident is already resolved")
    embedding = (await embedder.embed([heading]))[0] if heading != incident["title"] else None
    await desk.edit(incident["incident_id"], heading, name, embedding)
    await store.record("incident.edited", actor, {"incident_id": incident["incident_id"], "title": heading})
    return await incident_detail(incident["incident_id"], desk)


async def update_incident(
    incident_id: str, text: str, resolve: bool, desk: IncidentDesk, store: OpsStore, actor: str
) -> dict[str, Any]:
    note = text.strip()
    if not 0 < len(note) <= INCIDENT_UPDATE_LENGTH:
        raise IncidentUpdateError(f"Write an update of 1-{INCIDENT_UPDATE_LENGTH} characters")
    incident = await incident_detail(incident_id, desk)
    if incident["status"] != OPEN:
        raise IncidentUpdateError("This incident is already resolved")
    key = incident["incident_id"]
    await desk.add_update(key, actor, "resolved" if resolve else "update", note, RESOLVED if resolve else OPEN)
    await store.record(
        "incident.resolved" if resolve else "incident.updated", actor, {"incident_id": key, "title": incident["title"]}
    )
    return await incident_detail(key, desk)
