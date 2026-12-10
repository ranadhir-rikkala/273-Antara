import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { askLabel, endsIn, endsSoon, holdingsOf, isMine, platformOf, proofOf, sponsorOf, whoRequests } from "./catalog.ts";

const NOW = Date.parse("2026-12-10T12:00:00Z");
const HOUR = 3600;
const DAY = 86400;
const at = (seconds: number) => new Date(NOW + seconds * 1000).toISOString();

const ledger = { resource_id: "finance-ledger", name: "Finance ledger (BigQuery)", connector: "bigquery" };
const vpn = { resource_id: "vpn", name: "Corporate VPN", connector: "simulated" };
const cluster = { resource_id: "k8s-dev", name: "Dev cluster", connector: "kubernetes" };

function grant(system: string, role: string, extra: Record<string, unknown> = {}) {
  return { grant_id: `g-${system}-${role}`, system, role, connector: null, granted_at: at(-DAY), expires_at: at(6 * DAY), ...extra };
}

describe("the catalog marks what you already hold and what is waiting", () => {
  const grants = [grant("finance ledger (bigquery)", "read", { connector: "bigquery" }), grant("Somewhere else", "write")];
  const requests = [
    { kind: "access", id: "a1", status: "Waiting on Carol Smith", open: true, system: "Corporate VPN", role: "write", resource_id: null, pending: true },
    { kind: "access", id: "a2", status: "Waiting on Carol Smith", open: true, system: "Old name", role: "read", resource_id: "finance-ledger", pending: true },
    { kind: "access", id: "a3", status: "Denied by carol", open: false, system: "Corporate VPN", role: "read", resource_id: "vpn", pending: false },
    { kind: "ticket", id: "t1", status: "Waiting on the service desk", open: true },
  ];
  const held = holdingsOf([ledger, vpn, cluster], grants, requests);

  test("a grant belongs to the resource it names, whatever the case", () => {
    assert.deepEqual(held["finance-ledger"].grants.map((item) => item.role), ["read"]);
    assert.equal(held.vpn.grants.length, 0);
  });

  test("a waiting request matches by resource id or by name, and decided ones are left out", () => {
    assert.deepEqual(held["finance-ledger"].pending.map((item) => item.id), ["a2"]);
    assert.deepEqual(held.vpn.pending.map((item) => item.id), ["a1"]);
  });

  test("my access lists only resources held or waiting", () => {
    assert.equal(isMine(held["finance-ledger"]), true);
    assert.equal(isMine(held.vpn), true);
    assert.equal(isMine(held["k8s-dev"]), false);
    assert.equal(isMine(undefined), false);
  });

  test("missing lists read as nothing held", () => {
    assert.deepEqual(holdingsOf([vpn], null, undefined).vpn, { grants: [], pending: [] });
  });
});

describe("a grant says when it ends in plain words", () => {
  test("days, hours and minutes, singular when one", () => {
    assert.equal(endsIn(at(6 * DAY + HOUR), NOW), "ends in 6 days");
    assert.equal(endsIn(at(DAY + 2 * HOUR), NOW), "ends in 1 day");
    assert.equal(endsIn(at(5 * HOUR + 60), NOW), "ends in 5 hours");
    assert.equal(endsIn(at(HOUR), NOW), "ends in 1 hour");
    assert.equal(endsIn(at(20 * 60), NOW), "ends in 20 minutes");
    assert.equal(endsIn(at(30), NOW), "ends in 1 minute");
  });

  test("standing access and access already over", () => {
    assert.equal(endsIn(null, NOW), "no end date");
    assert.equal(endsIn(at(-60), NOW), "ending now");
  });

  test("access ending within two days is flagged as soon", () => {
    assert.equal(endsSoon(at(DAY), NOW), true);
    assert.equal(endsSoon(at(3 * DAY), NOW), false);
    assert.equal(endsSoon(null, NOW), false);
  });
});

