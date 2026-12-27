import { useEffect, useRef, useState } from "react";
import CartPanel from "../components/CartPanel";
import Message from "../components/Message";
import PreviewCard from "../components/PreviewCard";
import OrderStatus from "../components/OrderStatus";
import { confirmOrderAction } from "../cartUi";
import { applyAssistantEvent, parseSSEStream } from "../sse";

const newId = () => `${Date.now()}-${Math.random().toString(36).slice(2)}`;

async function responseError(response) {
  let detail = "Unable to send your message.";
  try { const payload = await response.json(); detail = payload?.error?.next_step || payload?.error?.message || payload?.detail || detail; } catch { /* non-JSON response */ }
  if (response.status === 401) return "Your session has expired. Please log in again.";
  return detail;
}

function updateMessage(setMessages, id, update) {
  setMessages((current) => current.map((message) => message.id === id ? update(message) : message));
}

function orderIdFromToolResult(result) {
  const structured = result?.structured_content;
  return structured?.order_id || structured?.order?.order_id || result?.order_id || null;
}

export default function Chat({ user, onBackProfile, onAuthExpired }) {
  const [messages, setMessages] = useState([]);
  const [draft, setDraft] = useState("");
  const [conversationId, setConversationId] = useState(null);
  const [cart, setCart] = useState(null);
  const [preview, setPreview] = useState(null);
  const [orderIds, setOrderIds] = useState([]);
  const [sending, setSending] = useState(false);
  const [requestError, setRequestError] = useState("");
  const bottomRef = useRef(null);
  const controllerRef = useRef(null);
  const mountedRef = useRef(true);

  useEffect(() => {
    // React StrictMode re-runs effects in development. Reset the guard during
    // setup so the simulated cleanup cannot permanently mark the page unmounted.
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      controllerRef.current?.abort();
    };
  }, []);
  useEffect(() => { bottomRef.current?.scrollIntoView({ behavior: "smooth" }); }, [messages, sending]);

  const sendTurn = async (text, existingAssistantId = null, action = null) => {
    const messageText = text.trim();
    if ((!messageText && !action) || sending) return;
    setRequestError("");
    const assistantId = existingAssistantId || newId();
    if (existingAssistantId) updateMessage(setMessages, assistantId, (message) => ({ ...message, content: "", traces: [], error: null, canRetry: false, retryBlocked: null, status: "streaming" }));
    else setMessages((current) => [...current, { id: newId(), role: "user", content: messageText || "Confirm order" }, { id: assistantId, role: "assistant", content: "", traces: [], status: "streaming" }]);
    setSending(true);
    const controller = new AbortController();
    controllerRef.current = controller;
    let receivedDone = false;
    try {
      const requestBody = action
        ? { action, conversation_id: conversationId }
        : { message: messageText, conversation_id: conversationId };
      const response = await fetch("/api/chat", { method: "POST", credentials: "include", signal: controller.signal, headers: { "Content-Type": "application/json", Accept: "text/event-stream" }, body: JSON.stringify(requestBody) });
      if (!response.ok) {
        const error = await responseError(response);
        if (response.status === 401) onAuthExpired();
        throw new Error(error);
      }
      for await (const event of parseSSEStream(response)) {
        if (!mountedRef.current) return;
        if (event.type === "conversation") setConversationId(event.conversation_id || null);
        else if (event.type === "cart") { setCart(event.cart || null); updateMessage(setMessages, assistantId, (message) => applyAssistantEvent(message, event)); }
        else if (event.type === "preview" || event.type === "confirmation_prompt") {
          const incoming = event.preview || {};
          setPreview((current) => Object.prototype.hasOwnProperty.call(incoming, "items") ? { ...incoming } : { ...(current || {}), ...incoming });
          updateMessage(setMessages, assistantId, (message) => applyAssistantEvent(message, event));
        }
        else if (event.type === "tool_end") {
          if (event.name === "place_order" && String(event.result?.structured_content?.status || "").toLowerCase() === "placed") {
            setPreview(null);
            const orderId = orderIdFromToolResult(event.result);
            if (orderId) setOrderIds((current) => current.includes(orderId) ? current : [...current, orderId]);
          }
          updateMessage(setMessages, assistantId, (message) => applyAssistantEvent(message, event));
        }
        else if (["text", "tool_start", "error", "parse_error"].includes(event.type)) updateMessage(setMessages, assistantId, (message) => applyAssistantEvent(message, event));
        else if (event.type === "done") { receivedDone = true; updateMessage(setMessages, assistantId, (message) => applyAssistantEvent(message, event)); setSending(false); break; }
      }
      if (!receivedDone) updateMessage(setMessages, assistantId, (message) => ({ ...message, status: "failed", error: "The chat stream ended before the response was complete.", canRetry: message.traces.length === 0, retryBlocked: message.traces.length ? "Retry is unavailable because a tool had already started." : null }));
    } catch (error) {
      if (error.name === "AbortError" || !mountedRef.current) return;
      updateMessage(setMessages, assistantId, (message) => ({ ...message, status: "failed", error: error.message || "The connection was interrupted.", canRetry: message.traces.length === 0, retryBlocked: message.traces.length ? "Retry is unavailable because a tool had already started." : null }));
    } finally {
      if (mountedRef.current) setSending(false);
      controllerRef.current = null;
    }
  };

  const submit = (event) => { event.preventDefault(); const text = draft.trim(); if (!text || sending) return; setDraft(""); sendTurn(text); };
  const retry = (message) => { const userMessage = messages[messages.findIndex((item) => item.id === message.id) - 1]; if (userMessage?.role === "user" && message.canRetry) sendTurn(userMessage.content, message.id); };
  const confirmOrder = (action) => { const safeAction = action || confirmOrderAction(preview); if (safeAction) sendTurn("Confirm order", null, safeAction); };

  return <main className="chat-layout">
    <section className="chat-shell">
      <header className="chat-header"><div><p className="eyebrow">TWIGGY GENIE</p><h1>Food concierge</h1><p className="muted">Signed in as {user.email}</p></div><button className="ghost" onClick={onBackProfile}>Profile</button></header>
      <section className="chat-panel" aria-live="polite">
        {messages.length === 0 && <div className="empty-chat"><h2>What are you craving?</h2><p>Ask me to find restaurants, browse a menu, build your cart, or track an order.</p><div className="suggestions"><button onClick={() => setDraft("Find vegetarian restaurants near me")}>Find vegetarian food</button><button onClick={() => setDraft("Show my cart")}>Show my cart</button></div></div>}
        {messages.map((message) => <Message key={message.id} message={message.role === "assistant" ? { ...message, onRetry: () => retry(message) } : message} />)}
        <div ref={bottomRef} />
      </section>
      {requestError && <p className="error">{requestError}</p>}
      <form className="chat-composer" onSubmit={submit}><textarea rows="2" value={draft} disabled={sending} placeholder="Ask Twiggy Genie anything about your next meal…" onChange={(event) => setDraft(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); submit(event); } }} /><button className="primary" disabled={sending || !draft.trim()}>{sending ? "Thinking…" : "Send"}</button></form>
      {sending && <p className="chat-loading" role="status">Twiggy Genie is working…</p>}
    </section>
    <aside className="chat-sidebar"><CartPanel cart={cart} />{preview && <PreviewCard preview={preview} restaurantName={preview.restaurant_name || cart?.restaurant_name} onConfirm={confirmOrder} onCancel={() => setPreview(null)} />}{orderIds.map((orderId) => <OrderStatus key={orderId} orderId={orderId} />)}</aside>
  </main>;
}
