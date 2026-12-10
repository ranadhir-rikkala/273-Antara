import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { decisionGap, lengthHint, MIN_REASON, roleChangeGap } from "./hints.ts";

describe("a short reason says how far it is from enough", () => {
  test("an empty box names the minimum", () => {
    assert.equal(lengthHint("", MIN_REASON), "At least 10 characters");
    assert.equal(lengthHint("   ", MIN_REASON), "At least 10 characters");
  });

  test("a short reason counts what is there", () => {
    assert.equal(lengthHint("PIP", MIN_REASON), "3/10 characters — add a few words");
    assert.equal(lengthHint("  PIP  ", MIN_REASON), "3/10 characters — add a few words");
  });

  test("a long enough reason needs no hint", () => {
    assert.equal(lengthHint("On a PIP now", MIN_REASON), null);
    assert.equal(lengthHint("0123456789", MIN_REASON), null);
  });

  test("other minimums and nudges read the same way", () => {
    assert.equal(lengthHint("ok", 5), "2/5 characters — add a few words");
    assert.equal(lengthHint("Q4", 3, "make the name longer"), "2/3 characters — make the name longer");
  });
});

describe("a role change says why it cannot be sent yet", () => {
  test("nothing ticked or unticked", () => {
    assert.equal(roleChangeGap([], []), "No role changed yet: tick or untick one above");
  });

  test("an addition or a removal is enough", () => {
    assert.equal(roleChangeGap(["managers"], []), null);
    assert.equal(roleChangeGap([], ["contractors"]), null);
  });
});

describe("an access review's bulk bar says why its buttons are off", () => {
  test("nothing selected", () => {
    assert.equal(decisionGap(0, "", 5, true), "Select the grants to decide on");
  });

  test("revoking and reducing need a reason", () => {
    assert.equal(decisionGap(2, "", 5, true), "Keep needs no reason; Revoke and Change to read need one (0/5 characters)");
    assert.equal(decisionGap(2, "gone", 5, true), "Keep needs no reason; Revoke and Change to read need one (4/5 characters)");
  });

  test("only write access can be reduced to read", () => {
    assert.equal(decisionGap(2, "Left the team", 5, false), "Change to read applies only to write access");
  });

  test("a reasoned selection of write grants is ready", () => {
    assert.equal(decisionGap(2, "Left the team", 5, true), null);
  });
});
