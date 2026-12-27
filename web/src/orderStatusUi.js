export const TERMINAL_ORDER_STATUSES = new Set(["DELIVERED", "CANCELLED"]);

export function isTerminalOrderStatus(status) {
  return TERMINAL_ORDER_STATUSES.has(String(status || "").toUpperCase());
}

export function orderEventKey(event) {
  return event?.id || `${event?.status || "unknown"}:${event?.created_at || "unknown"}`;
}

export function appendOrderEvent(events, event) {
  if (!event?.status) return events;
  const key = orderEventKey(event);
  if (events.some((item) => orderEventKey(item) === key)) return events;
  return [...events, { ...event, id: key }];
}
