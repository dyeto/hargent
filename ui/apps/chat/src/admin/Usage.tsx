import { useEffect, useState } from "react";
import { formatCost, formatCount } from "../lib/format";
import { admin, type UsageRow } from "./api";
import { ErrorText, message, PageHeader, select } from "./ui";

const selectAuto = select.replace("w-full", "w-auto");

const GROUPS = { user: "User", agent: "Agent", model: "Model" } as const;
const PERIODS = { 7: "Last 7 days", 30: "Last 30 days", 90: "Last 90 days", 0: "All time" } as const;

/** Token counts and cost per user, agent or model. */
export function Usage() {
  const [groupBy, setGroupBy] = useState<keyof typeof GROUPS>("user");
  const [days, setDays] = useState(30);
  const [rows, setRows] = useState<UsageRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    // An answer that arrives after the view changed is dropped.
    let current = true;
    setRows(null);
    setError(null);
    admin.usage(groupBy, days).then(
      (r) => current && setRows(r),
      (e) => current && setError(message(e)),
    );
    return () => {
      current = false;
    };
  }, [groupBy, days]);

  const total = rows?.reduce(
    (t, r) => ({
      runs: t.runs + r.runs,
      input: t.input + r.input_tokens,
      output: t.output + r.output_tokens,
      cost: t.cost === null || r.cost === null ? null : t.cost + r.cost,
    }),
    { runs: 0, input: 0, output: 0, cost: 0 as number | null },
  );
  const cost = (c: number | null) => (c === null ? "—" : formatCost(c));
  const cell = "px-4 py-2.5 text-right tabular-nums";

  return (
    <>
      <PageHeader title="Usage">
        <p className="mt-1 text-sm text-zinc-500">Tokens and cost of runs. Cost needs a price on the model (Models).</p>
      </PageHeader>
      <div className="mb-4 flex gap-2">
        <select className={selectAuto} aria-label="Group by" value={groupBy} onChange={(e) => setGroupBy(e.target.value as keyof typeof GROUPS)}>
          {Object.entries(GROUPS).map(([k, v]) => (
            <option key={k} value={k}>
              By {v.toLowerCase()}
            </option>
          ))}
        </select>
        <select className={selectAuto} aria-label="Period" value={days} onChange={(e) => setDays(Number(e.target.value))}>
          {Object.entries(PERIODS).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </select>
      </div>
      <ErrorText error={error} />
      {rows && rows.length === 0 && <p className="text-sm text-zinc-500">No runs in this period.</p>}
      {rows && rows.length > 0 && total && (
        <div className="rounded-xl border border-zinc-200 bg-white">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-zinc-200 text-xs text-zinc-500">
              <tr>
                <th className="px-4 py-2 font-medium">{GROUPS[groupBy]}</th>
                <th className="px-4 py-2 text-right font-medium">Runs</th>
                <th className="px-4 py-2 text-right font-medium">Input tokens</th>
                <th className="px-4 py-2 text-right font-medium">Output tokens</th>
                <th className="px-4 py-2 text-right font-medium">Cost</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-100">
              {rows.map((r) => (
                <tr key={r.key}>
                  <td className="px-4 py-2.5">
                    <span className="font-medium">{r.label}</span>
                    {r.detail !== r.label && <span className="ml-2 text-xs text-zinc-500">{r.detail}</span>}
                  </td>
                  <td className={cell}>{formatCount(r.runs)}</td>
                  <td className={cell}>
                    {formatCount(r.input_tokens)}
                    {r.cache_read_tokens > 0 && <span className="block text-xs text-zinc-500">{formatCount(r.cache_read_tokens)} cached</span>}
                  </td>
                  <td className={cell}>
                    {formatCount(r.output_tokens)}
                    {r.reasoning_tokens > 0 && <span className="block text-xs text-zinc-500">{formatCount(r.reasoning_tokens)} reasoning</span>}
                  </td>
                  <td className={cell}>{cost(r.cost)}</td>
                </tr>
              ))}
            </tbody>
            <tfoot className="border-t border-zinc-200 font-medium">
              <tr>
                <td className="px-4 py-2.5">Total</td>
                <td className={cell}>{formatCount(total.runs)}</td>
                <td className={cell}>{formatCount(total.input)}</td>
                <td className={cell}>{formatCount(total.output)}</td>
                <td className={cell}>{cost(total.cost)}</td>
              </tr>
            </tfoot>
          </table>
        </div>
      )}
    </>
  );
}
