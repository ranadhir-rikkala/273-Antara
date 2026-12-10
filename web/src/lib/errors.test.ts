import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { failureText } from "./errors.ts";

describe("failureText", () => {
  test("uses the server's detail when it is text", () => {
    assert.equal(failureText(409, "Already approved"), "Already approved");
  });

  test("falls back to a status message when the detail is empty", () => {
    assert.equal(failureText(500, ""), "The server had a problem (500). Try again.");
    assert.equal(failureText(502, undefined), "The server had a problem (502). Try again.");
  });

  test("never shows an object as text", () => {
    assert.equal(failureText(422, [{ msg: "field required" }]), "That request wasn't accepted (422). Check it and try again.");
  });

  test("names the kind of failure for common statuses", () => {
    assert.equal(failureText(403, null), "You don't have permission to do that (403).");
    assert.equal(failureText(404, "  "), "That item was not found (404). It may have been removed.");
    assert.equal(failureText(429, ""), "Too many requests right now (429)");
    assert.equal(failureText(418, ""), "That didn't work (418). Try again.");
  });
});
