from datetime import UTC, datetime
from typing import Any

import pytest

from api.ops import services
from common.models import QueueStats, UserContext


class Queues:
    async def stats(self, queue: str) -> QueueStats:
        if queue == "reconciler":
            raise ConnectionError("temporal busy")
        return QueueStats(backlog=4 if queue == "agent" else 0, pollers=1)


class Workflows:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    async def recent(self, limit: int) -> list[dict[str, Any]]:
        if self.fail:
            raise RuntimeError("visibility down")
        return [{"id": "agent-1", "status": "RUNNING"}, {"id": "ingest-1", "status": "COMPLETED"}]


class Cluster:
    def __init__(self, pods: list[dict[str, Any]] | None = None) -> None:
        self._pods = (
            pods
            if pods is not None
            else [
                {"name": "agent-a", "app": "agent", "ready": True, "terminating": False},
                {"name": "agent-b", "app": "agent", "ready": False, "terminating": False},
                {"name": "tools-a", "app": "tools", "ready": True, "terminating": True},
            ]
        )
        self.deleted: list[str] = []
        self.windows: list[tuple[bool, str | None]] = []
        self.paused: list[tuple[str, int | None]] = []
        self.nodes_list: list[dict[str, Any]] = [
            {"name": "server", "ready": True, "schedulable": True, "control_plane": True},
            {"name": "worker", "ready": True, "schedulable": True, "control_plane": False},
        ]
        self.cordoned: list[tuple[str, bool]] = []
        self.restarted: list[str] = []

    async def pods(self) -> list[dict[str, Any]]:
        return self._pods

    async def nodes(self) -> list[dict[str, Any]]:
        return self.nodes_list

    async def cordon(self, node: str, unschedulable: bool) -> None:
        self.cordoned.append((node, unschedulable))

    async def restart(self, deployment: str) -> None:
        self.restarted.append(deployment)

    async def delete_pod(self, name: str) -> None:
        self.deleted.append(name)

    async def set_egress_window(self, open_: bool, until: str | None) -> None:
        self.windows.append((open_, until))

    async def pause_scaling(self, scaled_object: str, replicas: int | None) -> None:
        self.paused.append((scaled_object, replicas))


class Model:
    def __init__(self) -> None:
        self.failures: list[float] = []

    async def health(self) -> dict[str, Any]:
        return {"ok": True, "chaos": False}

    async def fail_for(self, seconds: float) -> None:
        self.failures.append(seconds)


class Metrics:
    def __init__(self) -> None:
        self.grouped: list[tuple[str, str]] = []

    async def scalar(self, query: str) -> float | None:
        return 12.0

    async def by_label(self, query: str, label: str) -> dict[str, float]:
        self.grouped.append((query, label))
        return {"agent-a": 0.5}


class Store:
    def __init__(self, corruptible: dict[str, Any] | None = None) -> None:
        self.recorded: list[tuple[str, str, dict[str, Any]]] = []
        self.corruptible = corruptible

    async def counts(self) -> dict[str, Any]:
        return {"approvals_pending": 2, "incidents_open": 1}

    async def open_incidents(self, limit: int) -> list[dict[str, Any]]:
        return [{"system": "vpn", "reporters": 6}]

    async def events(self, limit: int) -> list[dict[str, Any]]:
        return [{"kind": kind} for kind, _, _ in self.recorded]

    async def record(self, kind: str, actor_id: str, detail: dict[str, Any]) -> None:
        self.recorded.append((kind, actor_id, detail))

    async def corrupt_latest_document(self) -> dict[str, Any] | None:
        return self.corruptible


class Trigger:
    def __init__(self) -> None:
        self.runs = 0

    async def run_now(self) -> None:
        self.runs += 1


def test_only_operators_may_operate() -> None:
    assert services.can_operate(UserContext("erin", ["operators"]))
    assert not services.can_operate(UserContext("carol", ["managers"]))


