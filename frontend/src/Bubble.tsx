import { api, clock, Job, Message, Rating, ratingLabel, RATINGS } from "./api";
import { Face, Icon, RichText } from "./ui";

export function JobCard({ job }: { job: Job }) {
  const facts = [job.company, job.location, job.experience].filter(Boolean).join(" · ");
  return (
    <li className="job">
      <div className="job-top"><h3>{job.title}</h3>{job.label && <span className={`fit ${job.label.split(" ")[0].toLowerCase()}`}>{job.label}</span>}</div>
      {facts && <p className="muted">{facts}</p>}
      {!!job.matched?.length && <p><b>You have</b> {job.matched.join(", ")}</p>}
      {!!job.missing?.length && <p><b>To learn</b> {job.missing.join(", ")}</p>}
      {job.notes?.map((n) => <p key={n} className="muted">{n}</p>)}
      <a href={job.link} target="_blank" rel="noreferrer">View job<span className="sr"> {job.title}</span></a>
    </li>
  );
}

type Props = { message: Message; onRated?: (rating: Rating | null) => void; onInfo?: () => void };

export function Bubble({ message, onRated, onInfo }: Props) {
  const mine = message.role === "user";
  const rate = async (value: Rating) => {
    const next = message.rating === value ? null : value;
    onRated!(next);
    await api(`/messages/${message.id}/feedback`, "PUT", { rating: next }).catch(() => onRated!(message.rating));
  };
  return (
    <div className={`row ${mine ? "mine" : "theirs"}`}>
      <article className="bubble" aria-label={mine ? "You" : "Assistant"}>
        {message.file && <div className="attachment"><Icon name="file" size={28} /><span>{message.file}</span></div>}
        <RichText text={message.content} />
        {message.jobs && <ul className="jobs">{message.jobs.map((j) => <JobCard key={j.link} job={j} />)}</ul>}
        {message.sections && <p className="sources">From the Knowledge Base: {message.sections.map((s) => s.title).join(", ")}</p>}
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
