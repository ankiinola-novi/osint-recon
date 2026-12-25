import type { Change } from "../types"
import { formatValue } from "./ResultTabs"

export function ChangesPanel({
  changes,
  changedSince,
}: {
  changes: Change[]
  changedSince?: string | null
}) {
  return (
    <section className="rounded-lg border border-slate-800 bg-slate-900/50 p-4">
      <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-400">
        {changedSince
          ? `Changed since ${new Date(changedSince).toLocaleString()}`
          : "Changes since previous run"}
      </h3>
      {changes.length === 0 ? (
        <p className="text-sm text-slate-500">baseline run, no prior data</p>
      ) : (
        <div className="grid gap-2 sm:grid-cols-2">
          {changes.map((c) => (
            <div key={`${c.field}-${c.direction}`} className="rounded border border-slate-800 p-3 text-xs">
              <div className="mb-2 flex items-center justify-between font-mono">
                <span className="text-sky-300">{c.field}</span>
                <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-amber-300">
                  {c.direction}
                </span>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <div className="rounded bg-slate-950 p-2">
                  <div className="text-[10px] uppercase text-slate-500">Before</div>
                  <div className="break-words text-slate-400">{formatValue(c.before)}</div>
                </div>
                <div className="rounded bg-emerald-950/30 p-2">
                  <div className="text-[10px] uppercase text-emerald-500">After</div>
                  <div className="break-words text-emerald-200">{formatValue(c.after)}</div>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </section>
  )
}
