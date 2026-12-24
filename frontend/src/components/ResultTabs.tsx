import { useState } from "react"
import type { Change, EvidenceContribution, FieldEntry, FieldCandidate, Report } from "../types"
import { GraphCanvas } from "./GraphCanvas"
import type { GraphData } from "../types"

type ResultTab = "Identity" | "Network" | "Presence" | "Accounts" | "Breaches" | "Pastes" | "Graph" | "Changes" | "Evidence"
const TABS: ResultTab[] = ["Identity", "Network", "Presence", "Accounts", "Breaches", "Pastes", "Graph", "Changes", "Evidence"]

const GROUP_KEYS: Record<string, Set<string>> = {
  Identity: new Set([
    "e164", "email", "normalized", "valid", "possible", "syntax_valid", "country_code",
    "region_code", "region_name", "carrier_offline", "carrier", "carrier_prefix_history",
    "ported_likely", "line_type", "technology", "mcc_mnc", "msisdn_length", "all_format_variants",
    "local_part", "domain", "plus_tag", "dot_trick", "googlemail_equiv", "role_account",
    "disposable", "free_provider", "mx_provider", "name_candidates", "tenant", "tenant_org_name",
    "tenant_namespace_type", "tenant_federation_brand", "google_workspace", "pgp", "pgp_uids", "wkd",
    "github", "github_commits", "github_user", "github_username", "whatsapp_name",
    "telegram_first_name", "telegram_last_name", "verifier", "best_call_window", "neighbor_range",
  ]),
  Network: new Set([
    "timezones", "mx", "spf", "dmarc", "bimi", "dkim_selectors_probed", "autodiscover_present",
    "smtp", "smtp_status", "catch_all", "hlr", "pta_status", "wkd", "ct_logs", "ct_subdomains",
  ]),
  Presence: new Set([
    "whatsapp", "whatsapp_registered", "whatsapp_about", "whatsapp_business",
    "whatsapp_business_category", "whatsapp_photo_hash", "telegram", "signal", "viber", "imo",
    "tags", "spam_score", "address_fragments", "gravatar", "gravatar_present", "gravatar_display_name",
    "dork_hits", "dork_hit_count", "olx_listings", "listings", "scrape_status",
  ]),
  Accounts: new Set(["account_hits", "account_enum_details", "holehe_hits", "code_hits"]),
  Breaches: new Set(["breach_hits", "breaches"]),
  Pastes: new Set(["pastes"]),
}

function groupFor(key: string): string {
  for (const [group, keys] of Object.entries(GROUP_KEYS)) {
    if (keys.has(key)) return group
  }
  return "Identity"
}

export function formatValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "not found"
  if (Array.isArray(value)) return value.length ? value.map(formatValue).join(", ") : "not found"
  if (typeof value === "object") return JSON.stringify(value)
  return String(value)
}