async def test_snapshot_reports_each_section_and_survives_partial_failures() -> None:
    state = await services.snapshot(Queues(), Workflows(fail=True), Cluster(), Model(), Metrics(), Store())
    assert state["summary"] == {
        "pods_ready": 1,
        "pods_total": 3,
        "backlog": 4,
        "workflows_running": 0,
        "approvals_pending": 2,
        "incidents_open": 1,
    }
    assert state["queues"][-1]["name"] == "reconciler" and "temporal busy" in state["queues"][-1]["error"]
    assert "visibility down" in state["errors"]["workflows"]
    assert state["metrics"] == {"rejected_429": 12.0, "model_busy_429": 12.0, "activities_per_second": {"agent-a": 0.5}}

    healthy = await services.snapshot(Queues(), Workflows(), Cluster(), Model(), Metrics(), Store())
    assert healthy["summary"]["workflows_running"] == 1 and healthy["errors"] == {}
    assert [node["name"] for node in healthy["nodes"]] == ["server", "worker"]


async def test_worker_throughput_is_split_per_pod_using_signoz_metric_names() -> None:
    metrics = Metrics()
    await services.snapshot(Queues(), Workflows(), Cluster(), Model(), metrics, Store())
    assert metrics.grouped == [
        (
            'sum by ("k8s.pod.name") (rate({"temporal_activity_execution_latency.count"}[1m]))',
            "k8s.pod.name",
        )
    ]


async def test_killing_a_worker_picks_a_ready_pod_and_records_it() -> None:
    cluster, store = Cluster(), Store()
    assert await services.kill_worker("agent", cluster, store, "erin") == "agent-a"
    assert cluster.deleted == ["agent-a"]
    assert store.recorded == [("chaos.kill-worker", "erin", {"target": "agent", "pod": "agent-a"})]


async def test_killing_needs_a_known_target_with_a_live_pod() -> None:
    with pytest.raises(services.ChaosError):
        await services.kill_worker("app-db", Cluster(), Store(), "erin")
    with pytest.raises(services.NothingToBreakError):
        await services.kill_worker("tools", Cluster(), Store(), "erin")


async def test_model_outages_are_bounded_and_recorded() -> None:
    model, store = Model(), Store()
    await services.model_outage(30, model, store, "erin")
    assert model.failures == [30] and store.recorded[0][0] == "chaos.model-outage"
    for bad in (1, 1000):
        with pytest.raises(services.ChaosError):
            await services.model_outage(bad, model, store, "erin")


async def test_gpu_lane_is_paused_and_restored_through_keda() -> None:
    cluster, store = Cluster(), Store()
    await services.gpu_lane(True, cluster, store, "erin")
    await services.gpu_lane(False, cluster, store, "erin")
    assert cluster.paused == [("ingest-gpu", 0), ("ingest-gpu", None)]
    assert [kind for kind, _, _ in store.recorded] == ["chaos.gpu-lane-down", "chaos.gpu-lane-restored"]


async def test_corrupting_the_index_needs_a_ready_document() -> None:
    store = Store(corruptible={"title": "vpn-access.md", "version_id": "v1"})
    assert (await services.corrupt_index(store, "erin"))["title"] == "vpn-access.md"
    assert store.recorded[0] == ("chaos.corrupt-index", "erin", {"title": "vpn-access.md", "version_id": "v1"})
    with pytest.raises(services.NothingToBreakError):
        await services.corrupt_index(Store(), "erin")


async def test_reconciler_can_be_run_on_demand() -> None:
    trigger, store = Trigger(), Store()
    await services.run_reconciler(trigger, store, "erin")
    assert trigger.runs == 1 and store.recorded[0][0] == "ops.reconciler-triggered"


def test_floods_are_bounded() -> None:
    assert services.validate_flood(200, 50) == (200, 50)
    for docs, questions in ((0, 0), (1000, 0), (10, 500), (-1, 5)):
        with pytest.raises(services.ChaosError):
            services.validate_flood(docs, questions)


