import { useMemo, useState } from "react"
import type { EvidenceContribution, FieldEntry } from "../types"

type SortKey =
  | "field"
  | "provider"
  | "value"
  | "reliability"
  | "weight"
  | "contribution"
  | "decay_factor"
  | "running"

interface Row extends EvidenceContribution {
  field: string
  running: number
}

export function EvidenceTable({
  fields,
  onInspect,
}: {
  fields: FieldEntry[]
  onInspect: (sha: string) => void
}) {
  const [sortKey, setSortKey] = useState<SortKey>("field")
  const [desc, setDesc] = useState(false)
  const [filter, setFilter] = useState("")

  const rows = useMemo<Row[]>(() => {
    const out: Row[] = []
    for (const entry of fields) {
      let running = 0
      for (const ev of entry.evidence ?? []) {
        running += ev.contribution
        out.push({ ...ev, field: entry.key, running: Number(running.toFixed(4)) })
      }
    }
    return out
  }, [fields])

  const sorted = useMemo(() => {
    const q = filter.trim().toLowerCase()
    const filtered = q
      ? rows.filter(
          (r) =>
            r.field.toLowerCase().includes(q) ||
            r.provider.toLowerCase().includes(q) ||
            String(r.value).toLowerCase().includes(q),
        )
      : rows
    return [...filtered].sort((a, b) => {
      const av = a[sortKey]
      const bv = b[sortKey]
      const cmp =
        typeof av === "number" && typeof bv === "number"
          ? av - bv
          : String(av).localeCompare(String(bv))
      return desc ? -cmp : cmp
    })
  }, [rows, sortKey, desc, filter])

  const toggle = (key: SortKey) => {
    if (sortKey === key) setDesc((d) => !d)
    else { setSortKey(key); setDesc(false) }
  }
  const headers: Array<[SortKey, string]> = [
    ["field", "Field"],
    ["value", "Candidate"],
    ["provider", "Provider"],
    ["reliability", "Prior"],
    ["weight", "Weight"],
    ["decay_factor", "Decay"],
    ["contribution", "Contribution"],
    ["running", "Running L"],
  ]

  return (
    <section className="rounded-lg border border-slate-800 bg-slate-900/50 p-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
          Evidence ledger · log-odds contributions (cap ±6)
        </h3>
        <input
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
          placeholder="Filter field, provider, candidate…"
          className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-200"
        />
      </div>
      {sorted.length === 0 ? (
        <p className="text-sm text-slate-500">No evidence recorded.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left font-mono text-[11px]">
            <thead className="text-slate-500">
              <tr>
                {headers.map(([key, label]) => (
                  <th key={key} className="cursor-pointer py-1 pr-3" onClick={() => toggle(key)}>
                    {label} {sortKey === key ? (desc ? "▼" : "▲") : ""}
                  </th>
                ))}
                <th>Raw</th>
              </tr>
            </thead>
            <tbody>
              {sorted.map((ev, i) => (
                <tr key={`${ev.field}-${ev.provider}-${i}`} className="border-t border-slate-800/70">
                  <td className="py-1 pr-3 text-sky-300">{ev.field}</td>
                  <td className="max-w-[16rem] truncate pr-3 text-slate-300">
                    {ev.value === null || ev.value === undefined || ev.value === ""
                      ? "not found"
                      : typeof ev.value === "object"
                        ? JSON.stringify(ev.value)
                        : String(ev.value)}
                  </td>
                  <td className="pr-3 text-slate-300">{ev.provider}</td>
                  <td className="pr-3">{ev.reliability}</td>
                  <td className="pr-3">{ev.weight}</td>
                  <td className="pr-3">{ev.decay_factor}</td>
                  <td className={ev.contribution >= 0 ? "pr-3 text-emerald-300" : "pr-3 text-rose-300"}>
                    {ev.contribution >= 0 ? "+" : ""}{ev.contribution}
                  </td>
                  <td className="pr-3">{ev.running}</td>
                  <td>
                    {ev.artifact_sha256 ? (
                      <button
                        type="button"
                        onClick={() => onInspect(ev.artifact_sha256!)}
                        className="rounded border border-sky-800 bg-sky-950/60 px-1.5 py-0.5 text-[10px] text-sky-300"
                      >
                        {ev.artifact_sha256.slice(0, 10)} · raw
                      </button>
                    ) : (
                      <span className="text-slate-600">—</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
