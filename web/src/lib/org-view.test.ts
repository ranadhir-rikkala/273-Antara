import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { frameView } from "./org-view.ts";

const PORT = { w: 1000, h: 500 };
const LIMITS = { pad: 40, floor: 0.75, ceil: 1 };
const card = (x: number, y: number) => ({ left: x, top: y, right: x + 248, bottom: y + 84 });
const onScreen = (view: { x: number; y: number; k: number }, box: ReturnType<typeof card>) =>
  view.x + box.left * view.k >= 0 &&
  view.x + box.right * view.k <= PORT.w &&
  view.y + box.top * view.k >= 0 &&
  view.y + box.bottom * view.k <= PORT.h;

describe("frameView keeps the chart readable and the root in sight", () => {
  test("a small chart is centred at full size", () => {
    assert.deepEqual(frameView({ width: 600, height: 200 }, PORT, LIMITS, []), { k: 1, x: 200, y: 150 });
  });

  test("a chart too big to read when fitted stops at the readable zoom instead of shrinking further", () => {
    const view = frameView({ width: 1200, height: 3000 }, PORT, LIMITS, [card(0, 1500)]);
    assert.equal(view.k, 0.75);
  });

  test("the root stays on screen when the chart is taller than the view", () => {
    const root = card(0, 1500);
    const view = frameView({ width: 1200, height: 3000 }, PORT, LIMITS, [root]);
    assert.ok(onScreen(view, root));
  });

  test("with the root and the viewer both asked for, the root wins when both cannot fit", () => {
    const root = card(0, 1500);
    const me = card(900, 0);
    const view = frameView({ width: 1200, height: 3000 }, PORT, LIMITS, [root, me]);
    assert.ok(onScreen(view, root));
  });

  test("with the root and the viewer close together, both are on screen", () => {
    const root = card(0, 300);
    const me = card(600, 100);
    const view = frameView({ width: 1200, height: 3000 }, PORT, LIMITS, [root, me]);
    assert.ok(onScreen(view, root) && onScreen(view, me));
  });

  test("a chart that fits at the readable zoom is fitted, not pinned to the floor", () => {
    const view = frameView({ width: 1100, height: 500 }, { w: 1200, h: 600 }, LIMITS, []);
    assert.equal(view.k, 1);
    const tight = frameView({ width: 1400, height: 500 }, { w: 1200, h: 600 }, LIMITS, []);
    assert.ok(tight.k < 1 && tight.k >= 0.75);
  });
});
