import ToolTrace from "./ToolTrace";

export default function Message({ message }) {
  if (message.role === "user") return <article className="message user-message"><div className="message-bubble">{message.content}</div></article>;
  return <article className="message assistant-message">
    <div className="message-author">Twiggy Genie</div>
    <div className="message-bubble">
      {message.content && <div className="message-content">{message.content}</div>}
      {message.status === "streaming" && !message.content && <div className="typing-indicator" aria-label="Twiggy Genie is thinking"><i /><i /><i /></div>}
      {message.traces?.length > 0 && <div className="traces">{message.traces.map((trace) => <ToolTrace key={trace.call_id || trace.id} trace={trace} />)}</div>}
      {message.cart && <details className="cart-event"><summary>Cart updated</summary><pre>{JSON.stringify(message.cart, null, 2)}</pre></details>}
      {message.preview && <div className="preview-event"><strong>Confirmation needed</strong><pre>{JSON.stringify(message.preview, null, 2)}</pre></div>}
      {message.error && <div className="chat-error"><p>{message.error}</p>{message.canRetry && <button className="secondary small" onClick={message.onRetry}>Retry</button>}{!message.canRetry && message.retryBlocked && <small>{message.retryBlocked}</small>}</div>}
    </div>
  </article>;
}
