import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { chosen, personasFor } from "./personas.ts";

describe("personasFor lists the homes a person may open, their main job first", () => {
  test("a CISO is a security lead first, then an executive and a manager, and always themselves", () => {
    assert.deepEqual(personasFor(["employees", "managers", "security-leads", "executives"]), ["security", "executive", "manager", "employee"]);
  });

  test("each demo person lands on their own job", () => {
    assert.deepEqual(personasFor(["managers", "employees"]), ["manager", "employee"]);
    assert.deepEqual(personasFor(["operators", "employees"]), ["operator", "employee"]);
    assert.deepEqual(personasFor(["service-desk", "employees"]), ["desk", "employee"]);
    assert.deepEqual(personasFor(["employees", "auditors"]), ["auditor", "employee"]);
    assert.deepEqual(personasFor(["employees", "managers", "executives"]), ["executive", "manager", "employee"]);
    assert.deepEqual(personasFor(["employees"]), ["employee"]);
  });

  test("contractors and people with no groups still get their own home", () => {
    assert.deepEqual(personasFor(["contractors"]), ["employee"]);
    assert.deepEqual(personasFor([]), ["employee"]);
  });
});

describe("chosen keeps a saved choice only while the person still holds that role", () => {
  test("the first home is the default", () => {
    assert.equal(chosen(["managers", "employees"], null), "manager");
  });

  test("a saved home that still applies wins", () => {
    assert.equal(chosen(["managers", "security-leads"], "manager"), "manager");
  });

  test("a saved home the person lost falls back to the default", () => {
    assert.equal(chosen(["employees"], "operator"), "employee");
    assert.equal(chosen(["employees"], "nonsense"), "employee");
  });
});
