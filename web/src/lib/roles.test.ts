import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { pickPerson, roleOf } from "./roles.ts";

const PEOPLE = [
  { user: "alice", groups: ["employees"], role: "Employee", can: "" },
  { user: "dave", groups: ["security-leads", "employees"], role: "Security lead", can: "" },
  { user: "maya", groups: ["executives", "managers", "employees"], role: "Executive", can: "" },
];

describe("roleOf names a person by their primary job", () => {
  test("a CISO who is also an executive and a manager is a security lead", () => {
    assert.equal(roleOf(["employees", "managers", "security-leads", "executives"]), "Security lead");
  });

  test("an executive who also manages people is an executive", () => {
    assert.equal(roleOf(["employees", "managers", "executives"]), "Executive");
  });

  test("an auditor, a manager and a plain employee", () => {
    assert.equal(roleOf(["employees", "auditors"]), "Auditor");
    assert.equal(roleOf(["managers", "employees"]), "Manager");
    assert.equal(roleOf(["employees"]), "Employee");
  });

  test("unknown groups are shown as they are", () => {
    assert.equal(roleOf(["ghosts"]), "ghosts");
  });
});

describe("pickPerson refuses names that are not demo people", () => {
  test("a known name signs in as that person", () => {
    assert.deepEqual(pickPerson(PEOPLE, "maya", "alice"), { person: PEOPLE[2], refused: null });
  });

  test("an unknown name keeps the saved person and says it was refused", () => {
    assert.deepEqual(pickPerson(PEOPLE, "zoe", "dave"), { person: PEOPLE[1], refused: "zoe" });
  });

  test("an unknown name with nobody saved falls back to the first person, still refused", () => {
    assert.deepEqual(pickPerson(PEOPLE, "zoe", null), { person: PEOPLE[0], refused: "zoe" });
  });

  test("no name asked for uses the saved person without a warning", () => {
    assert.deepEqual(pickPerson(PEOPLE, null, "dave"), { person: PEOPLE[1], refused: null });
  });

  test("an unknown saved cookie quietly falls back, since nobody asked for it now", () => {
    assert.deepEqual(pickPerson(PEOPLE, null, "zoe"), { person: PEOPLE[0], refused: null });
  });
});
