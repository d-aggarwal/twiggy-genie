const getStructured = (trace) => trace.result?.structured_content;

function valueText(value) {
  if (value === null || value === undefined || value === "") return "";
  return String(value);
}

export function toolSummary(trace) {
  const { name, arguments: args = {}, result } = trace;
  const structured = getStructured(trace);
  if (trace.status === "running") {
    if (name === "search_restaurants") {
      const target = args.city || args.query || args.cuisine;
      return target ? `Searching restaurants in ${valueText(target)}` : "Searching restaurants";
    }
    if (name === "get_menu") return "Loading the restaurant menu";
    if (name === "add_to_cart") return "Updating your cart";
    if (name === "view_cart") return "Checking your cart";
    if (name === "preview_order") return "Preparing your order preview";
    if (name === "place_order") return "Placing your order";
    if (name === "track_order") return "Checking your order status";
    if (name === "cancel_order") return "Cancelling your order";
    return `Running ${name || "tool"}`;
  }
  if (trace.status === "failed" || result?.is_error) return `${name || "Tool"} failed`;
  if (name === "search_restaurants" && typeof structured?.total_matches === "number") return `Found ${structured.total_matches} matching restaurants`;
  if (name === "get_menu" && Array.isArray(structured?.dishes)) return `Found ${structured.dishes.length} dishes`;
  if (name === "add_to_cart") return "Cart updated";
  if (name === "view_cart") return "Cart loaded";
  if (name === "preview_order") return "Order preview ready";
  if (name === "place_order") return structured?.status === "placed" ? "Order placed" : "Order placement needs confirmation";
  if (name === "track_order") return structured?.status ? `Order status: ${structured.status}` : "Order status loaded";
  if (name === "cancel_order") return "Order cancellation completed";
  return `${name || "Tool"} completed`;
}

export default function ToolTrace({ trace }) {
  const failed = trace.status === "failed" || trace.result?.is_error;
  return <details className={`tool-trace ${trace.status} ${failed ? "failed" : ""}`}>
    <summary><span className="trace-status" aria-hidden="true">{trace.status === "running" ? "◌" : failed ? "!" : "✓"}</span><span>{toolSummary(trace)}</span><span className="trace-state">{trace.status}</span></summary>
    <div className="trace-details">
      <p className="trace-label">Arguments</p><pre>{JSON.stringify(trace.arguments || {}, null, 2)}</pre>
      {trace.result !== undefined && <><p className="trace-label">Result</p><pre>{JSON.stringify(trace.result, null, 2)}</pre></>}
    </div>
  </details>;
}
