import { useEffect, useState } from "react";
import { isPreviewExpired, confirmOrderAction } from "../cartUi";

export default function PreviewCard({ preview, restaurantName, onConfirm, onCancel, now = Date.now() }) {
  const [clock, setClock] = useState(now);
  useEffect(() => {
    const timer = window.setInterval(() => setClock(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  const expired = isPreviewExpired(preview, Math.max(clock, now));
  const items = Array.isArray(preview?.items) ? preview.items : [];
  const warnings = Array.isArray(preview?.warnings) ? preview.warnings : [];
  const canConfirm = !expired && Boolean(confirmOrderAction(preview));
  return <section className={`preview-card ${expired ? "expired" : ""}`} aria-label="Order preview">
    <div className="panel-heading"><div><p className="eyebrow">ORDER PREVIEW</p><h2>Review before ordering</h2></div>{expired && <span className="expired-label">Expired</span>}</div>
    {restaurantName && <p className="preview-restaurant">{restaurantName}</p>}
    {items.length > 0 && <div className="preview-items">{items.map((item) => <div className="preview-item" key={item.dish_id}><span>{item.dish_name} × {item.quantity}</span><strong>₹{item.line_total}</strong></div>)}</div>}
    {preview?.total != null && <div className="preview-total"><span>Total</span><strong>₹{preview.total}</strong></div>}
    <dl className="preview-meta">
      {preview?.eta != null && <><dt>Delivery ETA</dt><dd>{preview.eta} min</dd></>}
      {preview?.address && <><dt>Deliver to</dt><dd>{preview.address}</dd></>}
      {preview?.expires_at && <><dt>Expires</dt><dd>{new Date(preview.expires_at).toLocaleString()}</dd></>}
    </dl>
    {warnings.length > 0 && <div className="preview-warnings"><strong>Warnings</strong><ul>{warnings.map((warning) => <li key={warning}>{String(warning).replaceAll("_", " ")}</li>)}</ul></div>}
    {preview?.requires_second_confirmation && <p className="second-confirmation">A second confirmation is required for this order total.</p>}
    {expired && <p className="expired-message">This preview has expired. Request a new preview before confirming.</p>}
    <div className="preview-actions"><button className="primary" disabled={!canConfirm} onClick={() => canConfirm && onConfirm(confirmOrderAction(preview))}>Confirm order</button><button className="ghost" onClick={onCancel}>Cancel</button></div>
  </section>;
}
