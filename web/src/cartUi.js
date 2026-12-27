export function cartLines(cart) {
  if (!cart) return [];
  return Array.isArray(cart.lines) ? cart.lines : Array.isArray(cart.items) ? cart.items : [];
}

export function cartIsEmpty(cart) {
  return cartLines(cart).length === 0;
}

export function isPreviewExpired(preview, now = Date.now()) {
  if (!preview?.confirmation_id || !preview?.expires_at) return true;
  const expiry = Date.parse(preview.expires_at);
  return !Number.isFinite(expiry) || expiry <= now;
}

export function confirmOrderAction(preview) {
  if (isPreviewExpired(preview)) return null;
  return { type: "confirm_order", confirmation_id: preview.confirmation_id };
}
