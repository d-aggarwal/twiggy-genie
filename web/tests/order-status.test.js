import assert from "node:assert/strict";
import test from "node:test";
import { appendOrderEvent, isTerminalOrderStatus } from "../src/orderStatusUi.js";

test("order timeline appends streamed events and ignores duplicate event ids", () => {
  let events = [];
  events = appendOrderEvent(events, { id: "1", status: "PLACED", created_at: "2026-01-01T12:00:00Z" });
  events = appendOrderEvent(events, { id: "2", status: "ACCEPTED", created_at: "2026-01-01T12:01:00Z" });
  events = appendOrderEvent(events, { id: "2", status: "ACCEPTED", created_at: "2026-01-01T12:01:00Z" });

  assert.deepEqual(events.map((event) => event.status), ["PLACED", "ACCEPTED"]);
  assert.equal(events.at(-1).status, "ACCEPTED");
});

test("delivered and cancelled events are terminal and can close tracking", () => {
  assert.equal(isTerminalOrderStatus("DELIVERED"), true);
  assert.equal(isTerminalOrderStatus("CANCELLED"), true);
  assert.equal(isTerminalOrderStatus("PREPARING"), false);
});
