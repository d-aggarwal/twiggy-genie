import { useState } from "react";
import { login, signup } from "../api";

const initial = { email: "", password: "", delivery_address: "" };

export default function Login({ onAuthenticated }) {
  const [mode, setMode] = useState("login");
  const [form, setForm] = useState(initial);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const submit = async (event) => {
    event.preventDefault();
    setError("");
    if (form.password.length < 8) return setError("Password must be at least 8 characters.");
    if (mode === "signup" && !form.delivery_address.trim()) return setError("Delivery address is required to create an account.");
    setLoading(true);
    try {
      const auth = mode === "signup"
        ? await signup({ email: form.email, password: form.password, delivery_address: form.delivery_address })
        : await login({ email: form.email, password: form.password });
      onAuthenticated(auth);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  return <main className="auth-shell">
    <section className="auth-card">
      <p className="eyebrow">TWIGGY GENIE</p>
      <h1>{mode === "login" ? "Welcome back" : "Create your account"}</h1>
      <p className="muted">Personalized food discovery that respects your preferences.</p>
      <div className="tabs" role="tablist">
        <button className={mode === "login" ? "active" : ""} onClick={() => { setMode("login"); setError(""); }} type="button">Log in</button>
        <button className={mode === "signup" ? "active" : ""} onClick={() => { setMode("signup"); setError(""); }} type="button">Sign up</button>
      </div>
      <form onSubmit={submit}>
        <label>Email<input type="email" required autoComplete="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} /></label>
        <label>Password<input type="password" required minLength="8" autoComplete={mode === "login" ? "current-password" : "new-password"} value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} /></label>
        {mode === "signup" && <label>Delivery address<input required value={form.delivery_address} onChange={(e) => setForm({ ...form, delivery_address: e.target.value })} /></label>}
        {error && <p className="error" role="alert">{error}</p>}
        <button className="primary" disabled={loading}>{loading ? "Please wait…" : mode === "login" ? "Log in" : "Create account"}</button>
      </form>
    </section>
  </main>;
}
