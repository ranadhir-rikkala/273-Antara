import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { requestCard } from "./surface.ts";

const message = (components: unknown[]) => [{ version: "1.0", createSurface: { surfaceId: "request-a1", catalogId: "basic", components } }];

const CARD = message([
  { id: "root", component: "Card", child: "body" },
  { id: "body", component: "Column", children: ["kind", "title", "status", "duration", "detail", "note", "expires"] },
  { id: "kind", component: "Text", text: "Access request", variant: "caption" },
  { id: "title", component: "Text", text: "Read access to corporate VPN", variant: "body" },
  { id: "status", component: "Text", text: "Waiting on Carol Smith", variant: "body" },
  { id: "duration", component: "Text", text: "For 7 days", variant: "caption", seconds: 604800 },
  { id: "detail", component: "Text", text: "Reason: vendor onboarding", variant: "caption" },
  { id: "note", component: "Text", text: "Approver's note: fine", variant: "caption" },
  { id: "expires", component: "Text", text: "Ends 2026-12-17, then removed automatically", variant: "caption" },
]);

describe("requestCard reads the harness's A2UI surface into the card's parts", () => {
  test("kind, title, status, duration and labelled facts come out in surface order", () => {
    assert.deepEqual(requestCard(CARD), {
      kind: "Access request",
      title: "Read access to corporate VPN",
      status: "Waiting on Carol Smith",
      seconds: 604800,
      facts: [
        { label: "Reason", text: "vendor onboarding" },
        { label: "Approver's note", text: "fine" },
        { label: null, text: "Ends 2026-12-17, then removed automatically" },
      ],
    });
  });

  test("a card without the optional lines has no duration and no facts", () => {
    const short = message([
      { id: "root", component: "Card", child: "body" },
      { id: "body", component: "Column", children: ["kind", "title", "status"] },
      { id: "kind", component: "Text", text: "Ticket", variant: "caption" },
      { id: "title", component: "Text", text: "Dock", variant: "body" },
      { id: "status", component: "Text", text: "Waiting on the service desk", variant: "body" },
    ]);
    assert.deepEqual(requestCard(short), { kind: "Ticket", title: "Dock", status: "Waiting on the service desk", seconds: null, facts: [] });
  });

  test("anything that is not a surface gives no card", () => {
    assert.equal(requestCard([]), null);
    assert.equal(requestCard(null), null);
    assert.equal(requestCard([{ version: "1.0" }]), null);
  });
});