class Probe:
    def __init__(self, open_hosts: set[str], addresses: dict[str, str | None] | None = None) -> None:
        self.open_hosts = open_hosts
        self.addresses = addresses or {}
        self.connected: list[tuple[str, int]] = []
        self.fetched: list[tuple[str, str, int]] = []

    async def resolve(self, host: str) -> str | None:
        return self.addresses.get(host, "203.0.113.7")

    async def connect(self, address: str, port: int) -> tuple[bool, str, float]:
        self.connected.append((address, port))
        host = next((name for name, value in self.addresses.items() if value == address), address)
        return (
            (True, "connected", 41.0)
            if host in self.open_hosts or address in self.open_hosts
            else (
                False,
                "connection refused",
                2.0,
            )
        )

    async def fetch(self, host: str, address: str, port: int) -> tuple[bytes, str | None]:
        self.fetched.append((host, address, port))
        return PAGE, "*.example.com"


ORIGIN = {"pod": "api-7d9-x2", "node": "antara-server"}


async def test_egress_check_tries_every_outside_ai_service_from_a_named_pod_and_records_the_result() -> None:
    store, probe = Store(), Probe(set())
    check = await services.check_egress(probe, store, "erin", ORIGIN)
    assert [result["host"] for result in check["results"]] == [host for host, _ in services.OUTSIDE_SERVICES]
    assert all(result["reachable"] is False for result in check["results"])
    assert check["results"][0] == {
        "host": "api.openai.com",
        "port": 443,
        "address": "203.0.113.7",
        "reachable": False,
        "detail": "connection refused",
        "ms": 2.0,
    }
    total = len(services.OUTSIDE_SERVICES)
    assert check["origin"] == ORIGIN and check["blocked"] == total and check["total"] == total
    assert store.recorded == [
        ("ops.egress-check", "erin", {"blocked": total, "total": total, "reachable": [], "origin": ORIGIN})
    ]


async def test_egress_check_names_any_outside_service_that_was_reachable() -> None:
    store = Store()
    await services.check_egress(Probe({"huggingface.co"}, {"huggingface.co": "198.51.100.9"}), store, "erin", ORIGIN)
    detail = store.recorded[0][2]
    assert detail["reachable"] == ["huggingface.co"] and detail["blocked"] == detail["total"] - 1


async def test_a_name_that_does_not_resolve_counts_as_blocked_without_a_connection() -> None:
    probe = Probe(set(), {"api.openai.com": None})
    check = await services.check_egress(probe, Store(), "erin", ORIGIN)
    first = check["results"][0]
    assert first["address"] is None and first["reachable"] is False and first["detail"] == "name did not resolve"
    assert ("api.openai.com", 443) not in probe.connected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("example.com", ("example.com", 443)),
        ("  Example.COM  ", ("example.com", 443)),
        ("example.com:80", ("example.com", 80)),
        ("https://www.wikipedia.org/wiki/Kubernetes", ("www.wikipedia.org", 443)),
        ("http://example.com", ("example.com", 80)),
        ("8.8.8.8", ("8.8.8.8", 443)),
    ],
)
def test_a_typed_address_becomes_a_host_and_web_port(text: str, expected: tuple[str, int]) -> None:
    assert services.parse_egress_target(text) == expected


@pytest.mark.parametrize("text", ["", "not a host!", "example.com:22", "example.com:99999", "a" * 254, "ftp://x.com"])
def test_a_typed_address_that_is_not_a_public_web_address_is_refused(text: str) -> None:
    with pytest.raises(services.EgressTargetError):
        services.parse_egress_target(text)


async def test_a_typed_address_is_tried_once_from_inside_the_cluster_and_recorded() -> None:
    store, probe = Store(), Probe(set(), {"example.com": "93.184.215.14"})
    check = await services.check_egress(probe, store, "erin", ORIGIN, "https://example.com/")
    assert [result["host"] for result in check["results"]] == ["example.com"]
    assert probe.connected == [("93.184.215.14", 443)]
    assert store.recorded[0][2] == {
        "blocked": 1,
        "total": 1,
        "reachable": [],
        "origin": ORIGIN,
        "target": "example.com",
    }


@pytest.mark.parametrize("address", ["10.43.0.10", "127.0.0.1", "192.168.5.1", "169.254.169.254", "fd00::1"])
async def test_a_typed_address_inside_the_network_is_refused_before_any_connection(address: str) -> None:
    probe = Probe(set(), {"sneaky.example": address})
    with pytest.raises(services.EgressTargetError):
        await services.check_egress(probe, Store(), "erin", ORIGIN, "sneaky.example")
    assert probe.connected == []


