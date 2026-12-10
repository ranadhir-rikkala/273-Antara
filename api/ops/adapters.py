import asyncio
import json
import logging
import socket
import ssl
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool
from temporalio.client import Client

from common.names import Synthetic, TestAccounts

EGRESS_WINDOW = "egress-open-window"
OPEN_UNTIL = "antara.dev/open-until"
SERVICE_ACCOUNT = Path("/var/run/secrets/kubernetes.io/serviceaccount")
KUBERNETES_API = "https://kubernetes.default.svc"
PAUSE_ANNOTATION = "autoscaling.keda.sh/paused-replicas"
RECONCILER_SCHEDULE = "antara-reconciler"
CONTROL_PLANE_LABEL = "node-role.kubernetes.io/control-plane"
RESTARTED_AT = "kubectl.kubernetes.io/restartedAt"
SERVICE_LABEL = "antara/service"
ROLE_LABEL = "antara/role"

ops_log = logging.getLogger("antara.ops")


class ClusterUnavailableError(Exception):
    pass


def _pod_row(item: dict[str, Any]) -> dict[str, Any]:
    metadata, status = item["metadata"], item.get("status", {})
    containers = status.get("containerStatuses", [])
    labels = metadata.get("labels", {})
    return {
        "name": metadata["name"],
        "app": labels.get(SERVICE_LABEL) or labels.get("app", "?"),
        "role": labels.get(ROLE_LABEL),
        "phase": status.get("phase", "Unknown"),
        "ready": bool(containers) and all(container.get("ready") for container in containers),
        "restarts": sum(container.get("restartCount", 0) for container in containers),
        "terminating": "deletionTimestamp" in metadata,
        "started": metadata.get("creationTimestamp"),
        "node": item.get("spec", {}).get("nodeName"),
        "owner": next((owner["kind"] for owner in metadata.get("ownerReferences", [])), None),
    }


def _node_row(item: dict[str, Any]) -> dict[str, Any]:
    conditions = item.get("status", {}).get("conditions", [])
    return {
        "name": item["metadata"]["name"],
        "ready": any(c["type"] == "Ready" and c["status"] == "True" for c in conditions),
        "schedulable": not item.get("spec", {}).get("unschedulable", False),
        "control_plane": CONTROL_PLANE_LABEL in item["metadata"].get("labels", {}),
    }


class KubernetesCluster:
    def __init__(self, namespace: str) -> None:
        self._namespace = namespace

    def _client(self) -> httpx.AsyncClient:
        token_file = SERVICE_ACCOUNT / "token"
        if not token_file.exists():
            raise ClusterUnavailableError("Not running inside Kubernetes")
        return httpx.AsyncClient(
            base_url=KUBERNETES_API,
            verify=str(SERVICE_ACCOUNT / "ca.crt"),
            headers={"Authorization": f"Bearer {token_file.read_text().strip()}"},
            timeout=10,
        )

    async def pods(self) -> list[dict[str, Any]]:
        async with self._client() as client:
            response = await client.get(f"/api/v1/namespaces/{self._namespace}/pods")
        items = response.raise_for_status().json()["items"]
        return sorted((_pod_row(item) for item in items), key=lambda pod: (pod["app"], pod["name"]))

    async def network_policies(self) -> list[dict[str, Any]]:
        async with self._client() as client:
            response = await client.get(f"/apis/networking.k8s.io/v1/namespaces/{self._namespace}/networkpolicies")
        items = response.raise_for_status().json()["items"]
        return [
            {
                "name": item["metadata"]["name"],
                "created": item["metadata"].get("creationTimestamp", ""),
                "annotations": item["metadata"].get("annotations") or {},
                "spec": item["spec"],
            }
            for item in items
        ]

    async def set_egress_window(self, open_: bool, until: str | None) -> None:
        rules = [{"to": [{"ipBlock": {"cidr": "0.0.0.0/0"}}]}] if open_ else None
        async with self._client() as client:
            response = await client.patch(
                f"/apis/networking.k8s.io/v1/namespaces/{self._namespace}/networkpolicies/{EGRESS_WINDOW}",
                json={"metadata": {"annotations": {OPEN_UNTIL: until}}, "spec": {"egress": rules}},
                headers={"Content-Type": "application/merge-patch+json"},
            )
        response.raise_for_status()

    async def delete_pod(self, name: str) -> None:
        async with self._client() as client:
            response = await client.delete(f"/api/v1/namespaces/{self._namespace}/pods/{name}")
        response.raise_for_status()

    async def pause_scaling(self, scaled_object: str, replicas: int | None) -> None:
        value = None if replicas is None else str(replicas)
        async with self._client() as client:
            response = await client.patch(
                f"/apis/keda.sh/v1alpha1/namespaces/{self._namespace}/scaledobjects/{scaled_object}",
                json={"metadata": {"annotations": {PAUSE_ANNOTATION: value}}},
                headers={"Content-Type": "application/merge-patch+json"},
            )
        response.raise_for_status()

    async def nodes(self) -> list[dict[str, Any]]:
        async with self._client() as client:
            response = await client.get("/api/v1/nodes")
        items = response.raise_for_status().json()["items"]
        return sorted((_node_row(item) for item in items), key=lambda node: (not node["control_plane"], node["name"]))

    async def cordon(self, node: str, unschedulable: bool) -> None:
        async with self._client() as client:
            response = await client.patch(
                f"/api/v1/nodes/{node}",
                json={"spec": {"unschedulable": unschedulable}},
                headers={"Content-Type": "application/merge-patch+json"},
            )
        response.raise_for_status()

    async def restart(self, deployment: str) -> None:
        stamp = datetime.now(UTC).isoformat()
        async with self._client() as client:
            response = await client.patch(
                f"/apis/apps/v1/namespaces/{self._namespace}/deployments/{deployment}",
                json={"spec": {"template": {"metadata": {"annotations": {RESTARTED_AT: stamp}}}}},
                headers={"Content-Type": "application/merge-patch+json"},
            )
        response.raise_for_status()


