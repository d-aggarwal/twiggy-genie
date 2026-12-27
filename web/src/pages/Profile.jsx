import { useEffect, useState } from "react";
import { getProfile, logout, updateProfile } from "../api";

const cities = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const diets = [["veg", "Vegetarian"], ["jain", "Jain"], ["eggetarian", "Eggetarian"], ["nonveg", "Non-vegetarian"]];
const allergens = [["dairy", "Dairy"], ["egg", "Egg"], ["gluten", "Gluten"], ["peanut", "Peanut"], ["peanuts", "Peanuts"], ["shellfish", "Shellfish"], ["soy", "Soy"], ["tree_nut", "Tree nut"]];

export default function Profile({ user, token, onOpenChat, onLogout }) {
  const [profile, setProfile] = useState({ city: "", diet: "", allergens: [], budget: "" });
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const [copied, setCopied] = useState(false);

  useEffect(() => { getProfile().then((data) => setProfile({ city: data.city || "", diet: data.diet || "", allergens: data.allergens || [], budget: data.budget ?? "" })).catch((err) => setError(err.message)).finally(() => setLoading(false)); }, []);

  const save = async (event) => {
    event.preventDefault(); setError(""); setSaved(false); setSaving(true);
    try { await updateProfile({ city: profile.city || null, diet: profile.diet || null, allergens: profile.allergens, budget: profile.budget === "" ? null : Number(profile.budget) }); setSaved(true); }
    catch (err) { setError(err.message); } finally { setSaving(false); }
  };

  const toggleAllergen = (value) => setProfile((current) => ({ ...current, allergens: current.allergens.includes(value) ? current.allergens.filter((item) => item !== value) : [...current.allergens, value] }));
  const copyToken = async () => { await navigator.clipboard.writeText(token); setCopied(true); };

  if (loading) return <main className="page-shell"><p>Loading your profile…</p></main>;
  return <main className="page-shell">
    <header className="topbar"><div><p className="eyebrow">TWIGGY GENIE</p><h1>Your food profile</h1></div><div className="header-actions"><button className="secondary" onClick={onOpenChat}>Open chat</button><button className="ghost" onClick={async () => { await logout(); onLogout(); }}>Log out</button></div></header>
    <p className="muted">Signed in as {user.email}</p>
    {token && <section className="token-card"><h2>Your MCP token</h2><p>Copy this newly issued bearer token now. For your security, it is shown only once and is not saved by the frontend.</p><div className="token-row"><code>{token}</code><button className="secondary" onClick={copyToken}>{copied ? "Copied" : "Copy token"}</button></div></section>}
    <section className="profile-card"><form onSubmit={save}>
      <label>City<select value={profile.city} onChange={(e) => setProfile({ ...profile, city: e.target.value })}><option value="">Choose a city</option>{cities.map((city) => <option key={city}>{city}</option>)}</select></label>
      <fieldset><legend>Diet</legend><div className="choice-grid">{diets.map(([value, label]) => <label className="choice" key={value}><input type="radio" name="diet" value={value} checked={profile.diet === value} onChange={() => setProfile({ ...profile, diet: value })} />{label}</label>)}</div></fieldset>
      <fieldset><legend>Allergens</legend><div className="choice-grid">{allergens.map(([value, label]) => <label className="choice" key={value}><input type="checkbox" checked={profile.allergens.includes(value)} onChange={() => toggleAllergen(value)} />{label}</label>)}</div></fieldset>
      <label>Default budget (₹)<input type="number" min="1" step="1" placeholder="e.g. 500" value={profile.budget} onChange={(e) => setProfile({ ...profile, budget: e.target.value })} /></label>
      {error && <p className="error" role="alert">{error}</p>}{saved && <p className="success" role="status">Profile saved.</p>}
      <button className="primary" disabled={saving}>{saving ? "Saving…" : "Save preferences"}</button>
    </form></section>
  </main>;
}