DEFAULT_DENY = {
    "name": "default-deny",
    "created": "2026-11-18T10:00:00Z",
    "spec": {"podSelector": {}, "policyTypes": ["Ingress", "Egress"]},
}
INSIDE = {
    "name": "allow-egress-inside-cluster",
    "created": "2026-11-18T10:00:00Z",
    "spec": {
        "podSelector": {},
        "policyTypes": ["Egress"],
        "egress": [
            {"to": [{"podSelector": {}}]},
            {
                "to": [
                    {
                        "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "kube-system"}},
                        "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}},
                    }
                ],
                "ports": [{"protocol": "UDP", "port": 53}],
            },
        ],
    },
}
API_PRIVATE = {
    "name": "allow-egress-to-kubernetes-api",
    "created": "2026-11-18T10:00:00Z",
    "spec": {
        "podSelector": {"matchExpressions": [{"key": "app", "operator": "In", "values": ["api"]}]},
        "policyTypes": ["Egress"],
        "egress": [{"to": [{"ipBlock": {"cidr": "10.0.0.0/8"}}, {"ipBlock": {"cidr": "192.168.0.0/16"}}]}],
    },
}
INGRESS_ONLY = {
    "name": "allow-ingress",
    "created": "2026-11-18T10:00:00Z",
    "spec": {"podSelector": {}, "policyTypes": ["Ingress"], "ingress": [{"from": [{"podSelector": {}}]}]},
}


def test_the_live_policies_are_explained_in_plain_words_and_the_boundary_is_sealed() -> None:
    view = services.explain_egress_policies([INGRESS_ONLY, DEFAULT_DENY, INSIDE, API_PRIVATE])
    assert view["sealed"] is True and view["default_deny"] is True
    assert view["policies"] == [
        {
            "name": "default-deny",
            "since": "2026-11-18T10:00:00Z",
            "applies_to": "every pod",
            "allows": [],
            "opens": False,
        },
        {
            "name": "allow-egress-inside-cluster",
            "since": "2026-11-18T10:00:00Z",
            "applies_to": "every pod",
            "allows": ["other Antara pods", "the cluster DNS server"],
            "opens": False,
        },
        {
            "name": "allow-egress-to-kubernetes-api",
            "since": "2026-11-18T10:00:00Z",
            "applies_to": "api pods",
            "allows": ["private network 10.0.0.0/8", "private network 192.168.0.0/16"],
            "opens": False,
        },
    ]


@pytest.mark.parametrize(
    "rule",
    [
        {"to": [{"ipBlock": {"cidr": "0.0.0.0/0"}}]},
        {"to": [{"ipBlock": {"cidr": "8.8.8.0/24"}}]},
        {"ports": [{"port": 443}]},
        {},
    ],
)
def test_a_policy_that_lets_traffic_reach_the_internet_breaks_the_seal(rule: dict[str, Any]) -> None:
    window = {
        "name": "egress-open-window",
        "created": "2026-11-26T12:00:00Z",
        "spec": {"podSelector": {"matchLabels": {"app": "agent"}}, "policyTypes": ["Egress"], "egress": [rule]},
    }
    view = services.explain_egress_policies([DEFAULT_DENY, window])
    opened = view["policies"][1]
    assert view["sealed"] is False and opened["opens"] is True and opened["applies_to"] == "agent pods"
    assert any("internet" in allowed for allowed in opened["allows"])


def test_without_a_default_deny_policy_the_boundary_is_not_sealed() -> None:
    view = services.explain_egress_policies([INSIDE])
    assert view["sealed"] is False and view["default_deny"] is False


def test_unusual_selectors_and_peers_are_still_described() -> None:
    odd = {
        "name": "odd",
        "created": "",
        "spec": {
            "podSelector": {"matchLabels": {"tier": "web"}},
            "policyTypes": ["Egress"],
            "egress": [
                {
                    "to": [
                        {"namespaceSelector": {"matchLabels": {"team": "x"}}},
                        {"podSelector": {"matchLabels": {"a": "b"}}},
                    ]
                }
            ],
        },
    }
    policy = services.explain_egress_policies([DEFAULT_DENY, odd])["policies"][1]
    assert policy["applies_to"] == "selected pods"
    assert policy["allows"] == ["pods in other namespaces", "some Antara pods"]