class TemporalWorkflows:
    def __init__(self, client: Client) -> None:
        self._client = client

    async def recent(self, limit: int) -> list[dict[str, Any]]:
        rows = []
        async for execution in self._client.list_workflows(page_size=limit):
            rows.append(
                {
                    "id": execution.id,
                    "type": execution.workflow_type,
                    "status": execution.status.name if execution.status else "UNKNOWN",
                    "started": execution.start_time.isoformat() if execution.start_time else None,
                    "closed": execution.close_time.isoformat() if execution.close_time else None,
                }
            )
            if len(rows) >= limit:
                break
        return rows


class TemporalReconcilerTrigger:
    def __init__(self, client: Client) -> None:
        self._client = client

    async def run_now(self) -> None:
        await self._client.get_schedule_handle(RECONCILER_SCHEDULE).trigger()


class GatewayModelControl:
    def __init__(self, pods_url: str) -> None:
        url = httpx.URL(pods_url)
        self._host, self._port = url.host, url.port or 80

    async def _copies(self) -> list[str]:
        infos = await asyncio.get_running_loop().getaddrinfo(self._host, self._port, type=socket.SOCK_STREAM)
        addresses = sorted({info[4][0] for info in infos})
        if not addresses:
            raise ClusterUnavailableError(f"No gateway copies behind {self._host}")
        return [f"http://{address}:{self._port}" for address in addresses]

    async def health(self) -> dict[str, Any]:
        copies = await self._copies()
        async with httpx.AsyncClient(timeout=5) as client:
            replies = await asyncio.gather(*(client.get(f"{copy}/healthz") for copy in copies))
        bodies = [reply.raise_for_status().json() for reply in replies]
        return {
            **bodies[0],
            "ok": all(body.get("ok") for body in bodies),
            "chaos": any(body.get("chaos") for body in bodies),
            "copies": len(bodies),
        }

    async def fail_for(self, seconds: float) -> None:
        copies = await self._copies()
        async with httpx.AsyncClient(timeout=5) as client:
            replies = await asyncio.gather(
                *(client.post(f"{copy}/admin/chaos", json={"fail_seconds": seconds}) for copy in copies)
            )
        for reply in replies:
            reply.raise_for_status()


class PrometheusMetrics:
    def __init__(self, base_url: str) -> None:
        self._base_url = base_url

    async def _query(self, query: str) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(base_url=self._base_url, timeout=5) as client:
            response = await client.get("/api/v1/query", params={"query": query})
        return response.raise_for_status().json()["data"]["result"]

    async def scalar(self, query: str) -> float | None:
        result = await self._query(query)
        return float(result[0]["value"][1]) if result else None

    async def by_label(self, query: str, label: str) -> dict[str, float]:
        return {row["metric"].get(label, "?"): float(row["value"][1]) for row in await self._query(query)}


