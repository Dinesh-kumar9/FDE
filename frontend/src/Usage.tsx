import { count, money, Stage, Totals } from "./api";

export function TokenLine({ total }: { total: Totals }) {
  return (
    <dl className="tokens">
      <div><dt>Input</dt><dd>{count(total.input_tokens)}</dd></div>
      {total.cached_tokens > 0 && <div><dt>of which cached</dt><dd>{count(total.cached_tokens)}</dd></div>}
      <div><dt>Output</dt><dd>{count(total.output_tokens)}</dd></div>
      <div><dt>Thinking</dt><dd>{count(total.thinking_tokens)}</dd></div>
      <div><dt>Estimated cost</dt><dd>{money(total.cost_usd)}</dd></div>
    </dl>
  );
}

export function StageTable({ stages }: { stages: Stage[] }) {
  const cached = stages.some((s) => s.cached_tokens > 0);
  return (
    <div className="scroll">
      <table>
        <thead><tr><th>Stage</th><th className="n">Calls</th><th className="n">Input</th>{cached && <th className="n">Cached</th>}
          <th className="n">Output</th><th className="n">Thinking</th><th className="n">Cost</th></tr></thead>
        <tbody>{stages.map((s) => (
          <tr key={s.stage + s.model}><td>{s.stage}<small>{s.model}</small></td><td className="n">{count(s.calls)}</td>
            <td className="n">{count(s.input_tokens)}</td>{cached && <td className="n">{count(s.cached_tokens)}</td>}
            <td className="n">{count(s.output_tokens)}</td><td className="n">{count(s.thinking_tokens)}</td>
            <td className="n">{money(s.cost_usd)}</td></tr>))}</tbody>
      </table>
    </div>
  );
}
