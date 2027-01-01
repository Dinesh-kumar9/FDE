import { useEffect, useState } from "react";
import { Analytics, api, count, Counts, day, Message, money, ratingLabel, RATINGS, Satisfaction, Usage } from "./api";
import { Bubble } from "./Bubble";
import { Face, Icon, Panel } from "./ui";
import { StageTable, TokenLine } from "./Usage";

const RANGES = [["1", "Today"], ["7", "7 days"], ["30", "30 days"], ["all", "All time"]] as const;
const percent = (part: number, whole: number) => (whole ? `${Math.round((part / whole) * 100)}%` : "0%");

export function Dashboard() {
  const [range, setRange] = useState("7");
  const [data, setData] = useState<Analytics | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [chat, setChat] = useState<string | null>(null);

  const load = () => {
    setLoading(true);
    api<Analytics>(`/admin/analytics?days=${range}`).then((d) => { setData(d); setError(""); }, (e: Error) => setError(e.message))
      .finally(() => setLoading(false));
  };
  useEffect(load, [range]);

  const resolve = async (ids: number[], resolved: boolean) => {
    await api("/admin/missing", "PATCH", { ids, resolved }).catch((e: Error) => setError(e.message));
    load();
  };

  return (
    <div className="dash">
      <header>
        <a className="icon" href="#" aria-label="Back to chat"><Icon name="back" /></a>
        <h1>Assistant dashboard</h1>
        <div className="ranges" role="group" aria-label="Time range">{RANGES.map(([value, label]) => (
          <button key={value} aria-pressed={range === value} onClick={() => setRange(value)}>{label}</button>))}</div>
      </header>
      {error && <p className="error" role="alert">{error}</p>}
      {!data && !error && <p role="status">Loading…</p>}
      {data && <div className={loading ? "content stale" : "content"}><Content data={data} onChat={setChat} onResolve={resolve} /></div>}
      {chat && <Transcript id={chat} onClose={() => setChat(null)} />}
    </div>
  );
}

function Content({ data, onChat, onResolve }: { data: Analytics; onChat: (id: string) => void; onResolve: (ids: number[], r: boolean) => void }) {
  const t = data.totals;
  if (!t.questions && !data.conversations.length) return <p className="card">No chats in this period. Try a longer range.</p>;
  const chats = `in ${count(t.conversations)} ${t.conversations === 1 ? "chat" : "chats"}`;
  const tiles = [
    ["Questions asked", count(t.questions), t.deleted_questions
      ? `${count(t.questions - t.deleted_questions)} ${chats}, ${count(t.deleted_questions)} in deleted chats` : chats],
    ["Estimated cost", money(t.cost_usd), `${money(t.cost_per_question)} per question`],
    ["Tokens used", count(t.total_tokens), `${count(t.tokens_per_question)} per question`],
    ["Typical wait", `${(t.median_wait_ms / 1000).toFixed(1)} s`, "median time for the model to reply"],
    ["Mistakes caught", count(t.corrected), "replies fixed by the source check before sending"],
    ["Not in Knowledge Base", count(t.not_answered), "questions to consider adding"],
  ];
  return (
    <>
      <dl className="tiles">{tiles.map(([label, value, note]) => <div key={label}><dt>{label}</dt><dd>{value}</dd><small>{note}</small></div>)}</dl>
      <div className="cols">
        <Feelings data={data.satisfaction} />
        <Topics rows={data.categories} />
      </div>
      <div className="cols">
      <section className="card">
        <h2>Questions to add to the Knowledge Base</h2>
        <p className="muted">People asked these and the assistant had no answer.</p>
        {data.missing.length ? <ul className="missing">{data.missing.map((m) => (
          <li key={m.ids[0]} className={m.resolved ? "done" : ""}><div><b>{m.topic}</b><p>{m.question}</p></div>
            <span className="muted">Asked {m.count === 1 ? "once" : `${m.count} times`}, last {day(m.created_at).toLowerCase()}</span>
            {data.admin && <button className="plain" onClick={() => onResolve(m.ids, !m.resolved)}>{m.resolved ? "Reopen" : "Mark as added"}</button>}</li>))}</ul>
          : <p>None in this period.</p>}
      </section>
      <SkillGaps data={data.skill_gaps} />
      </div>
      <div className="cols">
        <Columns title="Questions per day" rows={data.daily.map((d) => ({ date: d.date, value: d.questions }))} format={count} />
        <Columns title="Estimated cost per day" rows={data.daily.map((d) => ({ date: d.date, value: d.cost_usd }))} format={money} />
      </div>
      <section className="card"><h2>Tokens and cost by stage</h2><StageTable stages={data.stages} />
        <p className="muted">Costs are estimates from Google's list prices.</p></section>
      <section className="card">
        <h2>Chats</h2>
        {!data.admin && <p className="muted">Usernames, phone numbers, emails and links are hidden. Accounts that start with "demo-" are test data.</p>}
        <div className="scroll"><table>
          <thead><tr><th>Chat</th><th>Main topic</th><th>Satisfaction</th><th className="n">Messages</th><th className="n">Tokens</th><th className="n">Cost</th><th>Last message</th></tr></thead>
          <tbody>{data.conversations.map((c) => (
            <tr key={c.id}><td>{data.admin || c.open ? <button className="link" onClick={() => onChat(c.id)}>{c.title}</button> : c.title}<small>{c.user}</small></td>
              <td>{c.topic ?? "Not labelled yet"}</td><td><Source value={c.satisfaction} /></td><td className="n">{c.messages}</td>
              <td className="n">{count(c.tokens)}</td><td className="n">{money(c.cost_usd)}</td><td>{day(c.updated_at)}</td></tr>))}</tbody>
        </table></div>
      </section>
    </>
  );
}