class PostgresOpsStore:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def counts(self) -> dict[str, Any]:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT "
                    "(SELECT count(*) FROM approvals WHERE status = 'PENDING' AND requester_id !~ %(tests)s), "
                    "(SELECT count(*) FROM approvals WHERE status = 'PENDING' AND escalated "
                    "AND requester_id !~ %(tests)s), "
                    "(SELECT count(*) FROM incidents i WHERE status = 'OPEN' AND NOT (EXISTS "
                    "(SELECT 1 FROM incident_reports r WHERE r.incident_id = i.incident_id) AND NOT EXISTS "
                    "(SELECT 1 FROM incident_reports r WHERE r.incident_id = i.incident_id "
                    "AND r.reporter_id !~ %(tests)s))), "
                    "(SELECT count(*) FROM tickets WHERE requester_id !~ %(tests)s), "
                    "(SELECT count(*) FROM access_grants WHERE revoked_at IS NULL AND requester_id !~ %(tests)s), "
                    "(SELECT count(*) FROM access_grants WHERE revoked_at IS NULL AND expires_at IS NOT NULL "
                    "AND requester_id !~ %(tests)s), "
                    "(SELECT count(*) FROM tickets WHERE status <> 'RESOLVED' AND requester_id !~ %(tests)s), "
                    "(SELECT count(*) FROM tickets WHERE status = 'OPEN' AND assignee_id IS NULL "
                    "AND requester_id !~ %(tests)s)",
                    {"tests": TestAccounts.PATTERN},
                )
            ).fetchone()
            documents = await (
                await conn.execute(
                    "SELECT v.status, count(*) FROM documents d JOIN document_versions v "
                    "ON v.document_id = d.document_id WHERE d.deleted_at IS NULL GROUP BY v.status"
                )
            ).fetchall()
            harness = await (
                await conn.execute(
                    "SELECT CASE WHEN action LIKE 'harness.%%' THEN substr(action, 9) "
                    "WHEN action = 'agent.retrieve' THEN 'searches' "
                    "WHEN action LIKE 'tool.%%' THEN 'tool-actions' "
                    "ELSE 'approvals' END, count(*) FROM audit_log "
                    "WHERE (action LIKE 'tool.%%' OR action IN ('agent.retrieve', 'approval.opened') "
                    "OR (action LIKE 'harness.%%' AND coalesce(detail->>'user' !~ %(tests)s, "
                    f"detail->>'{Synthetic.FLAG}' = 'true'))) "
                    "AND actor_id !~ %(tests)s GROUP BY 1",
                    {"tests": TestAccounts.PATTERN},
                )
            ).fetchall()
        keys = (
            "approvals_pending",
            "approvals_escalated",
            "incidents_open",
            "tickets",
            "access_grants",
            "leases_active",
            "tickets_open",
            "tickets_unassigned",
        )
        return {**dict(zip(keys, row, strict=True)), "documents": dict(documents), "harness": dict(harness)}

    async def open_incidents(self, limit: int) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT incident_id::text, title, system, reporter_count, updated_at FROM incidents "
                    "WHERE status = 'OPEN' ORDER BY updated_at DESC LIMIT %s",
                    (limit,),
                )
            ).fetchall()
        return [
            {"incident_id": r[0], "title": r[1], "system": r[2], "reporters": r[3], "updated": r[4].isoformat()}
            for r in rows
        ]

    async def events(self, limit: int) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT kind, actor_id, detail, created_at FROM ops_events WHERE actor_id !~ %s "
                    "ORDER BY created_at DESC LIMIT %s",
                    (TestAccounts.PATTERN, limit),
                )
            ).fetchall()
        return [{"kind": r[0], "actor": r[1], "detail": r[2], "at": r[3].isoformat()} for r in rows]

    async def documents_processing(self) -> int:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT count(*) FROM documents d JOIN document_versions v ON v.document_id = d.document_id "
                    "WHERE d.deleted_at IS NULL AND v.status = 'PROCESSING'"
                )
            ).fetchone()
        return row[0]

    async def last_event_at(self, kind: str) -> datetime | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute("SELECT max(created_at) FROM ops_events WHERE kind = %s", (kind,))
            ).fetchone()
        return row[0]

    async def latest_boundary_check(self) -> dict[str, Any] | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT detail, created_at FROM ops_events "
                    "WHERE kind = 'ops.egress-check' AND NOT detail ? 'target' "
                    "ORDER BY created_at DESC LIMIT 1"
                )
            ).fetchone()
        if row is None:
            return None
        return {"blocked": row[0]["blocked"], "total": row[0]["total"], "at": row[1]}

    async def record(self, kind: str, actor_id: str, detail: dict[str, Any]) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "INSERT INTO ops_events (kind, actor_id, detail) VALUES (%s, %s, %s)", (kind, actor_id, Jsonb(detail))
            )
        # The same event as a log line, so the SigNoz operations dashboard can show the event log.
        ops_log.info(
            "%s by %s",
            kind,
            actor_id,
            extra={"ops.kind": kind, "ops.actor": actor_id, "ops.detail": json.dumps(detail, default=str)},
        )

    async def corrupt_latest_document(self) -> dict[str, Any] | None:
        async with self._pool.connection() as conn, conn.transaction():
            row = await (
                await conn.execute(
                    "SELECT d.document_id::text, v.version_id::text, d.title FROM documents d "
                    "JOIN document_versions v ON v.version_id = d.active_version_id "
                    "WHERE d.deleted_at IS NULL AND v.status = 'READY' ORDER BY v.updated_at DESC LIMIT 1 FOR UPDATE"
                )
            ).fetchone()
            if row is None:
                return None
            document_id, version_id, title = row
            broken = (
                await conn.execute(
                    "DELETE FROM document_embeddings WHERE chunk_id IN "
                    "(SELECT chunk_id FROM document_chunks WHERE version_id = %s)",
                    (version_id,),
                )
            ).rowcount
            await conn.execute("UPDATE documents SET active_version_id = NULL WHERE document_id = %s", (document_id,))
            await conn.execute(
                "UPDATE document_versions SET status = 'PROCESSING', updated_at = now() - interval '1 hour' "
                "WHERE version_id = %s",
                (version_id,),
            )
        return {"document_id": document_id, "version_id": version_id, "title": title, "embeddings_deleted": broken}


