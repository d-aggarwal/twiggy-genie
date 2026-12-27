import { useEffect, useState } from "react";
import { appendOrderEvent, isTerminalOrderStatus } from "../orderStatusUi";

const STATUS_LABELS = {
  PLACED: "Order placed",
  ACCEPTED: "Restaurant accepted",
  PREPARING: "Preparing your order",
  OUT_FOR_DELIVERY: "Out for delivery",
  DELIVERED: "Delivered",
  CANCELLED: "Cancelled",
};
const STATUS_SEQUENCE = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];

function labelFor(status) {
  return STATUS_LABELS[status] || String(status || "Unknown").replaceAll("_", " ");
}

export default function OrderStatus({ orderId, initialStatus = "PLACED" }) {
  const [events, setEvents] = useState(() => initialStatus ? [{ id: `initial:${initialStatus}`, status: initialStatus }] : []);
  const [connectionError, setConnectionError] = useState("");

  useEffect(() => {
    if (!orderId || typeof EventSource === "undefined") {
      setConnectionError("Live order tracking is unavailable in this browser.");
      return undefined;
    }
    const source = new EventSource(`/api/orders/${encodeURIComponent(orderId)}/events`, { withCredentials: true });
    const onStatus = (message) => {
      try {
        const payload = JSON.parse(message.data);
        const event = { ...payload, id: message.lastEventId || undefined };
        setEvents((current) => appendOrderEvent(current, event));
        setConnectionError("");
        if (isTerminalOrderStatus(payload.status)) source.close();
      } catch {
        setConnectionError("Order tracking sent an invalid update.");
      }
    };
    const onError = () => setConnectionError("Live tracking is temporarily unavailable. We will keep trying.");
    source.addEventListener("order_status", onStatus);
    source.addEventListener("error", onError);
    return () => {
      source.removeEventListener("order_status", onStatus);
      source.removeEventListener("error", onError);
      source.close();
    };
  }, [orderId]);

  const currentStatus = events.at(-1)?.status || initialStatus || "UNKNOWN";
  const terminal = isTerminalOrderStatus(currentStatus);
  const timelineStatuses = currentStatus === "CANCELLED"
    ? [...STATUS_SEQUENCE.slice(0, Math.max(0, STATUS_SEQUENCE.indexOf(events.at(-2)?.status) + 1)), "CANCELLED"]
    : STATUS_SEQUENCE;
  const eventByStatus = new Map(events.map((event) => [event.status, event]));
  const currentIndex = timelineStatuses.indexOf(currentStatus);
  return <section className="order-status" aria-label={`Order ${orderId} status`}>
    <div className="panel-heading"><div><p className="eyebrow">ORDER TRACKING</p><h2>{labelFor(currentStatus)}</h2></div><code className="order-id">{orderId}</code></div>
    {connectionError && <p className="order-status-error" role="status">{connectionError}</p>}
    <ol className="order-timeline">
      {timelineStatuses.map((status, index) => {
        const event = eventByStatus.get(status);
        const state = index < currentIndex ? "completed" : index === currentIndex ? "current" : "pending";
        return <li key={status} className={state}>
        <span className="timeline-dot" aria-hidden="true" />
        <div><strong>{labelFor(status)}</strong>{event?.created_at && <time dateTime={event.created_at}>{new Date(event.created_at).toLocaleString()}</time>}</div>
      </li>;
      })}
    </ol>
    {terminal && <p className={`order-terminal ${currentStatus.toLowerCase()}`}>{currentStatus === "DELIVERED" ? "Your order has arrived." : "This order was cancelled."}</p>}
  </section>;
}