async def test_all_agent_workers_are_stopped_and_restored_through_keda() -> None:
    cluster, store = Cluster(), Store()
    await services.agent_workers(True, cluster, store, "erin")
    await services.agent_workers(False, cluster, store, "erin")
    assert cluster.paused == [("agent", 0), ("agent", None)]
    assert [kind for kind, _, _ in store.recorded] == ["chaos.agent-workers-stopped", "chaos.agent-workers-restored"]


async def test_draining_the_worker_node_cordons_it_and_moves_only_stateless_pods() -> None:
    pods = [
        {"name": "agent-a", "app": "agent", "node": "worker", "owner": "ReplicaSet"},
        {"name": "agent-b", "app": "agent", "node": "server", "owner": "ReplicaSet"},
        {"name": "app-db-0", "app": "app-db", "node": "worker", "owner": "StatefulSet"},
        {"name": "api-a", "app": "api", "node": "worker", "owner": "ReplicaSet"},
    ]
    cluster, store = Cluster(pods), Store()
    assert await services.worker_node(True, cluster, store, "erin") == {"node": "worker", "moved": ["agent-a", "api-a"]}
    assert cluster.cordoned == [("worker", True)]
    assert cluster.deleted == ["agent-a", "api-a"]
    assert store.recorded == [("chaos.node-drained", "erin", {"node": "worker", "moved": 2})]


async def test_restoring_the_worker_node_uncordons_it_and_rebalances_the_request_path() -> None:
    cluster, store = Cluster(), Store()
    assert await services.worker_node(False, cluster, store, "erin") == {"node": "worker", "moved": []}
    assert cluster.cordoned == [("worker", False)]
    assert cluster.restarted == [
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
    ]
    assert store.recorded == [("chaos.node-restored", "erin", {"node": "worker"})]


async def test_a_single_node_cluster_has_no_worker_node_to_drain() -> None:
    cluster = Cluster()
    cluster.nodes_list = [{"name": "server", "ready": True, "schedulable": True, "control_plane": True}]
    with pytest.raises(services.NothingToBreakError):
        await services.worker_node(True, cluster, Store(), "erin")


async def test_finished_job_pods_are_left_out_of_the_pod_count_and_map() -> None:
    pods = [
        {"name": "api-a", "app": "api", "ready": True, "terminating": False, "phase": "Running"},
        {"name": "migrator", "app": "signoz", "ready": False, "terminating": False, "phase": "Succeeded"},
    ]
    state = await services.snapshot(Queues(), Workflows(), Cluster(pods), Model(), Metrics(), Store())
    assert (state["summary"]["pods_ready"], state["summary"]["pods_total"]) == (1, 1)
    assert [pod["name"] for pod in state["pods"]] == ["api-a"]


async def test_a_running_maintenance_job_pod_is_left_out_of_the_pod_count_and_map() -> None:
    pods = [
        {"name": "api-a", "app": "api", "ready": True, "terminating": False, "phase": "Running", "owner": "ReplicaSet"},
        {"name": "keeper", "app": "keeper", "ready": True, "terminating": False, "phase": "Running", "owner": "Job"},
    ]
    state = await services.snapshot(Queues(), Workflows(), Cluster(pods), Model(), Metrics(), Store())
    assert (state["summary"]["pods_ready"], state["summary"]["pods_total"]) == (1, 1)
    assert [pod["name"] for pod in state["pods"]] == ["api-a"]


INCIDENT_ID = "6f1c2c1e-0a4b-4c55-9a43-6f3f1d0f8e21"


