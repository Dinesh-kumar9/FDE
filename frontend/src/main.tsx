import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { api, User } from "./api";
import { Chat } from "./Chat";
import { Dashboard } from "./Dashboard";
import { SignIn } from "./SignIn";
import "./styles.css";

function App() {
  const [user, setUser] = useState<User | null | undefined>(undefined);
  const [route, setRoute] = useState(location.hash);
  useEffect(() => {
    api<User>("/me").then(setUser, () => setUser(null));
    const change = () => setRoute(location.hash);
    addEventListener("hashchange", change);
    return () => removeEventListener("hashchange", change);
  }, []);
  const signOut = async () => {
    await api("/auth/logout", "POST").catch(() => null);
    location.hash = "";
    setUser(null);
  };
  if (route === "#dashboard") return <Dashboard />; // open to everyone
  if (user === undefined) return <div className="loading" role="status">Opening your chats…</div>;
  if (user === null) return <SignIn onDone={(u) => {
    if (u.admin) location.hash = "#dashboard";
    setUser(u);
  }} />;
  return <Chat user={user} onUser={setUser} onSignOut={signOut} />;
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
