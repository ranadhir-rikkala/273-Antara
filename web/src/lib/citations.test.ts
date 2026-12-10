import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { citeMark, linkCitations } from "./citations.ts";

describe("citation markers in an answer", () => {
  test("each [n] with a source becomes a link to that source", () => {
    assert.equal(linkCitations("Use the portal [1]. Enrol in MFA [2].", 2), "Use the portal [\\[1\\]](#cite-1). Enrol in MFA [\\[2\\]](#cite-2).");
  });

  test("markers without a source, links and code are left alone", () => {
    assert.equal(linkCitations("See [3] and [docs](https://x) and [1](#a).", 2), "See [3] and [docs](https://x) and [1](#a).");
    assert.equal(linkCitations("Run `a[1]` then [1]", 1), "Run `a[1]` then [\\[1\\]](#cite-1)");
    assert.equal(linkCitations("No sources [1]", 0), "No sources [1]");
  });

  test("adjacent markers each become a link", () => {
    assert.equal(linkCitations("Both [1][2]", 2), "Both [\\[1\\]](#cite-1)[\\[2\\]](#cite-2)");
  });

  test("a cite link names its marker, other links do not", () => {
    assert.equal(citeMark("#cite-2"), 2);
    assert.equal(citeMark("https://example.com"), null);
    assert.equal(citeMark(undefined), null);
  });
});
