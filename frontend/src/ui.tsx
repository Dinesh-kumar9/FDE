import { ReactNode, useEffect, useRef } from "react";
import { Rating } from "./api";

const PATHS = {
  send: "M4 12 20 4l-4 16-4.5-6.500z M11.5 13.5 20 4",
  clip: "M20 11.5 12 19.500a5 5 0 0 1-7-7l8.5-8.500a3.3 3.3 0 0 1 4.7 4.700L9.7 17.200a1.7 1.7 0 0 1-2.4-2.400L15 7",
  back: "M15 5l-7 7 7 7", close: "M6 6l12 12M18 6 6 18", plus: "M12 5v14M5 12h14",
  trash: "M5 7h14M10 7V4.500h4V7M7 7l1 13h8l1-13", info: "M12 11v6M12 7.500v.100M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z",
  chart: "M5 20V11M12 20V4M19 20v-6", person: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4.5 20a7.5 7.5 0 0 1 15 0",
  file: "M7 3h7l4 4v14H7zM14 3v4h4M10 12h5M10 16h5", search: "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM16 16l4.5 4.5",
  book: "M5 4h9a4 4 0 0 1 4 4v12H8a3 3 0 0 1-3-3zM5 17a3 3 0 0 1 3-3h10", chat: "M4 20l1.300-4A8 8 0 1 1 8.500 19z",
  exit: "M14 4h5v16h-5M4 12h11M8 8l-4 4 4 4",
};

export function Icon({ name, size = 22 }: { name: keyof typeof PATHS; size?: number }) {
  return (
    <svg viewBox="0 0 24 24" width={size} height={size} fill="none" stroke="currentColor" strokeWidth="1.8"
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={PATHS[name]} /></svg>
  );
}

const MOUTHS: Record<Rating, string> = { happy: "M8 14.200q4 4 8 0", neutral: "M8.5 15.500h7", not_happy: "M8 16.500q4-4 8 0" };

export function Face({ rating, size = 22 }: { rating: Rating; size?: number }) {
  return (
    <svg viewBox="0 0 24 24" width={size} height={size} fill="none" stroke="currentColor" strokeWidth="1.8"
      strokeLinecap="round" aria-hidden="true">
      <circle cx="12" cy="12" r="9" /><path d={`M9 9.500v.600M15 9.500v.600${MOUTHS[rating]}`} />
    </svg>
  );
}

/** WhatsApp-style text: *bold*, _italic_, "- " lists and links. Builds elements, never HTML strings. */
export function RichText({ text }: { text: string }) {
  const blocks: ReactNode[] = [];
  let list: string[] = [];
  const flush = () => {
    if (list.length) blocks.push(<ul key={blocks.length}>{list.map((l, i) => <li key={i}>{inline(l)}</li>)}</ul>);
    list = [];
  };
  for (const line of text.split("\n")) {
    const item = line.match(/^\s*[-•*]\s+(.*)/);
    if (item) list.push(item[1]);
    else {
      flush();
      if (line.trim()) blocks.push(<p key={blocks.length}>{inline(line)}</p>);
    }
  }
  flush();
  return <>{blocks}</>;
}

function inline(text: string): ReactNode[] {
  const pattern = /(\*{1,2}[^*\n]+\*{1,2}|(?<![\w])_[^_\n]+_(?![\w])|https?:\/\/[^\s<>()]+|(?<![\w@./-])(?:alumnx\.com|linkedin\.com)(?:\/[\w/-]+)?)/g;
  return text.split(pattern).map((part, i) => {
    if (i % 2 === 0) return part;
    if (part.startsWith("*")) return <strong key={i}>{part.replace(/^\*+|\*+$/g, "")}</strong>;
    if (part.startsWith("_")) return <em key={i}>{part.slice(1, -1)}</em>;
    const url = part.replace(/[.,;:!?]+$/, "");
    return <span key={i}><a href={url.startsWith("http") ? url : `https://${url}`} target="_blank" rel="noreferrer">{url}</a>{part.slice(url.length)}</span>;
  });
}

/** A side panel. Native dialog gives focus trapping and Escape for free. */
export function Panel({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { ref.current?.showModal(); }, []);
  return (
    <dialog ref={ref} className="panel" onClose={onClose} aria-label={title}
      onClick={(e) => e.target === ref.current && ref.current.close()}>
      <div className="panel-body">
        <header><h2>{title}</h2>
          <button className="icon" onClick={() => ref.current?.close()} aria-label="Close"><Icon name="close" /></button></header>
        {children}
      </div>
    </dialog>
  );
}