function pillClass(confidence: number): string {
  if (confidence < 50) return "bg-red-950 text-red-300 border-red-800"
  if (confidence < 80) return "bg-amber-950 text-amber-300 border-amber-800"
  return "bg-emerald-950 text-emerald-300 border-emerald-800"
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

function SourceChip({ candidate, onInspect }: { candidate: FieldCandidate | EvidenceContribution; onInspect: (sha: string) => void }) {
  const sha = candidate.artifact_sha256
  const name = "provider" in candidate ? candidate.provider : candidate.source
  return (
    <button
      type="button"
      onClick={() => sha && onInspect(sha)}
      disabled={!sha}
      title={sha ? `View raw artifact ${sha}` : "No archived raw artifact"}
      className={`rounded border px-1.5 py-0.5 font-mono text-[10px] ${
        sha
          ? "border-sky-800 bg-sky-950/60 text-sky-300 hover:bg-sky-900"
          : "border-slate-800 bg-slate-900 text-slate-500"
      }`}
    >
      {name}{sha ? " · raw" : ""}
    </button>
  )
}

function FieldRow({ entry, onInspect }: { entry: FieldEntry; onInspect: (sha: string) => void }) {
  const primary: FieldCandidate | EvidenceContribution | null = entry.evidence[0] ?? entry.candidates[0] ?? null
  return (
    <div className="grid grid-cols-[minmax(8rem,12rem)_1fr_auto] items-start gap-3 border-b border-slate-800/80 py-2 last:border-0">
      <span className="font-mono text-xs text-slate-400">
        {entry.key}
        {entry.contradiction && (
          <span className="ml-1 rounded bg-rose-900 px-1 py-0.5 text-[9px] text-rose-200" title="Providers disagree">
            ! conflict
          </span>
        )}
      </span>
      <div className="min-w-0 text-sm text-slate-100">
        <span className="break-words">{formatValue(entry.value)}</span>
        {entry.contradiction && entry.contradicting_values.length > 0 && (
          <div className="mt-1 text-[11px] text-rose-300">
            Competing: {entry.contradicting_values.map(formatValue).join(" | ")}
          </div>
        )}
      </div>
      <div className="flex flex-wrap items-center justify-end gap-2 text-xs">
        <span className={`rounded border px-1.5 py-0.5 font-mono font-medium ${pillClass(entry.confidence)}`}>
          {entry.confidence}
        </span>
        {primary ? <SourceChip candidate={primary} onInspect={onInspect} /> : <span className="font-mono text-slate-500">—</span>}
        <span className="w-16 text-right text-slate-500">{relativeTime(entry.timestamp)}</span>
        {entry.from_cache && <span className="rounded bg-slate-800 px-1 py-0.5 font-mono text-[10px] text-slate-400">cache</span>}
      </div>
    </div>
  )
}

function buildMarkdown(report: Report): string {
  const esc = (v: string) => v.replace(/\|/g, "\\|").replace(/\n/g, " ")
  return [
    "# OSINT Recon report",
    "",
    `- Generated: ${report.generated_at}`,
    `- Identifier: ${report.e164 ?? report.email ?? "unknown"}`,
    `- Sources: ${(report.sources ?? []).join(", ") || "none"}`,
    "",
    "## Fields",
    "| Field | Value | Confidence | Source | Timestamp |",
    "| --- | --- | --- | --- | --- |",
    ...(report.fields ?? []).map((f) =>
      `| ${esc(f.key)} | ${esc(formatValue(f.value))} | ${f.confidence} | ${esc(f.source ?? "—")} | ${esc(f.timestamp ?? "—")} |`,
    ),
    "",
    "## Provider issues",
    ...(report.errors ?? []).map((e) => `- **${esc(e.provider)}**: ${esc(e.message)}`),
    "",
    "## Appendix: JSON",
    "```json",
    JSON.stringify(report, null, 2),
    "```",
  ].join("\n")
}

interface Props {
  report: Report
  graph: GraphData | null
  onInspect: (sha: string) => void
}

export function ResultTabs({ report, graph, onInspect }: Props) {
  const [active, setActive] = useState<ResultTab>("Identity")
  const [copied, setActiveCopied] = useState(false)

  const fields = report.fields ?? []
  const grouped: Record<string, FieldEntry[]> = {}
  for (const entry of fields) {
    const group = groupFor(entry.key)
    ;(grouped[group] ??= []).push(entry)
  }
  const changes: Change[] = report.changes ?? []
  const evidence = report.evidence ?? []

  const copyJson = async () => {
    await navigator.clipboard.writeText(JSON.stringify(report, null, 2))
    setActiveCopied(true)
    window.setTimeout(() => setActiveCopied(false), 1800)
  }
  const download = () => {
    const identifier = String(report.e164 ?? report.email ?? "report").replace(/[^a-zA-Z0-9._-]/g, "_")
    const blob = new Blob([buildMarkdown(report)], { type: "text/markdown;charset=utf-8" })
    const url = URL.createObjectURL(blob)
    const link = document.createElement("a")
    link.href = url
    link.download = `osint-${identifier}-${Date.now()}.md`
    link.click()
    URL.revokeObjectURL(url)
  }

  return (
    <div className="space-y-4 print:text-black">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-1 print:hidden">
          {TABS.map((tab) => (
            <button
              key={tab}
              type="button"
              onClick={() => setActive(tab)}
              className={`rounded px-2.5 py-1 text-xs font-medium ${
                active === tab ? "bg-slate-800 text-slate-100" : "text-slate-500 hover:text-slate-300"
              }`}
            >
              {tab}
            </button>
          ))}
        </div>
        <div className="flex gap-2 print:hidden">
          <button type="button" onClick={copyJson} className="rounded border border-slate-700 bg-slate-900 px-3 py-1 text-xs text-slate-200">
            {copied ? "Copied!" : "Copy as JSON"}
          </button>
          <button type="button" onClick={download} className="rounded border border-slate-700 bg-slate-900 px-3 py-1 text-xs text-slate-200">
            Download report
          </button>
          <button type="button" onClick={() => window.print()} className="rounded border border-slate-700 bg-slate-900 px-3 py-1 text-xs text-slate-200">
            Print
          </button>
        </div>
      </div>

      {active === "Graph" ? (
        graph ? <GraphCanvas data={graph} /> : <p className="text-sm text-slate-500">Loading graph…</p>
      ) : active === "Changes" ? (
        <section className="rounded-lg border border-slate-800 bg-slate-900/50 p-4">
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-400">
            {report.changed_since
              ? `Changed since ${new Date(String(report.changed_since)).toLocaleString()}`
              : "Changed since previous run"}
          </h3>
          {changes.length === 0 ? (
            <p className="text-sm text-slate-500">No changes (first run or identical snapshot).</p>
          ) : (
            <ul className="space-y-2 text-sm">
              {changes.map((c) => (
                <li key={c.field} className="rounded border border-slate-800 p-2">
                  <span className="font-mono text-sky-300">{c.field}</span>
                  <span className="mx-2 text-slate-500">[{c.direction}]</span>
                  <span className="text-slate-400">{formatValue(c.before)}</span>
                  <span className="mx-2 text-slate-500">→</span>
                  <span className="text-emerald-300">{formatValue(c.after)}</span>
                </li>
              ))}
            </ul>
          )}
        </section>
      ) : active === "Evidence" ? (
        <section className="rounded-lg border border-slate-800 bg-slate-900/50 p-4">
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-400">
            Evidence ledger (log-odds contributions)
          </h3>
          {evidence.length === 0 ? (
            <p className="text-sm text-slate-500">No evidence recorded.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left font-mono text-[11px]">
                <thead className="text-slate-500">
                  <tr><th className="py-1">Value</th><th>Provider</th><th>Prior</th><th>Decay</th><th>Cache</th><th>Log-odds</th><th>Raw</th></tr>
                </thead>
                <tbody>
                  {evidence.map((ev, i) => (
                    <tr key={i} className="border-t border-slate-800/70">
                      <td className="max-w-[16rem] truncate py-1 text-slate-300">{formatValue(ev.value)}</td>
                      <td className="text-sky-300">{ev.provider}</td>
                      <td>{ev.reliability}</td>
                      <td>{ev.decay_factor}</td>
                      <td>{ev.cache_factor}</td>
                      <td className={ev.contribution >= 0 ? "text-emerald-300" : "text-rose-300"}>{ev.contribution}</td>
                      <td><SourceChip candidate={ev} onInspect={onInspect} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      ) : (
        <div className="space-y-4">
          {(active === "Identity" || active === "Network" || active === "Presence") &&
            (grouped[active] ?? []).length > 0 && (
              <section className="rounded-lg border border-slate-800 bg-slate-900/50 p-4">
                <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-400">{active}</h3>
                {(grouped[active] ?? []).map((entry) => (
                  <FieldRow key={entry.key} entry={entry} onInspect={onInspect} />
                ))}
              </section>
            )}
          {(active === "Accounts" || active === "Breaches" || active === "Pastes") && (
            <section className="rounded-lg border border-slate-800 bg-slate-900/50 p-4">
              <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-400">{active}</h3>
              {(grouped[active] ?? []).length ? (
                (grouped[active] ?? []).map((entry) => (
                  <FieldRow key={entry.key} entry={entry} onInspect={onInspect} />
                ))
              ) : (
                <p className="text-sm text-slate-500">not found</p>
              )}
            </section>
          )}
          {fields.length === 0 && (
            <div className="rounded-lg border border-dashed border-slate-700 p-6 text-center text-sm text-slate-400">
              No fields returned. Absence of data is a valid result.
            </div>
          )}
        </div>
      )}

      <details className="rounded-lg border border-slate-800 bg-slate-900/40 p-3 text-xs print:hidden">
        <summary className="cursor-pointer text-slate-400">Provider issues ({(report.errors ?? []).length})</summary>
        {(report.errors ?? []).length === 0 ? (
          <p className="mt-2 text-slate-500">No provider failures.</p>
        ) : (
          <ul className="mt-2 space-y-1 text-red-300">
            {(report.errors ?? []).map((err, idx) => (
              <li key={`${err.provider}-${idx}`}>
                <span className="font-mono">{err.provider}</span> [{err.status ?? "failed"}]: {err.message}
              </li>
            ))}
          </ul>
        )}
      </details>
    </div>
  )
}
