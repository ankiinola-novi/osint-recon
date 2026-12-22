import { useState } from "react"
import type { FieldEntry, Report } from "../types"

type GroupName = "Identity" | "Network" | "Presence" | "Breaches" | "Raw"

const GROUP_ORDER: GroupName[] = ["Identity", "Network", "Presence", "Breaches", "Raw"]

const GROUP_KEYS: Record<Exclude<GroupName, "Raw">, Set<string>> = {
  Identity: new Set([
    "e164", "email", "valid", "possible", "country_code", "region", "region_code",
    "area", "carrier", "carrier_confidence", "line_type", "name_candidates",
    "syntax_valid", "provider_fingerprint", "gravatar",
  ]),
  Network: new Set(["timezones", "mx", "spf", "dmarc", "smtp_status", "catch_all"]),
  Presence: new Set(["whatsapp_registered", "account_hits"]),
  Breaches: new Set(["breaches"]),
}

function groupFor(key: string): GroupName {
  for (const group of GROUP_ORDER) {
    if (group !== "Raw" && GROUP_KEYS[group].has(key)) return group
  }
  return "Raw"
}

function formatValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "No data"
  if (Array.isArray(value)) return value.length ? value.map(formatValue).join(", ") : "No data"
  if (typeof value === "object") return JSON.stringify(value)
  return String(value)
}

function relativeTime(iso: string | null): string {
  if (!iso) return "—"
  const ts = Date.parse(iso)
  if (Number.isNaN(ts)) return "—"
  const seconds = Math.max(0, Math.round((Date.now() - ts) / 1000))
  if (seconds < 60) return "just now"
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) return `${minutes}m ago`
  const hours = Math.round(minutes / 60)
  if (hours < 24) return `${hours}h ago`
  return `${Math.round(hours / 24)}d ago`
}

function pillClass(confidence: number | null): string {
  if (confidence === null) return "bg-slate-800 text-slate-400 border-slate-700"
  if (confidence < 50) return "bg-red-950 text-red-300 border-red-800"
  if (confidence < 80) return "bg-amber-950 text-amber-300 border-amber-800"
  return "bg-emerald-950 text-emerald-300 border-emerald-800"
}

function FieldRow({ entry }: { entry: FieldEntry }) {
  return (
    <div className="grid grid-cols-[minmax(9rem,14rem)_1fr_auto] items-center gap-3 border-b border-slate-800/80 py-2 last:border-0">
      <span className="font-mono text-xs text-slate-400">{entry.key}</span>
      <span className="break-words text-sm text-slate-100">{formatValue(entry.value)}</span>
      <div className="flex items-center justify-end gap-2 text-xs">
        <span
          className={`rounded border px-1.5 py-0.5 font-mono font-medium ${pillClass(entry.confidence)}`}
          title="Confidence (0-100)"
        >
          {entry.confidence}
        </span>
        <span className="max-w-[10rem] truncate font-mono text-slate-400" title={entry.source ?? ""}>
          {entry.source ?? "—"}
        </span>
        <span className="w-16 text-right text-slate-500">{relativeTime(entry.timestamp)}</span>
        {entry.from_cache && (
          <span className="rounded bg-slate-800 px-1 py-0.5 font-mono text-[10px] text-slate-400">
            cache
          </span>
        )}
      </div>
    </div>
  )
}

function buildMarkdown(report: Report): string {
  const esc = (v: string) => v.replace(/\|/g, "\\|").replace(/\n/g, " ")
  const lines: string[] = [
    "# OSINT Recon report",
    "",
    `- Generated: ${report.generated_at}`,
    `- Identifier: ${report.e164 ?? report.email ?? "unknown"}`,
    `- Sources: ${report.sources.length ? report.sources.join(", ") : "none"}`,
    "",
    "## Fields",
    "",
    "| Field | Value | Confidence | Source | Timestamp |",
    "| --- | --- | --- | --- | --- |",
    ...report.fields.map(
      (f) =>
        `| ${esc(f.key)} | ${esc(formatValue(f.value))} | ${f.confidence} | ${esc(f.source ?? "—")} | ${esc(f.timestamp ?? "—")} |`,
    ),
    "",
    "## Provider issues",
    "",
    report.errors.length
      ? report.errors.map((e) => `- **${esc(e.provider)}**: ${esc(e.message)}`).join("\n")
      : "None.",
    "",
    "## Appendix: JSON",
    "",
    "```json",
    JSON.stringify(report, null, 2),
    "```",
    "",
  ]
  return lines.join("\n")
}

export function ResultPanel({ report }: { report: Report }) {
  const [copied, setCopied] = useState(false)

  const grouped = new Map<GroupName, FieldEntry[]>()
  for (const group of GROUP_ORDER) grouped.set(group, [])
  for (const entry of report.fields) {
    grouped.get(groupFor(entry.key))?.push(entry)
  }

  const copyJson = async () => {
    try {
      await navigator.clipboard.writeText(JSON.stringify(report, null, 2))
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1800)
    } catch {
      setCopied(false)
    }
  }

  const download = () => {
    const identifier = (report.e164 ?? report.email ?? "report").replace(/[^a-zA-Z0-9._-]/g, "_")
    const blob = new Blob([buildMarkdown(report)], { type: "text/markdown;charset=utf-8" })
    const url = URL.createObjectURL(blob)
    const link = document.createElement("a")
    link.href = url
    link.download = `osint-${identifier}-${Date.now()}.md`
    link.click()
    URL.revokeObjectURL(url)
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2 text-xs text-slate-400">
          <span className="font-mono text-slate-200">{report.e164 ?? report.email ?? "Report"}</span>
          <span>·</span>
          <span>{report.sources.length} source(s)</span>
        </div>
        <div className="flex gap-2">
          <button
            type="button"
            onClick={copyJson}
            className="rounded border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
          >
            {copied ? "Copied!" : "Copy as JSON"}
          </button>
          <button
            type="button"
            onClick={download}
            className="rounded border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
          >
            Download report
          </button>
        </div>
      </div>

      {report.fields.length === 0 && (
        <div className="rounded-lg border border-dashed border-slate-700 p-6 text-center text-sm text-slate-400">
          No data returned. Absence of data is a valid result.
        </div>
      )}

      {GROUP_ORDER.map((group) => {
        const rows = grouped.get(group) ?? []
        if (rows.length === 0) return null
        return (
          <section
            key={group}
            className="rounded-lg border border-slate-800 bg-slate-900/50 p-4"
          >
            <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-400">
              {group}
            </h3>
            <div>
              {rows.map((entry) => (
                <FieldRow key={entry.key} entry={entry} />
              ))}
            </div>
          </section>
        )
      })}

      <details className="rounded-lg border border-slate-800 bg-slate-900/40 p-3 text-xs">
        <summary className="cursor-pointer text-slate-400">
          Provider issues ({report.errors.length})
        </summary>
        {report.errors.length === 0 ? (
          <p className="mt-2 text-slate-500">No provider failures.</p>
        ) : (
          <ul className="mt-2 space-y-1 text-red-300">
            {report.errors.map((err, idx) => (
              <li key={`${err.provider}-${idx}`}>
                <span className="font-mono">{err.provider}</span>: {err.message}
              </li>
            ))}
          </ul>
        )}
      </details>
    </div>
  )
}
