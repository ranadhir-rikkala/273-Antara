import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { ago, difference, elapsed, format, level, parts, periodHeads, relative, remaining, risk, tidyText, DASH, MINUS } from "./numerals.ts";

describe("parts splits a figure from its unit so the unit can sit in a muted tone", () => {
  test("counts stay whole below ten thousand and go compact above", () => {
    assert.deepEqual(parts(1234.4, "count"), { sign: "", prefix: "", value: "1,234", unit: "" });
    assert.deepEqual(parts(12_400, "count"), { sign: "", prefix: "", value: "12.4K", unit: "" });
    assert.deepEqual(parts(-3, "count"), { sign: MINUS, prefix: "", value: "3", unit: "" });
  });

  test("money carries the currency as a prefix and keeps cents only for small uneven sums", () => {
    assert.deepEqual(parts(1240, "money"), { sign: "", prefix: "$", value: "1,240", unit: "" });
    assert.deepEqual(parts(48_200, "money"), { sign: "", prefix: "$", value: "48.2K", unit: "" });
    assert.deepEqual(parts(4.5, "money"), { sign: "", prefix: "$", value: "4.50", unit: "" });
    assert.deepEqual(parts(65, "money"), { sign: "", prefix: "$", value: "65", unit: "" });
    assert.equal(format(-1240, "money"), `${MINUS}$1,240`);
  });

  test("durations pick the unit a person would say", () => {
    assert.equal(format(42, "duration"), "42 s");
    assert.equal(format(600, "duration"), "10 min");
    assert.equal(format(3 * 3600, "duration"), "3 h");
    assert.equal(format(2.5 * 3600, "duration"), "2.5 h");
    assert.equal(format(20.4 * 3600, "duration"), "20 h");
    assert.equal(format(3 * 86400, "duration"), "3 d");
    assert.equal(format(2.5 * 86400, "duration"), "2.5 d");
    assert.equal(format(12.6 * 86400, "duration"), "13 d");
    assert.deepEqual(parts(600, "duration"), { sign: "", prefix: "", value: "10", unit: "min" });
  });

  test("shares are ratios shown as whole percents, never rounding a small share down to nothing", () => {
    assert.equal(format(0.843, "percent"), "84%");
    assert.equal(format(0, "percent"), "0%");
    assert.equal(format(0.004, "percent"), "<1%");
    assert.deepEqual(parts(0.5, "percent"), { sign: "", prefix: "", value: "50", unit: "%" });
  });

  test("latency is in milliseconds until it reaches a second", () => {
    assert.equal(format(12.4, "latency"), "12 ms");
    assert.equal(format(1500, "latency"), "1.5 s");
    assert.deepEqual(parts(12.4, "latency"), { sign: "", prefix: "", value: "12", unit: "ms" });
  });

  test("hours, decimals and factors", () => {
    assert.equal(format(12.34, "hours"), "12.3 h");
    assert.equal(format(1500, "hours"), "1,500 h");
    assert.equal(format(2.25, "decimal"), "2.3");
    assert.equal(format(2.5, "factor"), "2.5×");
  });

  test("a missing figure is a dash, not a zero", () => {
    assert.equal(parts(null, "count"), null);
    assert.equal(format(undefined, "money"), "–");
    assert.equal(format(Number.NaN, "percent"), "–");
  });
});

describe("difference says which way a measure moved and whether that is good", () => {
  test("a share moves in points", () => {
    assert.deepEqual(difference(0.4, 0.55, "percent", "up"), { trend: "up", tone: "good", text: "+15 pts", verdict: "better" });
    assert.deepEqual(difference(0.55, 0.4, "percent", "up"), { trend: "down", tone: "bad", text: `${MINUS}15 pts`, verdict: "worse" });
  });

  test("counts move by their difference, and fewer is better when the count is a problem", () => {
    assert.deepEqual(difference(9, 3, "count", "down"), { trend: "down", tone: "good", text: `${MINUS}6`, verdict: "better" });
    assert.deepEqual(difference(3, 3, "count", "down"), { trend: "flat", tone: "neutral", text: "±0", verdict: "no change" });
  });

  test("durations speak in faster and slower, as a factor once the change is large", () => {
    assert.deepEqual(difference(7200, 600, "duration", "down"), { trend: "down", tone: "good", text: "12× faster", verdict: "better" });
    assert.deepEqual(difference(600, 900, "duration", "down"), { trend: "up", tone: "bad", text: "50% slower", verdict: "worse" });
  });

  test("money and hours speak in more and less", () => {
    assert.deepEqual(difference(100, 130, "money", "up"), { trend: "up", tone: "good", text: "30% more", verdict: "better" });
    assert.deepEqual(difference(0, 5, "hours", "up"), { trend: "up", tone: "good", text: "new", verdict: "better" });
    assert.equal(difference(0, 0, "hours", "up"), null);
  });

  test("a measure with no better direction is never coloured", () => {
    assert.deepEqual(difference(10, 20, "count", "neither"), { trend: "up", tone: "neutral", text: "+10", verdict: "changed" });
  });

  test("nothing to compare means no change to show", () => {
    assert.equal(difference(null, 3, "count", "up"), null);
  });
});

describe("relative turns a period-over-period ratio into a signed percent", () => {
  test("growth and decline", () => {
    assert.deepEqual(relative(0.12, "up"), { trend: "up", tone: "good", text: "+12%", verdict: "better" });
    assert.deepEqual(relative(-0.3, "down"), { trend: "down", tone: "good", text: `${MINUS}30%`, verdict: "better" });
    assert.deepEqual(relative(0.001, "up"), { trend: "flat", tone: "neutral", text: "±0%", verdict: "no change" });
    assert.equal(relative(null, "up"), null);
  });
});

