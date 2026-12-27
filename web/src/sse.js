function parseEventBlock(block) {
  const lines = block.replace(/\r\n/g, "\n").replace(/\r/g, "\n").split("\n");
  let event = "message";
  const data = [];
  for (const line of lines) {
    if (line.startsWith("event:")) event = line.slice(6).trim() || "message";
    else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
  }
  if (!data.length) return null;
  const raw = data.join("\n");
  try { return { type: event, ...JSON.parse(raw) }; }
  catch { return { type: "parse_error", event, raw }; }
}

/** Parse an SSE response without assuming network chunks align to event frames. */
export async function* parseSSEStream(response) {
  if (!response.body?.getReader) throw new Error("The server returned an invalid streaming response.");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    while (true) {
      const { done, value } = await reader.read();
      buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
      buffer = buffer.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
      let separator;
      while ((separator = buffer.indexOf("\n\n")) !== -1) {
        const block = buffer.slice(0, separator);
        buffer = buffer.slice(separator + 2);
        const event = parseEventBlock(block);
        if (event) yield event;
      }
      if (done) break;
    }
    if (buffer.trim()) {
      const event = parseEventBlock(buffer);
      if (event) yield event;
    }
  } finally {
    reader.releaseLock();
  }
}

export function applyAssistantEvent(message, event) {
  if (event.type === "text") return { ...message, content: `${message.content}${event.content || ""}` };
  if (event.type === "tool_start") return { ...message, traces: [...message.traces, { id: `${Date.now()}-${Math.random()}`, call_id: event.call_id, name: event.name, arguments: event.arguments, status: "running" }] };
  if (event.type === "tool_end") return { ...message, traces: message.traces.map((trace) => trace.call_id === event.call_id ? { ...trace, name: event.name || trace.name, result: event.result, status: event.result?.is_error ? "failed" : "completed" } : trace) };
  if (event.type === "cart") return { ...message, cart: event.cart };
  if (event.type === "preview" || event.type === "confirmation_prompt") return { ...message, preview: event.preview };
  if (event.type === "error") return { ...message, error: event.error || "The assistant could not complete that request.", status: "failed", canRetry: message.traces.length === 0, retryBlocked: message.traces.length ? "Retry is unavailable because a tool had already started." : null };
  if (event.type === "parse_error") return { ...message, error: "The server sent an invalid chat event.", status: "failed" };
  if (event.type === "done") return { ...message, status: message.error ? "failed" : "complete" };
  return message;
}