describe("a grant on a live connector can be proved, and others say so honestly", () => {
  test("Google Cloud and Kubernetes are named with the right preposition", () => {
    assert.deepEqual(platformOf("gcs"), { name: "Google Cloud", short: "GCP", on: "on" });
    assert.deepEqual(platformOf("bigquery"), platformOf("pubsub"));
    assert.deepEqual(platformOf("compute"), platformOf("gcs"));
    assert.deepEqual(platformOf("kubernetes"), { name: "Kubernetes", short: "Kubernetes", on: "in" });
    assert.equal(platformOf("simulated"), null);
    assert.equal(platformOf(null), null);
  });

  test("a resource without a live connector never offers a check", () => {
    assert.deepEqual(proofOf("simulated", grant("Corporate VPN", "read"), NOW), { state: "none", tone: "", text: "No live connector", action: null });
  });

  test("a grant not yet placed on the live system says so without a check", () => {
    assert.deepEqual(proofOf("gcs", grant("Bucket", "read"), NOW), { state: "setup", tone: "", text: "Not on Google Cloud yet", action: null });
  });

  test("a placed grant that was never checked offers the check", () => {
    assert.deepEqual(proofOf("bigquery", grant("Ledger", "read", { connector: "bigquery" }), NOW), {
      state: "unchecked",
      tone: "",
      text: "Not checked on Google Cloud yet",
      action: "Check on GCP",
    });
  });

  test("the last result reads as verified or not found, with when it was checked", () => {
    const seen = grant("Ledger", "read", { connector: "bigquery", checked_at: at(-5 * 60), checked_live: true });
    assert.deepEqual(proofOf("bigquery", seen, NOW), { state: "verified", tone: "good", text: "Verified on Google Cloud", when: "Checked 5 min ago", action: "Check on GCP" });
    const gone = grant("Dev cluster", "write", { connector: "kubernetes", checked_at: at(-10), checked_live: false });
    assert.deepEqual(proofOf("kubernetes", gone, NOW), { state: "missing", tone: "bad", text: "Not found in Kubernetes", when: "Checked just now", action: "Check in Kubernetes" });
  });
});

describe("the request button reads for what you already hold", () => {
  const empty = { grants: [], pending: [] };
  test("nothing held asks, everything held extends, part held asks for the rest", () => {
    assert.equal(askLabel(["read", "write"], empty), "Request access");
    assert.equal(askLabel(["read"], { grants: [grant("x", "read")], pending: [] }), "Extend access");
    assert.equal(askLabel(["read", "write"], { grants: [grant("x", "read")], pending: [] }), "Request write access");
    assert.equal(askLabel(["read", "write"], undefined), "Request access");
  });

  test("a role already waiting is not offered again", () => {
    const ask = { kind: "access", id: "a1", status: "Waiting on Carol Smith", open: true, role: "read", pending: true };
    assert.equal(askLabel(["read", "write"], { grants: [grant("x", "write")], pending: [ask] }), "Extend access");
    assert.equal(askLabel(["read", "write"], { grants: [], pending: [ask] }), "Request write access");
  });
});

describe("whoRequests", () => {
  const people = [
    { user_id: "bob", display_name: "Bob Taylor", manager_id: "jun" },
    { user_id: "jun", display_name: "Jun Park", manager_id: null },
    { user_id: "lone", display_name: "Lone Wolf", manager_id: null },
  ];

  test("names the sponsor when the directory knows one", () => {
    assert.equal(sponsorOf(people, "bob"), "Jun Park");
    assert.equal(whoRequests("Jun Park"), "Contractors can't request access themselves. Ask your sponsor, Jun Park, to request it for you, or ask the service desk in the assistant.");
  });

  test("falls back to the service desk without a sponsor", () => {
    assert.equal(sponsorOf(people, "lone"), null);
    assert.equal(sponsorOf(people, "ghost"), null);
    assert.equal(sponsorOf(undefined, "bob"), null);
    assert.equal(sponsorOf([{ user_id: "bob", display_name: "Bob", manager_id: "gone" }], "bob"), null);
    assert.equal(whoRequests(null), "Contractors can't request access themselves. Ask your sponsor or the service desk in the assistant to request it for you.");
  });
});
