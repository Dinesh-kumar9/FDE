import { FormEvent, useState } from "react";
import { api, User } from "./api";
import { Icon } from "./ui";

export function AccountForm({ mode, onDone }: { mode: "login" | "register"; onDone: (u: User) => void }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    setBusy(true);
    setError("");
    try {
      onDone(await api<User>(`/auth/${mode}`, "POST", { username: form.get("username"), password: form.get("password") }));
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  };
  return (
    <form className="account" onSubmit={submit}>
      <label>Username<input name="username" autoComplete="username" minLength={3} maxLength={60} required autoCapitalize="none" /></label>
      <label>Password<input name="password" type="password" minLength={8} maxLength={128} required
        autoComplete={mode === "login" ? "current-password" : "new-password"} />
        {mode === "register" && <small>At least 8 characters</small>}</label>
      {error && <p className="error" role="alert">{error}</p>}
      <button className="primary" disabled={busy}>{mode === "login" ? "Sign in" : "Create account"}</button>
    </form>
  );
}

export function SignIn({ onDone }: { onDone: (u: User) => void }) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [error, setError] = useState("");
  const guest = () => api<User>("/auth/guest", "POST").then(onDone, (e: Error) => setError(e.message));
  return (
    <main className="signin">
      <section>
        <img src="/icon.svg" alt="" width="52" height="52" />
        <h1>Chat with Alumnx AI Labs</h1>
        <ul className="points">
          <li><Icon name="book" />Answers about programs, fees and AI careers, each with its source</li>
          <li><Icon name="file" />Jobs ranked against your resume, with the skills to learn next</li>
          <li><Icon name="chart" />Tokens and cost shown for every reply</li>
        </ul>
        <button className="primary" onClick={guest}>Start chatting as a guest</button>
        {error && <p className="error" role="alert">{error}</p>}
        <p className="or">or sign in to see your chats on any device</p>
        <AccountForm key={mode} mode={mode} onDone={onDone} />
        <button className="link" onClick={() => setMode(mode === "login" ? "register" : "login")}>
          {mode === "login" ? "Create a new account" : "I already have an account"}</button>
        <a className="link" href="#dashboard">Open the dashboard</a>
      </section>
    </main>
  );
}
