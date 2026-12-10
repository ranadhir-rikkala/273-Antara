import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { csvName, detailEntries, factName, rowAbout, rowFacts, rowWho, trailQuery } from "./audit.ts";

describe("trailQuery sends only the filters that are set", () => {
  test("a period alone", () => {
    assert.equal(trailQuery({ days: "30", kind: "all", actor: "" }), "days=30");
  });

  test("kind and a trimmed actor", () => {
    assert.equal(trailQuery({ days: "90", kind: "approvals", actor: " carol " }), "days=90&kind=approvals&actor=carol");
  });
});

describe("csvName says what the export holds", () => {
  test("names the window, the kind and the person", () => {
    assert.equal(csvName({ days: "7", kind: "all", actor: "" }), "antara-audit-7d.csv");
    assert.equal(csvName({ days: "365", kind: "reviews", actor: "dave" }), "antara-audit-365d-reviews-dave.csv");
  });
});

describe("detailEntries shows every fact in words", () => {
  test("known keys get names, unknown keys read as words", () => {
    assert.equal(factName("request_id"), "Request");
    assert.equal(factName("on_behalf_of"), "On behalf of");
    assert.equal(factName("auto_revoke"), "Auto revoke");
  });

  test("lists, objects, flags and empty values are all shown, none dropped", () => {
    assert.deepEqual(
      detailEntries({ grant_id: "g-1", groups: ["managers", "employees"], outcome: { revoked: 2 }, removed: true, note: "", step: 1 }),
      [
        ["Grant", "g-1"],
        ["Groups", "managers, employees"],
        ["Outcome", '{"revoked":2}'],
        ["Removed", "yes"],
        ["Note", "–"],
        ["Approval step", "1"],
      ],
    );
  });

  test("a missing detail is an empty list", () => {
    assert.deepEqual(detailEntries(null), []);
  });
});

describe("a trail row reads as names and resources, not ids", () => {
  const row = { audit_id: "7", actor_id: "carol", action: "approval.denied", event: "Approver denied a request", kind: "approvals", subject: "request_id=q-1", detail: { request_id: "q-1" }, created_at: "2026-12-10T06:00:00Z" };

  test("the server's labelled facts and summary win", () => {
    const told = { ...row, actor_name: "Carol Smith", about: "Alice Wong · read access to Corporate VPN · 7 days", facts: [{ label: "Requested by", value: "Alice Wong" }] };
    assert.equal(rowWho(told), "Carol Smith");
    assert.equal(rowAbout(told), "Alice Wong · read access to Corporate VPN · 7 days");
    assert.deepEqual(rowFacts(told), [["Requested by", "Alice Wong"]]);
  });

  test("an older reply still reads without raw key=value text", () => {
    assert.equal(rowWho(row), "carol");
    assert.equal(rowAbout(row), "Request q-1");
    assert.deepEqual(rowFacts(row), [["Request", "q-1"]]);
  });
});
