import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { approvalCounts, holderNow, leaseBody, leaseChoices, noticeOutcome, peerLine, slaHours } from "./approvals.ts";

const HOUR = 3600;
const DAY = 86400;

describe("an approver may shorten a lease but never lengthen it", () => {
  test("the choices stop at what was asked for and include it", () => {
    assert.deepEqual(leaseChoices(7 * DAY), [HOUR, DAY, 7 * DAY]);
    assert.deepEqual(leaseChoices(10 * DAY), [HOUR, DAY, 7 * DAY, 10 * DAY]);
    assert.deepEqual(leaseChoices(30 * DAY), [HOUR, DAY, 7 * DAY, 14 * DAY, 30 * DAY]);
  });

  test("a lease shorter than an hour cannot be shortened", () => {
    assert.deepEqual(leaseChoices(180), []);
    assert.deepEqual(leaseChoices(null), []);
  });

  test("whole days are sent as days and anything else as hours", () => {
    assert.deepEqual(leaseBody(7 * DAY), { days: 7 });
    assert.deepEqual(leaseBody(HOUR), { hours: 1 });
    assert.deepEqual(leaseBody(36 * HOUR), { hours: 36 });
  });
});

describe("the card names who holds the step now", () => {
  const step = { position: 1, total: 1, kind: "manager", status: "PENDING", approver_id: "carol", approver_name: "Carol Smith" };

  test("before escalation it is the approver", () => {
    assert.equal(holderNow(step), "Carol Smith");
  });

  test("after one escalation it is the approver's manager", () => {
    assert.equal(holderNow({ ...step, escalation_level: 1, escalated_to: "ravi", escalated_to_name: "Ravi Menon" }), "Ravi Menon");
  });

  test("after the second escalation it is the security leads", () => {
    assert.equal(holderNow({ ...step, escalation_level: 2, escalated_to: "ravi" }), "the security leads");
  });

  test("a group step names the group", () => {
    assert.equal(holderNow({ ...step, approver_id: null, approver_name: null, approver_group: "security-leads" }), "Security leads");
  });
});

describe("the bell", () => {
  test("a decided request reads as its outcome", () => {
    assert.equal(noticeOutcome({ outcome: "approved" }), "Approved");
    assert.equal(noticeOutcome({ outcome: "denied" }), "Denied");
    assert.equal(noticeOutcome({ outcome: "expired" }), "Expired");
    assert.equal(noticeOutcome({ outcome: null }), null);
    assert.equal(noticeOutcome({}), null);
  });
});

describe("approver context", () => {
  test("peers are counted out of the department", () => {
    assert.equal(peerLine({ department: "Finance", size: 8, read: 3, write: 0 }, "read"), "3 of 8 others in Finance hold read");
    assert.equal(peerLine({ department: "Finance", size: 1, read: 0, write: 1 }, "write"), "1 of 1 other in Finance holds write");
    assert.equal(peerLine({ department: "Finance", size: 0, read: 0, write: 0 }, "read"), "Nobody else in Finance");
    assert.equal(peerLine(null, "read"), null);
  });

  test("the SLA is said in hours or minutes", () => {
    assert.equal(slaHours(4 * HOUR), "4 h");
    assert.equal(slaHours(120), "2 min");
    assert.equal(slaHours(90 * 60), "1.5 h");
  });

  test("only high-risk requests count as high risk, escalations are counted on their own", () => {
    const items = [
      { risk: "high", escalated: false },
      { risk: "low", escalated: true },
      { risk: "medium", escalated: false },
      { risk: "High", escalated: true },
    ];
    assert.deepEqual(approvalCounts(items), { high: 2, escalated: 2, routine: 2 });
  });
});
