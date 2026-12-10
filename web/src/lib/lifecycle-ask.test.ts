import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { type Ask, missing, moment, todayUtc } from "../components/lifecycle/ask.ts";

const JOINER: Ask = {
  kind: "joiner",
  user_id: "priya.shah",
  display_name: "Priya Shah",
  title: "Analyst",
  department: "Finance",
  manager_id: "fiona",
  group: "employees",
  reason: "Starts Monday on the finance team",
  start_date: "2026-12-14",
  end_date: "",
  effective_date: "",
};

describe("a lifecycle ask says what is still missing before it can be reviewed", () => {
  test("a complete onboarding is ready", () => {
    assert.equal(missing(JOINER), null);
  });

  test("a new person needs a department and a manager", () => {
    assert.equal(missing({ ...JOINER, department: "" }), "Choose a department");
    assert.equal(missing({ ...JOINER, manager_id: "" }), "Choose a manager");
  });

  test("a contractor needs an end date after the start date", () => {
    assert.equal(missing({ ...JOINER, group: "contractors" }), "Choose the contract's end date");
    assert.equal(missing({ ...JOINER, group: "contractors", end_date: "2026-12-01" }), "The end date must come after the start date");
    assert.equal(missing({ ...JOINER, group: "contractors", end_date: "2027-03-31" }), null);
  });

  test("an offboarding needs no fields beyond the reason", () => {
    const leaver: Ask = { ...JOINER, kind: "leaver", department: "", manager_id: "", reason: "" };
    assert.equal(missing(leaver), null);
  });

  test("the reason is counted under its own box, not listed as a missing field", () => {
    assert.equal(missing({ ...JOINER, reason: "New" }), null);
  });
});

describe("dates are the server's UTC days", () => {
  test("today is the UTC calendar day", () => {
    assert.equal(todayUtc(new Date("2026-12-10T23:30:00-08:00")), "2026-12-11");
  });

  test("a scheduled moment reads in UTC", () => {
    assert.equal(moment("2026-12-12T00:00:00+00:00"), "12 Dec 2026, 00:00 UTC");
  });
});