describe("level grades a figure against its thresholds", () => {
  test("problems: zero is fine, then a warning, then bad", () => {
    assert.equal(level(0, { warn: 1, bad: 5 }), "good");
    assert.equal(level(2, { warn: 1, bad: 5 }), "warn");
    assert.equal(level(5, { warn: 1, bad: 5 }), "bad");
  });

  test("goals: higher is better", () => {
    assert.equal(level(0.95, { warn: 0.9, bad: 0.75, better: "up" }), "good");
    assert.equal(level(0.8, { warn: 0.9, bad: 0.75, better: "up" }), "warn");
    assert.equal(level(0.5, { warn: 0.9, bad: 0.75, better: "up" }), "bad");
  });

  test("nothing measured is neutral", () => {
    assert.equal(level(null, { warn: 1, bad: 5 }), "neutral");
  });
});

describe("risk and time remaining", () => {
  test("risk levels rank and tone in order", () => {
    assert.deepEqual(risk("high"), { tone: "bad", label: "High risk", rank: 3 });
    assert.deepEqual(risk("medium"), { tone: "warn", label: "Medium risk", rank: 2 });
    assert.deepEqual(risk("low"), { tone: "good", label: "Low risk", rank: 1 });
    assert.deepEqual(risk(null), { tone: "neutral", label: "Risk not set", rank: 0 });
  });

  test("remaining time is on track, due soon or past its limit", () => {
    assert.deepEqual(remaining(-60), { state: "breached", tone: "bad", label: "Past due" });
    assert.deepEqual(remaining(1800), { state: "soon", tone: "warn", label: "Due soon" });
    assert.deepEqual(remaining(3 * 3600), { state: "on-track", tone: "good", label: "On track" });
    assert.deepEqual(remaining(3 * 3600, 4 * 3600), { state: "soon", tone: "warn", label: "Due soon" });
    assert.deepEqual(remaining(null), { state: "none", tone: "neutral", label: "No deadline" });
  });
});

describe("relative time uses one scale everywhere", () => {
  const now = Date.parse("2026-12-10T12:00:00Z");
  const before = (seconds: number) => new Date(now - seconds * 1000).toISOString();

  test("past moments read as a spoken duration followed by ago", () => {
    assert.equal(ago(before(10), now), "just now");
    assert.equal(ago(before(600), now), "10 min ago");
    assert.equal(ago(before(5 * 3600), now), "5 h ago");
    assert.equal(ago(before(569 * 3600), now), "24 d ago");
    assert.equal(ago(before(2.4 * 86400), now), "2.4 d ago");
  });

  test("future moments and bad dates do not pretend to be in the past", () => {
    assert.equal(ago(before(-600), now), "in 10 min");
    assert.equal(ago("not a date", now), DASH);
  });

  test("elapsed time has the same units without the word ago", () => {
    assert.equal(elapsed(before(30), now), "30 s");
    assert.equal(elapsed(before(569 * 3600), now), "24 d");
    assert.equal(elapsed(before(-60), now), "0 s");
  });
});

describe("changes from a near-zero base stay readable", () => {
  test("growth from almost nothing reads as new instead of a huge multiple", () => {
    assert.equal(difference(0.5, 120, "hours", "up")?.text, "new");
    assert.equal(difference(2, 30, "hours", "up")?.text, "15× more");
  });

  test("huge drops are capped at more than a hundred times", () => {
    assert.equal(difference(79_200, 15, "duration", "down")?.text, ">100× faster");
    assert.equal(difference(3600, 60, "duration", "down")?.text, "60× faster");
  });

  test("a relative change of more than ten times reads as new", () => {
    assert.deepEqual(relative(86.94, "neither"), { trend: "up", tone: "neutral", text: "new", verdict: "changed" });
    assert.equal(relative(4.2, "up")?.text, "+420%");
  });

  test("a big rise from a real baseline reads as a multiple, not as new", () => {
    assert.equal(relative(1959 / 128 - 1, "neither", 128)?.text, "15× more");
    assert.equal(relative(86.94, "neither", 0.4)?.text, "new");
    assert.equal(relative(0.3, "neither", 128)?.text, "+30%");
  });
});

describe("tidyText rounds the long decimals monitoring writes into prose", () => {
  test("seconds, milliseconds and bare numbers go through the shared formatter", () => {
    assert.equal(tidyText("p95 model calls take 28.999999999999996 s"), "p95 model calls take 29 s");
    assert.equal(tidyText("took 1234.5678 ms"), "took 1.2 s");
    assert.equal(tidyText("ratio 0.33333333 now"), "ratio 0.3 now");
    assert.equal(tidyText("p95 model calls take 24 s"), "p95 model calls take 24 s");
  });
});

describe("a before and after table names its two periods by how long they really are", () => {
  const span = (start: string, days: number) => ({ start, end: new Date(Date.parse(start) + days * 86400000).toISOString() });

  test("one week each reads as the first week and the last 7 days", () => {
    assert.deepEqual(periodHeads(span("2026-11-10T00:00:00Z", 7), span("2026-12-03T00:00:00Z", 7)), ["First week", "Last 7 days"]);
  });

  test("two weeks each reads as the first 2 weeks and the last 14 days", () => {
    assert.deepEqual(periodHeads(span("2026-09-10T00:00:00Z", 14), span("2026-11-26T00:00:00Z", 14)), ["First 2 weeks", "Last 14 days"]);
  });

  test("a span that is not whole weeks is counted in days", () => {
    assert.deepEqual(periodHeads(span("2026-11-10T00:00:00Z", 3), span("2026-12-09T00:00:00Z", 1)), ["First 3 days", "Last day"]);
  });
});
