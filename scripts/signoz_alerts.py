"""Create or update Antara's SigNoz alert rules and the webhook channel that sends them to the API.

Usage: ALERT_WEBHOOK_SECRET=... python3 scripts/signoz_alerts.py [--signoz http://localhost:8301/signoz]
Standard library only, like scripts/signoz_dashboards.py. Re-running updates the channel and rules in place.
"""

import argparse
import os
import sys

CHANNEL = "antara-api"
API_URL = "http://api:8000/alerts/signoz"
NS = "k8s.namespace.name = 'antara'"
LIVE_PODS = f"{NS} AND k8s.job.name NOT EXISTS"
APPROVAL_ACTIVITIES = (
    "open_approval",
    "apply_policy",
    "escalate_approval",
    "expire_approval",
    "check_eligibility",
    "revoke_access",
)


def metric(name: str, time: str, space: str, where: str = "", group_by: tuple[str, ...] = (), functions=()) -> dict:
    return {
        "name": "A",
        "signal": "metrics",
        "stepInterval": 60,
        "disabled": False,
        "aggregations": [{"metricName": name, "timeAggregation": time, "spaceAggregation": space}],
        "filter": {"expression": where},
        "groupBy": [{"name": label, "fieldContext": "attribute", "fieldDataType": "string"} for label in group_by],
        "functions": [{"name": function} for function in functions],
        "legend": "".join("{{" + label + "}}" for label in group_by),
    }


def traces(expression: str, where: str) -> dict:
    return {
        "name": "A",
        "signal": "traces",
        "stepInterval": 60,
        "disabled": False,
        "aggregations": [{"expression": expression}],
        "filter": {"expression": where},
        "groupBy": [],
        "functions": [],
        "legend": "",
    }


def rule(
    name: str,
    spec: dict,
    severity: str,
    system: str,
    target: float,
    match: str,
    window: str,
    summary: str,
    description: str,
    op: str = "above",
) -> dict:
    return {
        "alert": name,
        "alertType": "TRACES_BASED_ALERT" if spec["signal"] == "traces" else "METRIC_BASED_ALERT",
        "ruleType": "threshold_rule",
        "description": description,
        "evalWindow": window,
        "frequency": "1m0s",
        "condition": {
            "compositeQuery": {
                "queryType": "builder",
                "panelType": "graph",
                "queries": [{"type": "builder_query", "spec": spec}],
            },
            "op": op,
            "target": target,
            "matchType": match,
            "selectedQueryName": "A",
        },
        "labels": {"severity": severity, "system": system},
        "annotations": {"summary": summary, "description": description},
        "disabled": False,
        "preferredChannels": [CHANNEL],
        "version": "v5",
    }


