import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { alertLabels, groupAlerts, modelAlerts, modelTile, nodeLabels, podAlerts } from "./ops.ts";

const alert = (name: string, severity: string, subject: string, system = "kubernetes") => ({ name, severity, subject, system, summary: `${subject} is unwell` });

describe("groupAlerts folds repeated firings of one rule into one row", () => {
  test("rules keep the order they arrive in, and the worst severity leads each group", () => {
    const groups = groupAlerts([
      alert("Containers not ready", "warning", "api-1"),
      alert("Queue backlog high", "critical", "agent", "queues"),
      alert("Containers not ready", "error", "tools-2"),
    ]);
    assert.deepEqual(groups.map((group) => [group.name, group.severity, group.alerts.length]), [
      ["Containers not ready", "error", 2],
      ["Queue backlog high", "critical", 1],
    ]);
  });

  test("a group names everything it is about", () => {
    const [group] = groupAlerts([alert("Pods restarting", "critical", "api-1"), alert("Pods restarting", "critical", "api-2")]);
    assert.deepEqual(group.subjects, ["api-1", "api-2"]);
  });

  test("nothing firing means no groups", () => {
    assert.deepEqual(groupAlerts([]), []);
  });
});

describe("podAlerts counts the firing alerts about pods", () => {
  test("only kubernetes alerts count", () => {
    assert.equal(podAlerts([alert("Pods restarting", "critical", "api-1"), alert("Queue backlog high", "warning", "agent", "queues")]), 1);
  });
});

describe("nodeLabels drops the prefix every node name shares", () => {
  test("GKE node names keep only the part that tells them apart", () => {
    assert.deepEqual(nodeLabels(["gke-antara-gke-default-pool-10c8c6e6-k2x1", "gke-antara-gke-default-pool-3bece8e0-d9q4"]), {
      "gke-antara-gke-default-pool-10c8c6e6-k2x1": "10c8c6e6-k2x1",
      "gke-antara-gke-default-pool-3bece8e0-d9q4": "3bece8e0-d9q4",
    });
  });

  test("the cut happens at a dash, never inside a word", () => {
    assert.deepEqual(nodeLabels(["antara-server", "antara-serverless"]), { "antara-server": "server", "antara-serverless": "serverless" });
  });

  test("a single node, or names with nothing in common, stay whole", () => {
    assert.deepEqual(nodeLabels(["antara-server"]), { "antara-server": "antara-server" });
    assert.deepEqual(nodeLabels(["alpha", "beta"]), { alpha: "alpha", beta: "beta" });
  });
});

describe("the alert drawer shows the labels a person can use", () => {
  test("internal and repeated labels are hidden and keys read as words", () => {
    const labels = {
      kind: "chat",
      ruleId: "01a25eb9",
      ruleSource: "http://localhost:8000/signoz/alerts/overview?ruleId=01a25eb9",
      system: "model-gateway",
      severity: "warning",
      alertname: "Model calls slow",
      "threshold.name": "warning",
      "service.name": "gateway",
      __name__: "x",
    };
    assert.deepEqual(alertLabels(labels), [
      ["Kind", "chat"],
      ["Service name", "gateway"],
    ]);
  });
});

describe("model alerts are told apart from the rest", () => {
  test("alerts on the model gateway or about model calls count", () => {
    const alerts = [alert("Model calls slow", "warning", "chat", "model-gateway"), alert("Pod restarting", "error", "api"), alert("Ollama down", "critical", "x", "ollama")];
    assert.deepEqual(modelAlerts(alerts).map((item) => item.name), ["Model calls slow", "Ollama down"]);
  });
});

describe("the model tile agrees with the alerts", () => {
  const slow = [alert("Model calls slow", "warning", "chat", "model-gateway")];

  test("serving only when the gateway answers and no model alert fires", () => {
    assert.deepEqual(modelTile({ ok: true }, []), { word: "Serving", tone: "good" });
    assert.deepEqual(modelTile({ ok: true }, slow), { word: "Degraded", tone: "warn" });
    assert.deepEqual(modelTile({ ok: false }, slow), { word: "Down", tone: "bad" });
    assert.equal(modelTile(undefined, slow), null);
  });
});
