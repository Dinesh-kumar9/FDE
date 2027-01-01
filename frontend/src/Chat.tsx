import { KeyboardEvent, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { api, ApiError, ask, Conversation, count, day, Message, money, MyData, Rating, Usage, User } from "./api";
import { Bubble } from "./Bubble";
import { Source, SourcePanel } from "./Passage";
import { AccountForm } from "./SignIn";
import { Icon, Panel } from "./ui";
import { StageTable, TokenLine } from "./Usage";

const STARTERS = ["What programs do you offer?", "Which plan includes placement support?", "How do I move from software to AI?",
  "Show me AI Engineer jobs"];
const MAX_FILE = 5 * 1024 * 1024;
type Pending = { text: string; file: File | null; step?: string; error?: string };
type Props = { user: User; onUser: (u: User) => void; onSignOut: () => void };

export function Chat({ user, onUser, onSignOut }: Props) {
  const [chats, setChats] = useState<Conversation[]>([]);
  const [open, setOpen] = useState<string | null>(null);      // null means a new chat
  const [showList, setShowList] = useState(false);            // phones show one side at a time
  const [messages, setMessages] = useState<Message[]>([]);
  const [pending, setPending] = useState<Pending | null>(null);
  const [text, setText] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [notice, setNotice] = useState("");
  const [filter, setFilter] = useState("");
  const [panel, setPanel] = useState<"me" | "usage" | number | null>(null); // a number is a query id
  const [source, setSource] = useState<Source | null>(null);
  const box = useRef<HTMLTextAreaElement>(null);
  const picker = useRef<HTMLInputElement>(null);
  const end = useRef<HTMLDivElement>(null);
  const current = useRef<string | null>(null);
  current.current = open;

  const fail = useCallback((e: unknown) => {
    if (e instanceof ApiError && e.status === 401) location.reload();
    else setNotice((e as Error).message);
  }, []);

  useEffect(() => {
    api<Conversation[]>("/conversations").then((list) => {
      setChats(list);
      if (list.length) select(list[0].id);
    }, fail);
  }, []);
  // The braces matter: newer browsers return a promise here, which React would try to run as cleanup.
  useLayoutEffect(() => { end.current?.scrollIntoView({ block: "end" }); }, [messages.length, pending]);
  useLayoutEffect(() => {
    const el = box.current!;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 140)}px`;
  }, [text]);

  const select = (id: string) => {
    setOpen(id);
    setMessages([]);
    setPending(null);
    setNotice("");
    setShowList(false);
    api<Message[]>(`/conversations/${id}/messages`).then((m) => current.current === id && setMessages(m), fail);
  };
  const startNew = () => {
    setOpen(null);
    setMessages([]);
    setPending(null);
    setNotice("");
    setShowList(false);
    box.current?.focus();
  };

  const busy = pending !== null && !pending.error;
  const send = async (body: string, attachment: File | null) => {
    if (busy || (!body.trim() && !attachment)) return;
    setPending({ text: body.trim() || "Here is my resume. Which jobs suit me?", file: attachment });
    setText("");
    setFile(null);
    setNotice("");
    let id = open;
    try {
      if (!id) {
        id = (await api<Conversation>("/conversations", "POST")).id;
        current.current = id;
        setOpen(id);
      }
      let payload: unknown = { text: body };
      if (attachment) {
        const form = new FormData();
        form.append("file", attachment);
        form.append("text", body);
        payload = form;
      }
      const result = await ask<{ question: Message; reply: Message; conversation: Conversation }>(
        `/conversations/${id}/${attachment ? "resume" : "messages"}`, payload,
        (step) => current.current === id && setPending((p) => p && { ...p, step }));
      setChats((list) => [result.conversation, ...list.filter((c) => c.id !== id)]);
      if (current.current === id) {
        setMessages((m) => [...m, result.question, result.reply]);
        setPending(null);
      }
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) location.reload();
      if (current.current === id) setPending({ text: body, file: attachment, error: (e as Error).message });
    }
    box.current?.focus();
  };

  const choose = (chosen: File | undefined) => {
    if (!chosen) return;
    if (!/\.(pdf|docx)$/i.test(chosen.name)) setNotice("Please choose a resume in PDF or Word (.docx) format.");
    else if (chosen.size > MAX_FILE) setNotice("That file is larger than 5 MB. Please choose a smaller one.");
    else {
      setFile(chosen);
      setNotice("");
      box.current?.focus();
    }
  };
  const trySample = async () => {
    const data = await fetch("/sample-resume.pdf").then((r) => r.blob()).catch(fail);
    if (data) send("", new File([data], "Sample resume (made up).pdf", { type: "application/pdf" }));
  };
  const remove = async (id: string) => {
    if (!confirm("Delete this chat? This can't be undone.")) return;
    await api(`/conversations/${id}`, "DELETE").catch(fail);
    setChats((list) => list.filter((c) => c.id !== id));
    if (open === id) startNew();
  };
  const onKey = (e: KeyboardEvent) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      send(text, file);
    }
  };

  const shown = chats.filter((c) => `${c.title} ${c.preview}`.toLowerCase().includes(filter.toLowerCase()));
  const title = chats.find((c) => c.id === open)?.title;
  let lastDay = "";
  return (
    <div className={`app ${showList ? "show-list" : ""}`}>
      <aside aria-label="Your chats">
        <header className="bar">
          <h1>Chats</h1>
          <a className="icon" href="#dashboard" aria-label="Dashboard" title="Dashboard"><Icon name="chart" /></a>
          <button className="icon" onClick={() => setPanel("me")} aria-label="Your data and account" title="Your data and account"><Icon name="person" /></button>
          <button className="icon" onClick={startNew} aria-label="New chat" title="New chat"><Icon name="plus" /></button>
        </header>
        {chats.length > 4 && <label className="search"><Icon name="search" size={18} /><span className="sr">Search chats</span>
          <input type="search" placeholder="Search chats" value={filter} onChange={(e) => setFilter(e.target.value)} /></label>}
        <ul className="chats">
          {shown.map((c) => (
            <li key={c.id} className={c.id === open ? "on" : ""}>
              <button onClick={() => select(c.id)} aria-current={c.id === open}>
                <span className="line"><b>{c.title}</b><time>{day(c.updated_at)}</time></span>
                <span className="preview">{c.preview.replace(/[*_\n]+/g, " ")}</span>
              </button>
              <button className="icon trash" onClick={() => remove(c.id)} aria-label={`Delete ${c.title}`}><Icon name="trash" size={18} /></button>
            </li>))}
          {!shown.length && <li className="empty">{filter ? "No chats match that." : "Your chats will appear here."}</li>}
        </ul>
      </aside>

      <main>
        <header className="bar">
          <button className="icon back" onClick={() => setShowList(true)} aria-label="All chats"><Icon name="back" /></button>
          <img src="/icon.svg" alt="" width="38" height="38" />
          <div className="who"><h2>Alumnx assistant</h2><p aria-live="polite">{busy ? pending.step ? `${pending.step}…` : "typing…" : title ?? "AI assistant, online"}</p></div>
          {open && messages.length > 0 && <button className="icon" onClick={() => setPanel("usage")} aria-label="Tokens and cost of this chat" title="Tokens and cost of this chat"><Icon name="info" /></button>}
        </header>

        <div className="wall" onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); choose(e.dataTransfer.files[0]); }}>
          <div className="thread" role="log" aria-label="Messages">
            <p className="system">This is an AI assistant and it can make mistakes. Chats can be read on a public dashboard, so don't share private details.</p>
            {!messages.length && !pending && !open && (
              <div className="welcome">
                <h2>Hi! What would you like to know?</h2>
                <p>Ask in any language. I answer from the Alumnx Knowledge Base and show you the source.</p>
                <div>{STARTERS.map((s) => <button key={s} onClick={() => send(s, null)}>{s}</button>)}</div>
                <h3>Find jobs that fit you</h3>
                <p>Send a resume and I'll rank jobs from the Alumnx portal, with what you have and what to learn for each.</p>
                <div><button className="lead" onClick={() => picker.current?.click()}><Icon name="clip" size={18} />Send my resume</button>
                  <button onClick={trySample}><Icon name="file" size={18} />Try a made-up resume</button></div>
              </div>)}
            {messages.map((m) => {
              const label = day(m.created_at);
              const divider = label !== lastDay;
              lastDay = label;
              return (
                <div key={m.id}>
                  {divider && <p className="date">{label}</p>}
                  <Bubble message={m} onSource={setSource} onInfo={() => setPanel(m.query_id)}
                    onRated={(rating: Rating | null) => setMessages((list) => list.map((x) => (x.id === m.id ? { ...x, rating } : x)))} />
                </div>);
            })}
            {pending && (
              <>
                <div className="row mine"><article className="bubble" aria-label="You">
                  {pending.file && <div className="attachment"><Icon name="file" size={28} /><span>{pending.file.name}</span></div>}
                  <p>{pending.text}</p></article></div>
                {pending.error
                  ? <div className="retry" role="alert"><p>{pending.error}</p>
                    <button onClick={() => send(pending.text, pending.file)}>Try again</button>
                    <button onClick={() => { setText(pending.text); setPending(null); box.current?.focus(); }}>Edit message</button></div>
                  : <div className="row theirs"><div className="bubble typing" aria-label="Typing">
                    <i /><i /><i />{pending.step && <span key={pending.step}>{pending.step}</span>}</div></div>}
              </>)}
            <div ref={end} />
          </div>
        </div>

        <form className="composer" onSubmit={(e) => { e.preventDefault(); send(text, file); }}>
          {notice && <p className="error" role="alert">{notice}</p>}
          {file && <div className="chosen"><Icon name="file" size={20} /><span>{file.name}</span>
            <button type="button" className="icon" onClick={() => setFile(null)} aria-label="Remove file"><Icon name="close" size={18} /></button></div>}
          <div className="line">
            <input ref={picker} type="file" hidden accept=".pdf,.docx" onChange={(e) => { choose(e.target.files?.[0]); e.target.value = ""; }} />
            <button type="button" className="icon" onClick={() => picker.current?.click()} aria-label="Attach resume" title="Attach resume (PDF or Word)"><Icon name="clip" /></button>
            <textarea ref={box} rows={1} maxLength={2000} value={text} onChange={(e) => setText(e.target.value)} onKeyDown={onKey}
              placeholder={file ? "Add a message (optional)" : "Type a message"} aria-label="Message" />
            <button className="send" disabled={busy || (!text.trim() && !file)} aria-label="Send"><Icon name="send" /></button>
          </div>
        </form>
      </main>

      {source && <SourcePanel source={source} onClose={() => setSource(null)} />}
      {panel === "me" && <Me user={user} onUser={onUser} onSignOut={onSignOut} onClose={() => setPanel(null)} />}
      {panel !== null && panel !== "me" && open && <UsagePanel chat={open} query={panel === "usage" ? null : panel} onClose={() => setPanel(null)} />}
    </div>
  );
}

function UsagePanel({ chat, query, onClose }: { chat: string; query: number | null; onClose: () => void }) {
  const [usage, setUsage] = useState<Usage | null>(null);
  const [error, setError] = useState("");
  useEffect(() => void api<Usage>(`/conversations/${chat}/usage`).then(setUsage, (e: Error) => setError(e.message)), [chat]);
  const one = query === null ? null : usage?.queries.find((q) => q.query_id === query);
  const part = query === null ? usage : one;
  return (
    <Panel title={query === null ? "Tokens and cost of this chat" : "Tokens and cost of this reply"} onClose={onClose}>
      {error && <p className="error">{error}</p>}
      {!usage && !error && <p role="status">Loading…</p>}
      {one && <blockquote>{one.question}</blockquote>}
      {part && <><TokenLine total={part.total} /><h3>By stage</h3><StageTable stages={part.stages} /></>}
      {query === null && usage && <><h3>By question</h3><ul className="queries">{usage.queries.map((q) => (
        <li key={q.query_id}><span>{q.question}</span><b>{money(q.total.cost_usd)}</b><small>{count(q.total.total_tokens)} tokens</small></li>))}</ul></>}
      <p className="muted">Costs are estimates from Google's list prices.{(part?.total.cached_tokens ?? 0) > 0 && " Cached input is text Gemini has seen recently, billed at a lower rate."}</p>
    </Panel>
  );
}

function Me({ user, onUser, onSignOut, onClose }: Props & { onClose: () => void }) {
  const [data, setData] = useState<MyData | null>(null);
  const [error, setError] = useState("");
  const load = () => api<MyData>("/me/data").then(setData, (e: Error) => setError(e.message));
  useEffect(() => void load(), []);
  const drop = (path: string) => api(path, "DELETE").then(load, (e: Error) => setError(e.message));
  const erase = async () => {
    if (!confirm("Delete your account, chats, resume details and memories? This can't be undone.")) return;
    await api("/me", "DELETE").then(() => location.reload(), (e: Error) => setError(e.message));
  };
  return (
    <Panel title={user.guest ? "You're chatting as a guest" : user.username} onClose={onClose}>
      {error && <p className="error" role="alert">{error}</p>}
      {user.guest && <section><p>Create an account to keep these chats and open them on other devices.</p>
        <AccountForm mode="register" onDone={(u) => { onUser(u); onClose(); }} /></section>}
      <section><h3>What I remember</h3>
        {data?.memories.length ? <ul className="facts">{data.memories.map((m) => (
          <li key={m.id}><span>{m.fact}</span><button className="icon" aria-label={`Forget: ${m.fact}`} onClick={() => drop(`/me/memories/${m.id}`)}><Icon name="trash" size={18} /></button></li>))}</ul>
          : <p className="muted">Nothing yet. Tell me your goal or preferred city and I'll use it next time.</p>}</section>
      <section><h3>Your resume</h3>
        {data?.resume ? <><p>{data.resume.headline}, {data.resume.years_experience} years</p><p className="muted">{data.resume.skills.join(", ")}</p>
          <button className="plain" onClick={() => drop("/me/resume")}>Delete resume details</button></>
          : <p className="muted">None saved. When you send one, only skills, experience and qualifications are kept, not the file.</p>}</section>
      <section className="actions"><button className="plain" onClick={onSignOut}><Icon name="exit" size={18} />Sign out</button>
        {!user.admin && <button className="plain danger" onClick={erase}>Delete all my data</button>}</section>
      {user.guest && <p className="muted">If you sign out as a guest, you won't be able to open these chats again.</p>}
    </Panel>
  );
}
