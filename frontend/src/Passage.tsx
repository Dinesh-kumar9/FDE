import { Fragment, ReactNode, useEffect, useRef, useState } from "react";
import { api } from "./api";
import { Panel } from "./ui";

export type Source = { number: string; marks: string[] };

/** The exact details in a reply, to highlight in the original: fees, dates, times and anything in bold. */
export function keyDetails(reply: string): string[] {
  const found = reply.match(/\*[^*\n]{3,60}\*|₹\s?[\d,]{3,}|\b\d{1,2} (?:Jan|Feb|Mar|Dec)\b|\b(?:Jan|Feb|Mar|Dec) \d{1,2}\b|\b\d{1,2}(?::\d\d)? (?:to|-) \d{1,2}(?::\d\d)? ?[AP]M\b/g) ?? [];
  return [...new Set(found.map((f) => f.replace(/^\*|\*$/g, "").replace(/[.,:]$/, "").trim()))].filter((f) => f.length > 3);
}

/** Shows a Knowledge Base section as Alumnx wrote it, with the details used in the reply highlighted. */
export function SourcePanel({ source, onClose }: { source: Source; onClose: () => void }) {
  const [section, setSection] = useState<{ title: string; text: string } | null>(null);
  const [error, setError] = useState("");
  const body = useRef<HTMLDivElement>(null);
  useEffect(() => void api<{ title: string; text: string }>(`/kb/${source.number}`).then(setSection, (e: Error) => setError(e.message)), [source.number]);
  useEffect(() => { if (section) body.current?.querySelector("mark")?.scrollIntoView({ block: "center" }); }, [section]);
  return (
    <Panel title={section ? `${source.number} ${section.title}` : "Knowledge Base"} onClose={onClose}>
      {error && <p className="error">{error}</p>}
      {!section && !error && <p role="status">Loading…</p>}
      {section && <><p className="muted">From the Alumnx Knowledge Base, word for word.</p>
        <div className="passage" ref={body}>{blocks(section.text, source.marks)}</div></>}
    </Panel>
  );
}

function inline(text: string, marks: string[]): ReactNode[] {
  const clean = text.replace(/\\([|*_~&.-])/g, "$1");
  const pattern = marks.length ? new RegExp(`(${marks.map((m) => m.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "gi") : null;
  const highlight = (part: string) => (pattern ? part.split(pattern).map((p, i) => (i % 2 ? <mark key={i}>{p}</mark> : p)) : part);
  return clean.split(/(\*\*.+?\*\*|\*[^*]+\*)/g).map((part, i) =>
    i % 2 === 0 ? <Fragment key={i}>{highlight(part)}</Fragment>
      : part.startsWith("**") ? <strong key={i}>{highlight(part.slice(2, -2))}</strong> : <em key={i}>{highlight(part.slice(1, -1))}</em>);
}

function cell(text: string, marks: string[]): ReactNode {
  const [lead, ...points] = text.split("•");
  return points.length ? <>{inline(lead, marks)}<ul>{points.map((p, i) => <li key={i}>{inline(p.trim(), marks)}</li>)}</ul></> : inline(text, marks);
}

function table(lines: string[], marks: string[], key: number): ReactNode {
  const rows = lines.filter((l) => !/^\|(\s*:?-+:?\s*\|)+\s*$/.test(l)).map((l) => l.trim().slice(1, -1).split(/(?<!\\)\|/).map((c) => c.trim()));
  const columns = rows[0].length;
  if (columns === 1) return <blockquote key={key}>{rows.map((r, i) => <p key={i}>{inline(r.join(" | "), marks)}</p>)}</blockquote>;
  if (rows.length === 1) return <ul key={key} className="highlights">{rows[0].map((c, i) => <li key={i}>{inline(c, marks)}</li>)}</ul>;
  // Some cells contain "|" themselves; the extra pieces belong to the last column but one.
  const fit = (r: string[]) => (r.length > columns ? [...r.slice(0, columns - 2), r.slice(columns - 2, -1).join(" | "), r[r.length - 1]] : r);
  return (
    <div key={key} className="scroll"><table className={columns > 3 ? "wide" : ""}>
      {rows[0].some(Boolean) && <thead><tr>{rows[0].map((c, i) => <th key={i}>{inline(c, marks)}</th>)}</tr></thead>}
      <tbody>{rows.slice(1).map((r, i) => <tr key={i}>{fit(r).map((c, j) => <td key={j}>{cell(c, marks)}</td>)}</tr>)}</tbody>
    </table></div>);
}

/** Just the Markdown this document uses: headings, lists, tables, bold and italic. */
function blocks(text: string, marks: string[]): ReactNode[] {
  const out: ReactNode[] = [];
  const lines = text.split("\n").filter((l) => l.trim());
  for (let i = 0; i < lines.length;) {
    const start = i;
    const line = lines[i];
    if (line.startsWith("|")) {
      while (i < lines.length && lines[i].startsWith("|")) i++;
      out.push(table(lines.slice(start, i), marks, start));
    } else if (/^(\*|\d+\.)\s/.test(line)) {
      while (i < lines.length && /^(\*|\d+\.)\s/.test(lines[i])) i++;
      const items = lines.slice(start, i).map((l, n) => <li key={n}>{inline(l.replace(/^(\*|\d+\.)\s+/, ""), marks)}</li>);
      out.push(line.startsWith("*") ? <ul key={start}>{items}</ul> : <ol key={start}>{items}</ol>);
    } else {
      i++;
      out.push(line.startsWith("#") ? <h3 key={start}>{inline(line.replace(/^#+\s*/, ""), marks)}</h3> : <p key={start}>{inline(line, marks)}</p>);
    }
  }
  return out;
}