class Desk:
    def __init__(self, status: str = "OPEN") -> None:
        self.incidents = {
            INCIDENT_ID: {
                "incident_id": INCIDENT_ID,
                "title": "VPN is down",
                "system": "vpn",
                "status": status,
                "reporters": 2,
                "reports": [{"reporter_id": "alice", "text": "VPN is down", "at": "2026-11-26T10:00:00+00:00"}],
                "updates": [],
            }
        }
        self.added: list[tuple[str, str, str, str, str]] = []

    async def incident(self, incident_id: str) -> dict[str, Any] | None:
        return self.incidents.get(incident_id)

    async def add_update(self, incident_id: str, author_id: str, kind: str, text: str, status: str) -> None:
        self.added.append((incident_id, author_id, kind, text, status))
        incident = self.incidents[incident_id]
        incident["status"] = status
        incident["updates"].append({"author_id": author_id, "kind": kind, "text": text, "at": "now"})


async def test_an_incident_opens_with_its_reports_and_updates() -> None:
    detail = await services.incident_detail(INCIDENT_ID.upper(), Desk())
    assert detail["title"] == "VPN is down" and detail["reports"][0]["reporter_id"] == "alice"


@pytest.mark.parametrize("incident_id", ["not-a-uuid", "00000000-0000-0000-0000-000000000000"])
async def test_an_unknown_incident_is_not_found(incident_id: str) -> None:
    with pytest.raises(services.IncidentNotFoundError):
        await services.incident_detail(incident_id, Desk())


async def test_an_operator_posts_a_status_update_that_keeps_the_incident_open() -> None:
    desk, store = Desk(), Store()
    detail = await services.update_incident(
        INCIDENT_ID, "  Engineers are restarting the VPN gateway.  ", False, desk, store, "erin"
    )
    assert desk.added == [(INCIDENT_ID, "erin", "update", "Engineers are restarting the VPN gateway.", "OPEN")]
    assert detail["status"] == "OPEN" and detail["updates"][-1]["kind"] == "update"
    assert store.recorded == [("incident.updated", "erin", {"incident_id": INCIDENT_ID, "title": "VPN is down"})]


async def test_resolving_an_incident_closes_it_with_a_note_for_the_reporters() -> None:
    desk, store = Desk(), Store()
    detail = await services.update_incident(INCIDENT_ID, "Gateway replaced; VPN is back.", True, desk, store, "erin")
    assert detail["status"] == "RESOLVED" and desk.added[0][2:] == (
        "resolved",
        "Gateway replaced; VPN is back.",
        "RESOLVED",
    )
    assert store.recorded[0][0] == "incident.resolved"


@pytest.mark.parametrize("text", ["", "   ", "x" * (services.INCIDENT_UPDATE_LENGTH + 1)])
async def test_an_update_must_say_something_short_enough(text: str) -> None:
    desk = Desk()
    with pytest.raises(services.IncidentUpdateError):
        await services.update_incident(INCIDENT_ID, text, False, desk, Store(), "erin")
    assert desk.added == []


async def test_a_resolved_incident_takes_no_more_updates() -> None:
    desk = Desk(status="RESOLVED")
    with pytest.raises(services.IncidentUpdateError):
        await services.update_incident(INCIDENT_ID, "One more thing", False, desk, Store(), "erin")
    assert desk.added == []


async def test_updating_an_unknown_incident_is_not_found() -> None:
    with pytest.raises(services.IncidentNotFoundError):
        await services.update_incident("00000000-0000-0000-0000-000000000000", "Hi", False, Desk(), Store(), "erin")


NOW = datetime(2026, 11, 26, 12, 0, 0, tzinfo=UTC)


def window(rules: list[dict[str, Any]] | None, until: str | None = None) -> dict[str, Any]:
    spec: dict[str, Any] = {"podSelector": {}, "policyTypes": ["Egress"]}
    if rules is not None:
        spec["egress"] = rules
    return {
        "name": services.EGRESS_WINDOW,
        "created": "2026-11-18T10:00:00Z",
        "annotations": {services.OPEN_UNTIL: until} if until else {},
        "spec": spec,
    }


OPEN_RULES = [{"to": [{"ipBlock": {"cidr": "0.0.0.0/0"}}]}]


async def test_opening_the_boundary_adds_internet_egress_for_a_minute_and_records_it() -> None:
    cluster, store = Cluster(), Store()
    result = await services.open_egress_window(cluster, store, "erin", NOW)
    assert result == {"open": True, "until": "2026-11-26T12:01:00+00:00"}
    assert cluster.windows == [(True, "2026-11-26T12:01:00+00:00")]
    assert store.recorded == [("chaos.egress-opened", "erin", {"seconds": services.EGRESS_WINDOW_SECONDS})]


