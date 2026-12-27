import test from "node:test";
import assert from "node:assert/strict";
import { applyAssistantEvent, parseSSEStream } from "../src/sse.js";

function responseFromChunks(chunks) {
  const stream = new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(new TextEncoder().encode(chunk));
      controller.close();
    },
  });
  return { body: stream };
}

test("parses split CRLF events and multiple events in one chunk", async () => {
  const response = responseFromChunks([
    "event: conversation\r\ndata: {\"conversation_id\":\"abc\"}\r\n\r\n",
    "event: te",
    "xt\ndata: {\"content\":\"Hello\"}\n\n" +
      "event: done\ndata: {}\n\n",
  ]);
  const events = [];
  for await (const event of parseSSEStream(response)) events.push(event);
  assert.deepEqual(events, [
    { type: "conversation", conversation_id: "abc" },
    { type: "text", content: "Hello" },
    { type: "done" },
  ]);
});

test("flushes a final event without a trailing blank line", async () => {
  const events = [];
  for await (const event of parseSSEStream(responseFromChunks(["event: text\ndata: {\"content\":\"final\"}"]))) events.push(event);
  assert.deepEqual(events, [{ type: "text", content: "final" }]);
});

test("completes the assistant after the observed conversation/tool/text/done sequence", async () => {
  let assistant = { role: "assistant", content: "", traces: [], status: "streaming" };
  let sending = true;
  const wireEvents = [
    'event: conversation\ndata: {"type":"conversation","conversation_id":"conversation-1"}\n\n',
    'event: tool_start\ndata: {"type":"tool_start","name":"search_restaurants","call_id":"call-1","arguments":{"query":"vegetarian"}}\n\n',
    'event: tool_end\ndata: {"type":"tool_end","name":"search_restaurants","call_id":"call-1","result":{"content":"ok","structured_content":{"total_matches":4},"is_error":false}}\n\n',
    'event: text\ndata: {"type":"text","content":"I found four options for you."}\n\n',
    'event: done\ndata: {"type":"done"}\n\n',
  ];
  const events = [];
  for await (const event of parseSSEStream(responseFromChunks(wireEvents))) events.push(event);
  for (const event of events) {
    if (event.type === "done") {
      assistant = applyAssistantEvent(assistant, event);
      sending = false;
    } else if (event.type !== "conversation") {
      assistant = applyAssistantEvent(assistant, event);
    }
  }
  assert.equal(assistant.status, "complete");
  assert.equal(assistant.content, "I found four options for you.");
  assert.equal(assistant.traces[0].status, "completed");
  assert.equal(sending, false);
});
