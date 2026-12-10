import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { approvalCounts, askLine, holderNow, leaseAsked, stepPerson, leaseBody, leaseChoices, leaseOption, noticeFoot, noticeOutcome, peerLine, slaHours } from "./approvals.ts";

const HOUR = 3600;
const DAY = 86400;

describe("an approver may shorten a lease but never lengthen it", () => {
  test("the choices stop at what was asked for and include it", () => {
    assert.deepEqual(leaseChoices(7 * DAY), [HOUR, DAY, 7 * DAY]);
    assert.deepEqual(leaseChoices(10 * DAY), [HOUR, DAY, 7 * DAY, 10 * DAY]);
    assert.deepEqual(leaseChoices(30 * DAY), [HOUR, DAY, 7 * DAY, 30 * DAY]);
  });

  test("the server's list wins, so approver and requester share one set of durations", () => {
    assert.deepEqual(leaseChoices(30 * DAY, [HOUR, DAY, 7 * DAY, 30 * DAY]), [HOUR, DAY, 7 * DAY, 30 * DAY]);
  });

  test("the option the request lasts says whether the requester asked for it", () => {
    assert.equal(leaseOption(7 * DAY, 7 * DAY, 7 * DAY), "for 7 days (as asked)");
    assert.equal(leaseOption(30 * DAY, 30 * DAY, null), "for 30 days (no duration given)");
    assert.equal(leaseOption(DAY, 7 * DAY, 7 * DAY), "for 1 day");
  });

  test("an old request with no duration says so instead of claiming one was asked", () => {
    assert.equal(leaseAsked(7 * DAY, 7 * DAY), "Asked for 7 days");
    assert.equal(leaseAsked(30 * DAY, null), "No duration given · up to 30 days");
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

describe("a decided step names who decided it, not who holds it after escalation", () => {
  const escalated = { status: "PENDING", approver_id: "carol", approver_name: "Carol Smith", escalation_level: 1, escalated_to: "ravi", escalated_to_name: "Ravi Menon" };

  test("an open step names its holder", () => {
    assert.equal(stepPerson(escalated), "Ravi Menon");
  });

  test("a denied or approved step names the decider by display name", () => {
    assert.equal(stepPerson({ ...escalated, status: "DENIED", decided_by: "carol", decided_by_name: "Carol Smith" }), "Carol Smith");
    assert.equal(stepPerson({ ...escalated, status: "APPROVED", decided_by: "ravi", decided_by_name: "Ravi Menon" }), "Ravi Menon");
  });

  test("a decider missing from the directory falls back to their id", () => {
    assert.equal(stepPerson({ ...escalated, status: "DENIED", decided_by: "carol", decided_by_name: null }), "carol");
  });

  test("a decided step with no decider recorded still names its holder", () => {
    assert.equal(stepPerson({ ...escalated, status: "DENIED", decided_by: null }), "Ravi Menon");
  });
});

describe("the bell", () => {
  test("a decided request reads as its outcome", () => {
    assert.equal(noticeOutcome({ outcome: "approved" }), "Approved");
    assert.equal(noticeOutcome({ outcome: "denied" }), "Denied");
    assert.equal(noticeOutcome({ outcome: "expired" }), "Expired");
    assert.equal(noticeOutcome({ outcome: null }), null);
    assert.equal(noticeOutcome({}), null);
    assert.equal(noticeOutcome({ outcome: "escalated" }), "Escalated");
    assert.equal(noticeOutcome({ outcome: "withdrawn" }), "Withdrawn");
  });

  test("the approver reads who decided or where the ask went", () => {
    assert.equal(noticeFoot({ outcome: "escalated", outcome_detail: "Dave Okafor" }), "escalated to Dave Okafor, nothing left for you to do");
    assert.equal(noticeFoot({ outcome: "approved", outcome_detail: "Dave Okafor" }), "approved by Dave Okafor");
    assert.equal(noticeFoot({ outcome: "expired" }), "expired, nothing left to do");
    assert.equal(noticeFoot({ outcome: null }), "");
  });
});

describe("one phrasing for an ask everywhere", () => {
  test("names the person, the role and the resource", () => {
    assert.equal(askLine("Alice Wong", "read", "Corporate VPN"), "Alice Wong wants read access to Corporate VPN");
  });
});

describe("approver context", () => {
  test("peers are counted out of the department", () => {
    assert.equal(peerLine({ department: "Finance", size: 8, read: 3, write: 0 }, "read"), "3 of 8 others in Finance hold read");
    assert.equal(peerLine({ department: "Finance", size: 8, read: 1, write: 0 }, "read"), "1 of 8 others in Finance holds read");
    assert.equal(peerLine({ department: "Finance", size: 8, read: 0, write: 0 }, "write"), "None of the 8 others in Finance hold write");
    assert.equal(peerLine({ department: "Finance", size: 8, read: 8, write: 0 }, "read"), "All 8 others in Finance hold read");
    assert.equal(peerLine({ department: "Finance", size: 1, read: 0, write: 1 }, "write"), "The one other person in Finance holds write");
    assert.equal(peerLine({ department: "People", size: 1, read: 0, write: 0 }, "write"), "The one other person in People does not hold write");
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