function Source({ value }: { value: Satisfaction | null }) {
  if (!value) return <>Not rated yet</>;
  return <span className="source"><Face rating={value.rating} size={18} /><span>{ratingLabel(value.rating)}
    <small>{value.source === "human" ? "Human provided" : "AI evaluated"}</small></span></span>;
}

function Feelings({ data }: { data: Analytics["satisfaction"] }) {
  const rows: [string, string, Counts][] = [
    ["Human provided", "The user chose a rating", data.human],
    ["AI evaluated", "Inferred from the chat, only where the user gave no rating", data.ai],
  ];
  return (
    <section className="card">
      <h2>Satisfaction with replies</h2>
      <ul className="legend">{RATINGS.map((r) => <li key={r.value}><i className={r.value} />{r.label}</li>)}</ul>
      {rows.map(([name, note, counts]) => {
        const total = counts.happy + counts.neutral + counts.not_happy;
        return (
          <div key={name} className="feeling">
            <h3>{name}<span>{count(total)} {total === 1 ? "reply" : "replies"}</span></h3><p className="muted">{note}</p>
            {total > 0 && <div className="split" role="img" aria-label={RATINGS.map((r) => `${r.label}: ${counts[r.value]}`).join(", ")}>
              {RATINGS.filter((r) => counts[r.value]).map((r) => (
                <span key={r.value} className={r.value} style={{ flexGrow: counts[r.value] }} title={`${r.label}: ${counts[r.value]} (${percent(counts[r.value], total)})`}>
                  {counts[r.value] / total >= 0.12 && percent(counts[r.value], total)}</span>))}</div>}
            <p className="counts">{RATINGS.map((r) => `${r.label} ${count(counts[r.value])}`).join(" · ")}</p>
          </div>);
      })}
      {data.rated_by_both > 0 && <p className="muted">Where users also rated a reply, the AI's guess matched {data.agree} of {data.rated_by_both} times.</p>}
    </section>
  );
}

function SkillGaps({ data }: { data: Analytics["skill_gaps"] }) {
  return (
    <section className="card">
      <h2>Skills people are missing for the jobs they want</h2>
      <p className="muted">From portal jobs matched to {count(data.people)} {data.people === 1 ? "resume" : "resumes"}. Shows what the Accelerator already covers.</p>
      {data.skills.length ? <div className="scroll"><table>
        <thead><tr><th>Skill</th><th className="n">People without it</th><th className="n">Jobs asking for it</th><th>In the Accelerator</th></tr></thead>
        <tbody>{data.skills.map((s) => (
          <tr key={s.skill}><td>{s.skill}</td><td className="n">{count(s.people)}</td><td className="n">{count(s.jobs)}</td>
            <td>{s.week ? <span className="week">Week {s.week}</span> : <span className="muted">Not covered</span>}</td></tr>))}</tbody>
      </table></div> : <p>Appears once someone sends a resume.</p>}
    </section>
  );
}

function Topics({ rows }: { rows: Analytics["categories"] }) {
  const most = Math.max(...rows.map((r) => r.count), 1);
  return (
    <section className="card">
      <h2>What people ask about</h2>
      {rows.length ? <ul className="bars">{rows.map((r) => (
        <li key={r.name} title={`${r.name}: ${r.count} questions, ${r.not_happy} where the user seemed not happy`}>
          <span>{r.name}</span><div><i style={{ width: `${(r.count / most) * 100}%` }} /><b>{count(r.count)}</b>{r.not_happy > 0 && <small>{r.not_happy} not happy</small>}</div></li>))}</ul>
        : <p className="muted">Question types appear a few seconds after each reply.</p>}
    </section>
  );
}

function Columns({ title, rows, format }: { title: string; rows: { date: string; value: number }[]; format: (n: number) => string }) {
  const [active, setActive] = useState<number | null>(null);
  const most = Math.max(...rows.map((r) => r.value));
  const label = (iso: string) => new Date(`${iso}T00:00`).toLocaleDateString("en-IN", { day: "numeric", month: "short" });
  const shown = active === null ? null : rows[active];
  return (
    <section className="card">
      <h2>{title}</h2>
      <p className="readout">{shown ? <><b>{format(shown.value)}</b> on {label(shown.date)}</> : <>Highest: <b>{format(most)}</b></>}</p>
      <div className="columns" onPointerLeave={() => setActive(null)}>
        {rows.map((r, i) => (
          <button key={r.date} aria-label={`${label(r.date)}: ${format(r.value)}`} onPointerEnter={() => setActive(i)} onFocus={() => setActive(i)} onBlur={() => setActive(null)}>
            <i style={{ height: most ? `${Math.max((r.value / most) * 100, r.value ? 2 : 0)}%` : 0 }} /></button>))}
      </div>
      <div className="axis"><span>{label(rows[0].date)}</span>{rows.length > 1 && <span>{label(rows[rows.length - 1].date)}</span>}</div>
    </section>
  );
}

function Transcript({ id, onClose }: { id: string; onClose: () => void }) {
  const [chat, setChat] = useState<{ title: string; messages: Message[]; usage: Usage } | null>(null);
  const [error, setError] = useState("");
  useEffect(() => void api<NonNullable<typeof chat>>(`/admin/conversations/${id}`).then(setChat, (e: Error) => setError(e.message)), [id]);
  return (
    <Panel title={chat?.title ?? "Chat"} onClose={onClose}>
      {error && <p className="error">{error}</p>}
      {chat && <><TokenLine total={chat.usage.total} /><StageTable stages={chat.usage.stages} />
        <h3>By question</h3><ul className="queries">{chat.usage.queries.map((q) => (
          <li key={q.query_id}><span>{q.question}</span><b>{money(q.total.cost_usd)}</b><small>{count(q.total.total_tokens)} tokens</small></li>))}</ul>
        <h3>Messages</h3><div className="thread inset">{chat.messages.map((m) => <Bubble key={m.id} message={m} />)}</div></>}
    </Panel>
  );
}
