import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { audience, audienceFilters, audienceKind, authorOf, canUpload, pickPerson, roleOf } from "./roles.ts";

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

describe("audience says who may read a document in plain words", () => {
  test("employees and contractors together are everyone", () => {
    assert.equal(audience(["employees", "contractors", "managers", "security-leads"]), "Everyone");
    assert.equal(audienceKind(["employees", "contractors"]), "everyone");
  });

  test("employees without contractors are all employees, not a role code", () => {
    assert.equal(audience(["employees"]), "All employees");
    assert.equal(audience(["employees", "managers", "security-leads"]), "All employees");
    assert.equal(audienceKind(["employees", "managers"]), "employees");
  });

  test("anything narrower lists the roles", () => {
    assert.equal(audience(["managers", "people-ops", "executives"]), "Executives, People ops, Managers");
    assert.equal(audienceKind(["security-leads"]), "restricted");
  });
});

describe("authorOf hides the seeding robot", () => {
  test("seeded documents come from the IT library", () => {
    assert.equal(authorOf("seed"), "IT library");
    assert.equal(authorOf("dave"), "dave");
    assert.equal(authorOf(null), "");
  });
});

describe("only curating groups may upload", () => {
  test("employees and contractors may not, the desk, managers, SREs and security leads may", () => {
    assert.equal(canUpload(["employees"]), false);
    assert.equal(canUpload(["contractors"]), false);
    assert.equal(canUpload(["employees", "auditors"]), false);
    for (const group of ["service-desk", "managers", "operators", "security-leads", "people-ops"]) assert.equal(canUpload([group]), true);
  });
});

describe("document audience filters match the rows and only offer what the viewer can see", () => {
  test("a filter appears only when a visible document has that audience, worded like the rows", () => {
    const docs = [{ groups: ["employees", "contractors"] }, { groups: ["employees"] }];
    assert.deepEqual(audienceFilters(docs), [
      ["everyone", "Everyone"],
      ["employees", "All employees"],
    ]);
    assert.deepEqual(audienceFilters([...docs, { groups: ["security-leads"] }]).map(([kind]) => kind), ["everyone", "employees", "restricted"]);
    assert.deepEqual(audienceFilters([]), []);
  });
});
