import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { openSplit, requestCounts } from "./requests.ts";

describe("open requests are counted once, split by who they wait on", () => {
  const items = [
    { kind: "access", open: true, pending: true },
    { kind: "ticket", open: true },
    { kind: "incident", open: true },
    { kind: "access", open: false, pending: false },
  ];

  test("approvals and tickets are counted apart and add up to the open total", () => {
    assert.deepEqual(requestCounts(items), { open: 3, approvals: 1, tickets: 2 });
    assert.deepEqual(requestCounts(null), { open: 0, approvals: 0, tickets: 0 });
  });

  test("the tile foot names each kind instead of calling a ticket an approval", () => {
    assert.equal(openSplit(requestCounts(items)), "1 access ask with an approver · 2 tickets with the service desk");
    assert.equal(openSplit({ open: 2, approvals: 2, tickets: 0 }), "2 access asks with an approver");
    assert.equal(openSplit({ open: 0, approvals: 0, tickets: 0 }), "nothing waiting on anyone");
  });

  test("an active grant is held access, not an ask waiting on an approver", () => {
    const held = [
      { kind: "access", open: true, pending: false },
      { kind: "access", open: true, pending: false },
      { kind: "access", open: true, pending: true },
    ];
    assert.deepEqual(requestCounts(held), { open: 1, approvals: 1, tickets: 0 });
  });
});