async def test_sealing_the_boundary_removes_the_internet_rule_and_records_it() -> None:
    cluster, store = Cluster(), Store()
    assert await services.seal_egress_window(cluster, store, "erin") == {"open": False, "until": None}
    assert cluster.windows == [(False, None)]
    assert store.recorded[0][:2] == ("chaos.egress-sealed", "erin")


@pytest.mark.parametrize(
    ("items", "expired"),
    [
        ([window(OPEN_RULES, "2026-11-26T11:59:59+00:00")], True),
        ([window(OPEN_RULES, "2026-11-26T12:00:30+00:00")], False),
        ([window(OPEN_RULES)], False),
        ([window(None, "2026-11-26T11:00:00+00:00")], False),
        ([DEFAULT_DENY], False),
    ],
)
def test_an_open_window_past_its_deadline_is_due_to_be_sealed(items: list[dict[str, Any]], expired: bool) -> None:
    assert services.egress_window_expired(items, NOW) is expired


def test_a_closed_window_is_not_listed_and_an_open_one_breaks_the_seal_with_its_deadline() -> None:
    closed = services.explain_egress_policies([DEFAULT_DENY, window(None)])
    assert [policy["name"] for policy in closed["policies"]] == ["default-deny"] and closed["sealed"] is True
    assert closed["window_until"] is None
    opened = services.explain_egress_policies([DEFAULT_DENY, window(OPEN_RULES, "2026-11-26T12:01:00+00:00")])
    assert opened["sealed"] is False and opened["window_until"] == "2026-11-26T12:01:00+00:00"
    assert opened["policies"][1]["name"] == services.EGRESS_WINDOW and opened["policies"][1]["opens"] is True


PAGE = (
    b"HTTP/1.1 301 Moved Permanently\r\nServer: ATS/9.2\r\nLocation: https://www.example.com/\r\n"
    b"Content-Type: text/html\r\n\r\n<html><head><title> Example &amp; Co </title></head></html>"
)


def test_a_response_from_the_internet_is_summarised_for_people() -> None:
    assert services.describe_response(PAGE, "*.example.com") == {
        "status": "HTTP/1.1 301 Moved Permanently",
        "server": "ATS/9.2",
        "location": "https://www.example.com/",
        "title": "Example & Co",
        "certificate": "*.example.com",
    }


@pytest.mark.parametrize("raw", [b"", b"garbage without a status line"])
def test_an_empty_or_unreadable_response_has_no_status(raw: bytes) -> None:
    assert services.describe_response(raw, None) == {
        "status": None,
        "server": None,
        "location": None,
        "title": None,
        "certificate": None,
    }


async def test_a_typed_address_that_gets_out_shows_what_the_internet_sent_back() -> None:
    probe = Probe({"example.com"}, {"example.com": "93.184.215.14"})
    check = await services.check_egress(probe, Store(), "erin", ORIGIN, "example.com")
    assert probe.fetched == [("example.com", "93.184.215.14", 443)]
    assert check["results"][0]["proof"]["title"] == "Example & Co"


async def test_a_blocked_address_is_never_fetched_and_the_standard_check_never_fetches() -> None:
    probe = Probe(set(), {"example.com": "93.184.215.14"})
    check = await services.check_egress(probe, Store(), "erin", ORIGIN, "example.com")
    assert check["results"][0]["proof"] is None and probe.fetched == []
    opened = Probe({"203.0.113.7"})
    standard = await services.check_egress(opened, Store(), "erin", ORIGIN)
    assert standard["blocked"] == 0 and opened.fetched == [] and "proof" not in standard["results"][0]


class BoundaryLog:
    def __init__(self, check: dict[str, Any] | None) -> None:
        self.check = check

    async def latest_boundary_check(self) -> dict[str, Any] | None:
        return self.check


BOUNDARY_NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)