def rules() -> list[dict]:
    approvals = ", ".join(f"'{name}'" for name in APPROVAL_ACTIVITIES)
    return [
        rule(
            "Queue backlog high",
            metric("antara_queue_backlog", "max", "max", group_by=("queue",)),
            "warning",
            "queues",
            50,
            "all_the_times",
            "5m0s",
            "The {{$labels.queue}} queue has {{$value}} tasks waiting",
            "Workers are not keeping up with a Temporal task queue for five minutes. KEDA should be adding pods.",
        ),
        rule(
            "API turning requests away (429)",
            metric("antara_api_rejected_total", "increase", "sum"),
            "warning",
            "api",
            20,
            "in_total",
            "5m0s",
            "The API refused {{$value}} requests in five minutes",
            "Backpressure is on: the API answered 429 because its queues or in-flight limit were full.",
        ),
        rule(
            "Model gateway busy (429)",
            metric("antara_gateway_rejected_total", "increase", "sum", "reason = 'busy'"),
            "warning",
            "model-gateway",
            50,
            "in_total",
            "5m0s",
            "The model gateway refused {{$value}} calls in five minutes",
            "The model is saturated; callers retry with backoff, but answers are slowing down.",
        ),
        rule(
            "Pods restarting",
            metric("k8s.container.restarts", "max", "max", LIVE_PODS, ("k8s.pod.name",), ("runningDiff",)),
            "critical",
            "kubernetes",
            0,
            "at_least_once",
            "10m0s",
            "{{$labels.k8s_pod_name}} restarted",
            "A container in the antara namespace restarted in the last ten minutes. Repeats mean a crash loop. "
            "Finished Job pods are left out.",
        ),
        rule(
            "Containers not ready",
            metric("k8s.container.ready", "latest", "min", LIVE_PODS, ("k8s.pod.name",)),
            "error",
            "kubernetes",
            1,
            "all_the_times",
            "5m0s",
            "{{$labels.k8s_pod_name}} has not been ready for five minutes",
            "A container stayed not ready for five minutes: it is crash looping, failing its probe or cannot start. "
            "Finished Job pods are left out.",
            "below",
        ),
        rule(
            "Model gateway errors",
            traces("count()", "service.name = 'gateway' AND has_error = true"),
            "critical",
            "model-gateway",
            5,
            "in_total",
            "5m0s",
            "The model gateway failed {{$value}} calls in five minutes",
            "Calls to the model are failing. Answers and embeddings retry, but users wait or see errors.",
        ),
        rule(
            "Model calls slow",
            metric("antara_gateway_upstream_seconds.bucket", "rate", "p95", group_by=("kind",)),
            "warning",
            "model-gateway",
            20,
            "on_average",
            "5m0s",
            "p95 {{$labels.kind}} model calls take {{$value}} s",
            "The model server is slow: the 95th percentile call took over 20 seconds on average for five minutes.",
        ),
        rule(
            "Documents stuck in processing",
            metric("antara_documents_processing", "max", "max"),
            "warning",
            "documents",
            0,
            "all_the_times",
            "15m0s",
            "{{$value}} documents have been processing for 15 minutes",
            "Uploads are not becoming ready. Check the ingest workers and the reconciler, which repairs stuck ones.",
        ),
        rule(
            "Approval workflow failures",
            metric(
                "temporal_activity_execution_failed",
                "increase",
                "sum",
                f"activity_type IN ({approvals})",
                ("activity_type",),
            ),
            "error",
            "approvals",
            0,
            "in_total",
            "10m0s",
            "{{$labels.activity_type}} failed {{$value}} times in ten minutes",
            "An approval or access step failed. Temporal retries it, but a request may be stuck waiting.",
        ),
    ]


def channel(url: str, secret: str) -> dict:
    return {
        "name": CHANNEL,
        "webhook_configs": [
            {
                "send_resolved": True,
                "url": url,
                "http_config": {"authorization": {"type": "Bearer", "credentials": secret}},
            }
        ],
    }


def provision(signoz, url: str, secret: str) -> dict:
    existing = signoz.request("GET", "/api/v1/channels").get("data") or []
    found = next((item for item in existing if item.get("name") == CHANNEL), None)
    if found:
        signoz.request("PUT", f"/api/v1/channels/{found['id']}", channel(url, secret))
    else:
        signoz.request("POST", "/api/v1/channels", channel(url, secret))
    current = {
        item.get("alert"): item.get("id") for item in signoz.request("GET", "/api/v1/rules")["data"]["rules"] or []
    }
    created = updated = 0
    for body in rules():
        if body["alert"] in current:
            signoz.request("PUT", f"/api/v1/rules/{current[body['alert']]}", body)
            updated += 1
        else:
            signoz.request("POST", "/api/v1/rules", body)
            created += 1
    return {"channel": "updated" if found else "created", "created": created, "updated": updated}


def main() -> None:
    from signoz_dashboards import Signoz

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--signoz", default=os.environ.get("SIGNOZ_PUBLIC_URL", "http://localhost:8301/signoz"))
    parser.add_argument("--email", default=os.environ.get("SIGNOZ_EMAIL", "admin@antara.local"))
    parser.add_argument("--password", default=os.environ.get("SIGNOZ_PASSWORD", "Antara-Observe-2026!"))
    parser.add_argument("--url", default=os.environ.get("ALERT_WEBHOOK_URL", API_URL), help="where SigNoz posts alerts")
    args = parser.parse_args()
    secret = os.environ.get("ALERT_WEBHOOK_SECRET", "")
    if not secret:
        sys.exit("Set ALERT_WEBHOOK_SECRET to the value in the antara-alerts Secret")
    report = provision(Signoz(args.signoz, args.email, args.password), args.url, secret)
    print(
        f"SigNoz channel '{CHANNEL}' {report['channel']} -> {args.url}; "
        f"alert rules: {report['created']} created, {report['updated']} updated"
    )


if __name__ == "__main__":
    main()