HTTPS_PORT = 443
PROOF_BYTES = 64 * 1024


def _common_name(certificate: dict[str, Any] | None) -> str | None:
    for entry in (certificate or {}).get("subject", ()):
        for key, value in entry:
            if key == "commonName":
                return value
    return None


class SocketEgressProbe:
    def __init__(self, timeout: float = 3.0) -> None:
        self._timeout = timeout

    async def resolve(self, host: str) -> str | None:
        loop = asyncio.get_running_loop()
        try:
            found = await asyncio.wait_for(loop.getaddrinfo(host, None, type=socket.SOCK_STREAM), self._timeout)
        except (OSError, TimeoutError):
            return None
        return found[0][4][0]

    async def connect(self, address: str, port: int) -> tuple[bool, str, float]:
        started = time.perf_counter()
        try:
            _, writer = await asyncio.wait_for(asyncio.open_connection(address, port), self._timeout)
        except TimeoutError:
            return False, f"no answer within {self._timeout:g} s", self._elapsed(started)
        except OSError as error:
            return False, self.explain(error), self._elapsed(started)
        writer.close()
        return True, "connected", self._elapsed(started)

    async def fetch(self, host: str, address: str, port: int) -> tuple[bytes, str | None]:
        context = ssl.create_default_context() if port == HTTPS_PORT else None
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(address, port, ssl=context, server_hostname=host if context else None),
                self._timeout,
            )
            request = f"GET / HTTP/1.1\r\nHost: {host}\r\nUser-Agent: antara-egress-check\r\nConnection: close\r\n\r\n"
            writer.write(request.encode())
            raw = await asyncio.wait_for(reader.read(PROOF_BYTES), self._timeout)
        except (OSError, TimeoutError):
            return b"", None
        certificate = writer.get_extra_info("peercert") if context else None
        writer.close()
        return raw, _common_name(certificate)

    @staticmethod
    def _elapsed(started: float) -> float:
        return round((time.perf_counter() - started) * 1000, 1)

    @staticmethod
    def explain(error: OSError) -> str:
        text = str(error)
        if isinstance(error, ConnectionRefusedError) or "Errno 111" in text:
            return "connection refused"
        if error.errno == 101 or "Errno 101" in text:
            return "network unreachable"
        return error.strerror or type(error).__name__
