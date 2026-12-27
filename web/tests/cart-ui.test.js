import test from "node:test";
import assert from "node:assert/strict";
import { cartIsEmpty, cartLines, confirmOrderAction, isPreviewExpired } from "../src/cartUi.js";

const cart = {
  restaurant_name: "Test Kitchen",
  lines: [{ dish_id: "dish-1", dish_name: "Paneer Chilli", quantity: 2, unit_price: 300, line_total: 600 }],
  subtotal: 600,
  budget_status: "within_budget",
  eta_minutes: 28,
};

test("cart helpers update from a cart event and handle empty carts", () => {
  assert.equal(cartIsEmpty(null), true);
  assert.equal(cartIsEmpty({ lines: [] }), true);
  assert.equal(cartIsEmpty(cart), false);
  assert.equal(cartLines(cart)[0].dish_name, "Paneer Chilli");
});

test("preview helpers reject expired previews and produce structured confirmation actions", () => {
  const preview = {
    restaurant_name: "Test Kitchen",
    items: [{ dish_name: "Paneer Chilli", quantity: 1, unit_price: 300, line_total: 300 }],
    total: 300,
    eta: 28,
    address: "Test address",
    warnings: [],
    confirmation_id: "confirmation-1",
    expires_at: "2030-01-01T00:00:00Z",
  };
  assert.equal(isPreviewExpired(preview, Date.parse("2029-12-31T23:59:00Z")), false);
  assert.deepEqual(confirmOrderAction(preview), { type: "confirm_order", confirmation_id: "confirmation-1" });
  assert.equal(confirmOrderAction({ ...preview, expires_at: "2020-01-01T00:00:00Z" }), null);
  assert.notEqual(JSON.stringify(confirmOrderAction(preview)), JSON.stringify("yes"));
  const second = { ...preview, confirmation_id: "confirmation-2", requires_second_confirmation: true };
  assert.deepEqual(confirmOrderAction(second), { type: "confirm_order", confirmation_id: "confirmation-2" });
});
