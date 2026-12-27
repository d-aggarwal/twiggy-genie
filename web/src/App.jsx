import { useEffect, useState } from "react";
import { getProfile } from "./api";
import Chat from "./pages/Chat";
import Login from "./pages/Login";
import Profile from "./pages/Profile";
import "./styles.css";

export default function App() {
  const [user, setUser] = useState(null);
  const [newToken, setNewToken] = useState(null);
  const [checkingSession, setCheckingSession] = useState(true);
  const [page, setPage] = useState("profile");

  useEffect(() => {
    getProfile()
      .then((profile) => setUser({ id: profile.user_id, email: profile.email }))
      .catch(() => {})
      .finally(() => setCheckingSession(false));
  }, []);

  const authenticated = (auth) => {
    setUser(auth.user);
    setNewToken(auth.token || null);
    setPage("profile");
  };

  if (checkingSession) return <main className="page-shell"><p>Loading Twiggy Genie…</p></main>;
  if (!user) return <Login onAuthenticated={authenticated} />;
  if (page === "chat") return <Chat user={user} onBackProfile={() => setPage("profile")} onAuthExpired={() => { setUser(null); setNewToken(null); setPage("profile"); }} />;
  return <Profile user={user} token={newToken} onOpenChat={() => setPage("chat")} onLogout={() => { setUser(null); setNewToken(null); }} />;
}
