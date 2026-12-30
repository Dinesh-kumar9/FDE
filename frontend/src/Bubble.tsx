import { api, clock, Job, Message, Rating, ratingLabel, RATINGS } from "./api";
import { keyDetails, Source } from "./Passage";
import { Face, Icon, RichText } from "./ui";

const PARTS = [["skills", "Skills", 60], ["role", "Role", 25], ["experience", "Experience", 15]] as const;

function Score({ job }: { job: Job }) {
  return (
    <svg className={`score ${job.label!.split(" ")[0].toLowerCase()}`} viewBox="0 0 48 48" width="48" height="48" role="img" aria-label={`Score ${job.score} out of 100`}>
      <circle cx="24" cy="24" r="20" /><circle cx="24" cy="24" r="20" pathLength="100" strokeDasharray={`${job.score} 100`} />
      <text x="24" y="29.500" textAnchor="middle">{job.score}</text>
    </svg>
  );
}

function JobCard({ job, onSource }: { job: Job; onSource?: (s: Source) => void }) {
  const facts = [job.company, job.location, job.experience].filter(Boolean).join(" · ");
  const week = (skill: string) => job.taught?.[skill];
  return (
    <li className="job">
      <div className="job-top">
        {job.score !== undefined && <Score job={job} />}
        <div><h3>{job.title}</h3>{facts && <p className="muted">{facts}</p>}</div>
        {job.label && <span className={`fit ${job.label.split(" ")[0].toLowerCase()}`}>{job.label}</span>}
      </div>
      {!!job.matched?.length && <div className="skills"><b>You have</b><ul>{job.matched.map((s) => <li key={s} className="has">{s}</li>)}</ul></div>}
      {!!job.missing?.length && <div className="skills"><b>To learn</b><ul>{job.missing.map((s) => (
        <li key={s}>{s}{week(s) && <button onClick={() => onSource?.({ number: "3.1", marks: [`Week ${week(s)}`] })} disabled={!onSource}
          title={`Covered in week ${week(s)} of the AI FDE Accelerator`}>Week {week(s)}</button>}</li>))}</ul></div>}
      {job.notes?.map((n) => <p key={n} className="muted">{n}</p>)}
      <div className="job-end">
        <a href={job.link} target="_blank" rel="noreferrer">View job<span className="sr"> {job.title}</span></a>
        {job.points && <details><summary>Why {job.score}?</summary>
          <ul>{PARTS.map(([key, name, most]) => (
            <li key={key}><span>{name}</span><i><b style={{ width: `${(job.points![key] / most) * 100}%` }} /></i><span className="n">{job.points![key]} of {most}</span></li>))}
            {job.points.location && <li><span>Location</span><i className="none" /><span className="n">−{-job.points.location}</span></li>}</ul></details>}
      </div>
    </li>
  );
}

type Props = { message: Message; onRated?: (rating: Rating | null) => void; onInfo?: () => void; onSource?: (s: Source) => void };

export function Bubble({ message, onRated, onInfo, onSource }: Props) {
  const mine = message.role === "user";
  const { jobs, sections } = message;
  const rate = async (value: Rating) => {
    const next = message.rating === value ? null : value;
    onRated!(next);
    await api(`/messages/${message.id}/feedback`, "PUT", { rating: next }).catch(() => onRated!(message.rating));
  };
  return (
    <div className={`row ${mine ? "mine" : "theirs"}`}>
      <article className={jobs ? "bubble wide" : "bubble"} aria-label={mine ? "You" : "Assistant"}>
        {message.file && <div className="attachment"><Icon name="file" size={28} /><span>{message.file}</span></div>}
        <RichText text={message.content} />
        {jobs && <ul className="jobs">{jobs.map((j) => <JobCard key={j.link} job={j} onSource={onSource} />)}</ul>}
        {jobs && !!message.jobs_checked && <p className="caption">
          Picked from {message.jobs_checked} jobs on the Alumnx portal{jobs[0].points && ", ranked by skills, role and experience"}.
          {jobs.some((j) => Object.keys(j.taught ?? {}).length) && " Week tags show where the AI FDE Accelerator covers a skill."}</p>}
        {message.ask_team && <a className="handoff" href={message.ask_team} target="_blank" rel="noreferrer"><Icon name="chat" size={18} />Ask the Alumnx team on WhatsApp</a>}
        {sections && <div className="sources"><span>Source</span>{sections.map((s) => (
          <button key={s.number} disabled={!onSource} title="Read the original" onClick={() => onSource?.({ number: s.number, marks: keyDetails(message.content) })}>
            <Icon name="book" size={15} />{s.title}</button>))}</div>}
        <footer>
          <time dateTime={message.created_at}>{clock(message.created_at)}</time>
          {mine && <svg viewBox="0 0 18 12" width="17" height="11" role="img" aria-label="Read"><path d="M1 6.5 4.5 10 11 2M7.5 9 8.5 10 15.5 2" fill="none" stroke="currentColor" strokeWidth="1.6" /></svg>}
        </footer>
      </article>
      {!mine && onRated && (
        <div className="tools">
          <div role="group" aria-label="Was this reply helpful?">
            {RATINGS.map((r) => (
              <button key={r.value} className={`face ${r.value}`} aria-pressed={message.rating === r.value} title={r.label}
                aria-label={r.label} onClick={() => rate(r.value)}><Face rating={r.value} size={20} /></button>))}
          </div>
          {message.rating && <span className="muted">You said: {ratingLabel(message.rating)}</span>}
          {onInfo && <button className="info" onClick={onInfo}><Icon name="info" size={18} />Tokens and cost</button>}
        </div>
      )}
      {message.ai && <p className="ai-note">AI evaluated: {ratingLabel(message.ai.sentiment)}, {message.ai.category}. {message.ai.reason}
        {message.rating && <><br />Human provided: {ratingLabel(message.rating)}</>}</p>}
    </div>
  );
}
