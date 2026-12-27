import { cartIsEmpty, cartLines } from "../cartUi";

const displayBudgetStatus = (status) => status ? status.replaceAll("_", " ") : null;

export default function CartPanel({ cart }) {
  const lines = cartLines(cart);
  return <aside className="cart-panel" aria-label="Current cart">
    <div className="panel-heading"><div><p className="eyebrow">YOUR CART</p><h2>Current order</h2></div>{cart?.restaurant_name && <span className="cart-restaurant">{cart.restaurant_name}</span>}</div>
    {cartIsEmpty(cart) ? <div className="empty-cart"><p>Your cart is empty.</p><small>Add a dish from the chat to get started.</small></div> : <>
      <div className="cart-lines">{lines.map((line) => <div className="cart-line" key={line.dish_id}>
        <div><strong>{line.dish_name}</strong><small>{line.quantity} × ₹{line.unit_price}</small></div><strong>₹{line.line_total}</strong>
      </div>)}</div>
      <div className="cart-total"><span>Subtotal</span><strong>₹{cart.subtotal}</strong></div>
      {cart.budget_status && <p className={`budget-status ${cart.budget_status}`}>{displayBudgetStatus(cart.budget_status)}</p>}
      {(cart.eta_minutes != null || cart.estimated_delivery_time != null) && <p className="cart-meta">Estimated delivery: {cart.eta_minutes ?? cart.estimated_delivery_time} min</p>}
    </>}
  </aside>;
}
