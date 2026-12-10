import re

from scripts import signoz_alerts

URL = "http://api:8000/alerts/signoz"


class FakeSignoz:
    def __init__(self, channels: list[dict] | None = None, rules: list[dict] | None = None) -> None:
        self.channels = channels or []
        self.rules = rules or []
        self.calls: list[tuple[str, str, object]] = []

    def request(self, method: str, path: str, body: object | None = None) -> dict:
        self.calls.append((method, path, body))
        if (method, path) == ("GET", "/api/v1/channels"):
            return {"status": "success", "data": self.channels}
        if (method, path) == ("GET", "/api/v1/rules"):
            return {"status": "success", "data": {"rules": self.rules}}
        return {"status": "success", "data": {"id": "new"}}


def test_every_rule_pages_the_antara_channel_with_a_severity_and_a_system() -> None:
    rules = signoz_alerts.rules()
    names = [rule["alert"] for rule in rules]
    assert names == [
        "Queue backlog high",
        "API turning requests away (429)",
        "Model gateway busy (429)",
        "Pods restarting",
        "Containers not ready",
        "Model gateway errors",
        "Model calls slow",
        "Documents stuck in processing",
        "Approval workflow failures",
    ]
    for rule in rules:
        assert rule["preferredChannels"] == [signoz_alerts.CHANNEL]
        assert rule["labels"]["severity"] in ("critical", "error", "warning", "info")
        assert rule["labels"]["system"]
        assert rule["annotations"]["summary"] and rule["annotations"]["description"]
        condition = rule["condition"]
        assert condition["selectedQueryName"] == "A" and condition["op"] in ("above", "below")
        assert condition["matchType"] in ("at_least_once", "all_the_times", "on_average", "in_total")
        [query] = condition["compositeQuery"]["queries"]
        assert query["type"] == "builder_query" and query["spec"]["name"] == "A"
        assert rule["ruleType"] == "threshold_rule" and rule["version"] == "v5"


def test_rules_watch_the_metrics_antara_exports() -> None:
    watched = {}
    for rule in signoz_alerts.rules():
        spec = rule["condition"]["compositeQuery"]["queries"][0]["spec"]
        watched[rule["alert"]] = (
            spec["signal"],
            spec["aggregations"][0].get("metricName"),
            spec["filter"]["expression"],
        )
    assert watched["Queue backlog high"][1] == "antara_queue_backlog"
    assert watched["API turning requests away (429)"][1] == "antara_api_rejected_total"
    assert watched["Model gateway busy (429)"][1:] == ("antara_gateway_rejected_total", "reason = 'busy'")
    assert watched["Pods restarting"][1] == "k8s.container.restarts"
    assert watched["Model gateway errors"][0] == "traces"
    assert "has_error = true" in watched["Model gateway errors"][2]
    assert watched["Documents stuck in processing"][1] == "antara_documents_processing"
    assert watched["Approval workflow failures"][1] == "temporal_activity_execution_failed"
    assert "'open_approval'" in watched["Approval workflow failures"][2]
    restarts = next(rule for rule in signoz_alerts.rules() if rule["alert"] == "Pods restarting")
    assert restarts["condition"]["compositeQuery"]["queries"][0]["spec"]["functions"] == [{"name": "runningDiff"}]
    traces = next(rule for rule in signoz_alerts.rules() if rule["alert"] == "Model gateway errors")
    assert traces["alertType"] == "TRACES_BASED_ALERT"


def test_the_channel_is_a_webhook_to_the_api_with_the_shared_secret_as_a_bearer_token() -> None:
    assert signoz_alerts.channel(URL, "s3cret") == {
        "name": "antara-api",
        "webhook_configs": [
            {
                "send_resolved": True,
                "url": URL,
                "http_config": {"authorization": {"type": "Bearer", "credentials": "s3cret"}},
            }
        ],
    }


def test_provisioning_creates_what_is_missing_and_updates_what_exists() -> None:
    signoz = FakeSignoz(
        channels=[{"id": 7, "name": "antara-api"}, {"id": 8, "name": "someone-else"}],
        rules=[{"id": "r1", "alert": "Queue backlog high"}, {"id": "r2", "alert": "Hand-made rule"}],
    )
    report = signoz_alerts.provision(signoz, URL, "s3cret")
    writes = [(method, path) for method, path, _ in signoz.calls if method != "GET"]
    assert writes[0] == ("PUT", "/api/v1/channels/7")
    assert ("PUT", "/api/v1/rules/r1") in writes
    assert writes.count(("POST", "/api/v1/rules")) == len(signoz_alerts.rules()) - 1
    assert ("DELETE", "/api/v1/rules/r2") not in writes
    assert report == {"channel": "updated", "created": len(signoz_alerts.rules()) - 1, "updated": 1}
    fresh = FakeSignoz()
    assert signoz_alerts.provision(fresh, URL, "s3cret")["channel"] == "created"
    assert ("POST", "/api/v1/channels") in [(method, path) for method, path, _ in fresh.calls]


def test_pod_rules_skip_finished_job_pods_and_stay_in_the_antara_namespace() -> None:
    for name in ("Pods restarting", "Containers not ready"):
        rule = next(rule for rule in signoz_alerts.rules() if rule["alert"] == name)
        where = rule["condition"]["compositeQuery"]["queries"][0]["spec"]["filter"]["expression"]
        assert "k8s.namespace.name = 'antara'" in where
        assert "k8s.job.name NOT EXISTS" in where


def test_summaries_name_labels_the_way_signoz_templates_expose_them() -> None:
    for rule in signoz_alerts.rules():
        for label in re.findall(r"\{\{\$labels\.([^}]+)\}\}", rule["annotations"]["summary"]):
            assert "." not in label, (rule["alert"], label)
    pods = [rule for rule in signoz_alerts.rules() if rule["labels"]["system"] == "kubernetes"]
    assert all("{{$labels.k8s_pod_name}}" in rule["annotations"]["summary"] for rule in pods)


def test_rerunning_updates_every_rule_in_place() -> None:
    existing = [{"id": f"r{index}", "alert": rule["alert"]} for index, rule in enumerate(signoz_alerts.rules())]
    signoz = FakeSignoz(channels=[{"id": 7, "name": "antara-api"}], rules=existing)
    report = signoz_alerts.provision(signoz, URL, "s3cret")
    assert report["created"] == 0 and report["updated"] == len(existing)
    assert ("POST", "/api/v1/rules") not in [(method, path) for method, path, _ in signoz.calls]