async def test_the_boundary_is_sealed_only_when_every_outside_service_was_refused_recently() -> None:
    checked = datetime(2026, 11, 27, 11, 58, tzinfo=UTC)
    sealed = await services.boundary_status(BoundaryLog({"blocked": 4, "total": 4, "at": checked}), BOUNDARY_NOW)
    assert sealed == {"state": "sealed", "checked_at": checked.isoformat(), "blocked": 4, "total": 4}
    leaking = await services.boundary_status(BoundaryLog({"blocked": 3, "total": 4, "at": checked}), BOUNDARY_NOW)
    assert leaking["state"] == "open"


async def test_an_old_sealed_check_is_stale_but_an_old_leak_still_shows_as_open() -> None:
    old = datetime(2026, 11, 27, 11, 0, tzinfo=UTC)
    stale = await services.boundary_status(BoundaryLog({"blocked": 4, "total": 4, "at": old}), BOUNDARY_NOW)
    assert stale["state"] == "stale"
    leak = await services.boundary_status(BoundaryLog({"blocked": 0, "total": 4, "at": old}), BOUNDARY_NOW)
    assert leak["state"] == "open"


async def test_a_boundary_that_was_never_checked_says_so() -> None:
    assert await services.boundary_status(BoundaryLog(None), BOUNDARY_NOW) == {"state": "unchecked", "checked_at": None}


class Embedder:
    def __init__(self) -> None:
        self.texts: list[str] = []

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.texts += texts
        return [[0.1, 0.2] for _ in texts]


class EditableDesk:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self.edits: list[tuple[str, str, str | None, list[float] | None]] = []

    async def incident(self, incident_id: str) -> dict[str, Any] | None:
        return self.rows.get(incident_id)

    async def add_update(self, incident_id: str, author_id: str, kind: str, text: str, status: str) -> None:
        self.rows[incident_id]["status"] = status

    async def open(self, title: str, system: str | None, embedding: list[float]) -> str:
        key = f"00000000-0000-0000-0000-00000000000{len(self.rows) + 1}"
        self.rows[key] = {"incident_id": key, "title": title, "system": system, "status": "OPEN"}
        return key

    async def edit(self, incident_id: str, title: str, system: str | None, embedding: list[float] | None) -> None:
        self.edits.append((incident_id, title, system, embedding))
        self.rows[incident_id].update(title=title, system=system)


async def test_an_operator_opens_and_edits_an_incident_and_titles_are_embedded_for_matching() -> None:
    desk, embedder, store = EditableDesk(), Embedder(), Store()
    made = await services.open_incident(" VPN gateway down in Austin ", "vpn", desk, embedder, store, "erin")
    assert (made["title"], made["system"], made["status"]) == ("VPN gateway down in Austin", "vpn", "OPEN")
    assert embedder.texts == ["VPN gateway down in Austin"] and store.recorded[-1][0] == "incident.opened"
    key = made["incident_id"]
    same = await services.edit_incident(key, "VPN gateway down in Austin", "", desk, embedder, store, "erin")
    assert same["system"] is None and desk.edits[-1][3] is None and len(embedder.texts) == 1
    renamed = await services.edit_incident(key, "VPN down in Austin and Denver", "vpn", desk, embedder, store, "erin")
    assert renamed["title"] == "VPN down in Austin and Denver" and desk.edits[-1][3] == [0.1, 0.2]


async def test_incident_titles_systems_and_resolved_incidents_are_checked() -> None:
    desk, embedder, store = EditableDesk(), Embedder(), Store()
    for title, system in (("VPN", "vpn"), ("x" * 201, "vpn"), ("Printer jam on 3", "fax")):
        with pytest.raises(services.IncidentUpdateError):
            await services.open_incident(title, system, desk, embedder, store, "erin")
    made = await services.open_incident("Printer jam on 3", "printer", desk, embedder, store, "erin")
    desk.rows[made["incident_id"]]["status"] = "RESOLVED"
    with pytest.raises(services.IncidentUpdateError):
        await services.edit_incident(made["incident_id"], "Printer jam on 4", "printer", desk, embedder, store, "erin")
    with pytest.raises(services.IncidentNotFoundError):
        await services.edit_incident("not-a-uuid", "Printer jam on 4", None, desk, embedder, store, "erin")
