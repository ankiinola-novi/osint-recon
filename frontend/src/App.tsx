import { useEffect, useRef, useState } from "react"
import type { FormEvent } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { cancelJob, clearCache, createJob, dryRun, expandJob, getGraph, getProviders, getRawSidecar } from "./api"
import { ProviderChecklist } from "./components/ProviderChecklist"
import { ResultTabs } from "./components/ResultTabs"
import type { FieldEntry, GraphData, JobProgress, Report } from "./types"

function LoadingSkeleton() {
  return (
    <div className="animate-pulse space-y-3 rounded-lg border border-slate-800 bg-slate-900/50 p-4">
      {[0, 1, 2, 3, 4].map((i) => (
        <div key={i} className="flex items-center gap-4">
          <div className="h-3 w-28 rounded bg-slate-800" />
          <div className="h-3 flex-1 rounded bg-slate-800/70" />
          <div className="h-3 w-16 rounded bg-slate-800" />
        </div>
      ))}
    </div>
  )
}

export default function App() {
  const queryClient = useQueryClient()
  const [subjectType, setSubjectType] = useState<"phone" | "email">("phone")
  const [input, setInput] = useState("")
  const [jobId, setJobId] = useState<string | null>(null)
  const [progress, setProgress] = useState<JobProgress | null>(null)
  const [report, setReport] = useState<Report | null>(null)
  const [liveFields, setLiveFields] = useState<FieldEntry[]>([])
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [noCache, setNoCache] = useState(false)
  const [disabled, setDisabled] = useState<string[]>([])
  const [enabled, setEnabled] = useState<string[]>([])
  const [activeTiers, setActiveTiers] = useState<string[]>([])
  const [revealSecrets, setRevealSecrets] = useState(false)
  const [rawInspect, setRawInspect] = useState<{ sha: string; sidecar: Record<string, unknown> | null; body: string | null } | null>(null)
  const [graph, setGraph] = useState<GraphData | null>(null)
  const eventSourceRef = useRef<EventSource | null>(null)
  const lastEventIdRef = useRef<number>(0)

  const providersQuery = useQuery({ queryKey: ["providers"], queryFn: getProviders, staleTime: 60_000 })

  const submitMutation = useMutation({
    mutationFn: createJob,
    onSuccess: ({ job_id }) => {
      setJobId(job_id)
      setProgress({ job_id, status: "queued", done: 0, total: 0, current_provider: null })
      setReport(null)
      setLiveFields([])
      setError(null)
      setNotice(null)
    },
    onError: (err: Error) => setError(err.message),
  })

  const dryRunMutation = useMutation({
    mutationFn: dryRun,
    onSuccess: (plan) =>
      setNotice(`Dry run: ${plan.providers.filter((p) => p.enabled).length} providers, ${plan.estimated_cost_units} / ${plan.budget} cost units`),
    onError: (err: Error) => setError(err.message),
  })

  const clearMutation = useMutation({
    mutationFn: clearCache,
    onSuccess: (n) => setNotice(`Cleared ${n} cached result(s)`),
  })

  const cancelMutation = useMutation({
    mutationFn: cancelJob,
    onSuccess: () => setNotice("Job cancelled"),
  })

  const expandMutation = useMutation({
    mutationFn: expandJob,
    onSuccess: (res) => setNotice(`Enqueued ${res.enqueued.length} expansion job(s)`),
  })

  useEffect(() => {
    const onKeyDown = (e: globalThis.KeyboardEvent) => {
      if (e.key === "Escape") {
        eventSourceRef.current?.close()
        setInput("")
        setJobId(null)
        setProgress(null)
        setReport(null)
        setLiveFields([])
        setError(null)
        setNotice(null)
      }
    }
    window.addEventListener("keydown", onKeyDown)
    return () => window.removeEventListener("keydown", onKeyDown)
  }, [])

  // Subscribe to SSE with automatic Last-Event-ID replay on reconnect.
  useEffect(() => {
    if (!jobId) return
    const es = new EventSource(`/api/jobs/${jobId}/stream`)
    eventSourceRef.current = es
    es.addEventListener("job.progress", (e) => {
      const msg = e as MessageEvent<string>
      lastEventIdRef.current = Number(msg.lastEventId) || lastEventIdRef.current
      setProgress(JSON.parse(msg.data) as JobProgress)
    })
    es.addEventListener("job.field", (e) => {
      const msg = e as MessageEvent<string>
      lastEventIdRef.current = Number(msg.lastEventId) || lastEventIdRef.current
      const data = JSON.parse(msg.data) as { field: FieldEntry; provider: string }
      setLiveFields((prev) => [...prev.filter((f) => f.key !== data.field.key), data.field])
    })
    es.addEventListener("job.error", (e) => {
      const msg = e as MessageEvent<string>
      lastEventIdRef.current = Number(msg.lastEventId) || lastEventIdRef.current
      const data = JSON.parse(msg.data) as { provider: string; message: string }
      setProgress((prev) => prev ? { ...prev, current_provider: `error: ${data.provider}` } : prev)
    })
    es.addEventListener("job.summary", (e) => {
      const msg = e as MessageEvent<string>
      const data = JSON.parse(msg.data) as { report: Report }
      setReport(data.report)
      void getGraph().then(setGraph).catch(() => undefined)
    })
    es.addEventListener("job.done", () => {
      es.close()
      void getGraph().then(setGraph).catch(() => undefined)
    })
    es.onerror = () => {
      // EventSource reconnects automatically with Last-Event-ID; replay fills gaps.
    }
    return () => {
      es.close()
    }
  }, [jobId])

  const payload = () => ({
    subjectType,
    subjectValue: input.trim(),
    disabledProviders: disabled,
    enabledProviders: enabled,
    tiers: activeTiers,
    revealSecrets,
    noCache,
  })

  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (!input.trim()) return
    submitMutation.mutate(payload())
  }

  const toggleProvider = (name: string, enable: boolean) => {
    setDisabled((prev) => (enable ? prev.filter((n) => n !== name) : [...prev, name]))
    setEnabled((prev) => (enable ? [...new Set([...prev, name])] : prev.filter((n) => n !== name)))
  }

  const toggleTier = (tier: string) => {
    setActiveTiers((prev) => {
      if (prev.length === 0) return ["static", "tier1", "tier2", "tier3", "tier4"].filter((t) => t !== tier)
      return prev.includes(tier) ? prev.filter((t) => t !== tier) : [...prev, tier]
    })
  }

  const inspectRaw = async (sha: string) => {
    const sidecar = await getRawSidecar(sha).catch(() => null)
    const resp = await fetch(`/api/raw/${sha}`)
    const body = await resp.text().catch(() => null)
    setRawInspect({ sha, sidecar, body: body?.slice(0, 8000) ?? null })
  }

  const running = !!jobId && progress?.status !== "done" && progress?.status !== "cancelled" && progress?.status !== "failed"
  const percent = progress && progress.total > 0 ? Math.round((progress.done / progress.total) * 100) : 0
  const displayedReport: Report | null = report ?? (liveFields.length ? {
    fields: liveFields,
    sources: [],
    errors: [],
    evidence: [],
    changes: [],
    generated_at: new Date().toISOString(),
    ...(subjectType === "phone" ? { e164: input } : { email: input }),
  } : null)

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <div className="mx-auto max-w-6xl px-6 py-8">
        <header className="mb-8 flex flex-wrap items-center justify-between gap-4 border-b border-slate-800 pb-4">
          <div>
            <h1 className="text-xl font-semibold tracking-tight">OSINT Recon · Deep</h1>
            <p className="text-xs text-slate-500">
              Local-first async recon · per-field evidence ledger · raw archive · no fabricated values
            </p>
          </div>
          <div className="flex gap-2 print:hidden">
            <button type="button" onClick={() => dryRunMutation.mutate(payload())} className="rounded border border-slate-800 bg-slate-900 px-3 py-1.5 text-xs text-slate-300">
              Dry run
            </button>
            <button type="button" onClick={() => clearMutation.mutate()} className="rounded border border-slate-800 bg-slate-900 px-3 py-1.5 text-xs text-slate-300">
              Clear cache
            </button>
          </div>
        </header>

        <div className="mb-6 flex gap-2 print:hidden" role="tablist">
          {(["phone", "email"] as const).map((name) => (
            <button
              key={name}
              type="button"
              role="tab"
              aria-selected={subjectType === name}
              onClick={() => { setSubjectType(name); setInput(""); setJobId(null); setReport(null); setLiveFields([]); setProgress(null) }}
              className={`rounded-md px-4 py-2 text-sm font-medium capitalize ${subjectType === name ? "bg-slate-800 text-slate-100" : "text-slate-500"}`}
            >
              {name}
            </button>
          ))}
        </div>

        <form onSubmit={submit} className="space-y-3 print:hidden">
          <div className="flex gap-2">
            <input
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder={subjectType === "phone" ? "+923001234567 or 03001234567" : "user@example.com"}
              aria-label={subjectType === "phone" ? "Phone number" : "Email address"}
              className="w-full rounded-md border border-slate-700 bg-slate-900 px-3 py-2 font-mono text-sm text-slate-100 placeholder:text-slate-600 focus:border-emerald-600 focus:outline-none"
            />
            <button type="submit" disabled={submitMutation.isPending || !input.trim()} className="shrink-0 rounded-md bg-emerald-700 px-5 py-2 text-sm font-medium text-white hover:bg-emerald-600 disabled:opacity-50">
              Recon
            </button>
          </div>
          <div className="flex flex-wrap items-center gap-4 text-xs text-slate-400">
            <label className="flex items-center gap-1.5">
              <input type="checkbox" checked={noCache} onChange={(e) => setNoCache(e.target.checked)} className="accent-emerald-500" />
              Bypass cache
            </label>
            <span className="text-slate-600">Enter submits · Esc clears</span>
          </div>
          <ProviderChecklist
            providers={providersQuery.data?.providers ?? []}
            kind={subjectType}
            disabled={disabled}
            enabled={enabled}
            activeTiers={activeTiers}
            estimatedCost={dryRunMutation.data?.estimated_cost_units ?? null}
            budget={providersQuery.data?.budget ?? 20}
            revealSecrets={revealSecrets}
            onToggleProvider={toggleProvider}
            onToggleTier={toggleTier}
            onToggleSecrets={setRevealSecrets}
          />
        </form>

        {running && progress && (
          <div className="mt-5 rounded-lg border border-slate-800 bg-slate-900/60 p-4 print:hidden">
            <div className="mb-2 flex items-center justify-between text-xs">
              <span className="font-mono text-slate-200">
                {progress.current_provider ?? "queued"} · {progress.done}/{progress.total} providers
              </span>
              <div className="flex items-center gap-3">
                <span>{percent}%</span>
                <button type="button" onClick={() => cancelMutation.mutate(jobId!)} className="rounded border border-rose-800 px-2 py-0.5 text-rose-300">
                  Cancel
                </button>
              </div>
            </div>
            <div className="h-2 overflow-hidden rounded bg-slate-800">
              <div className="h-full bg-emerald-500 transition-all" style={{ width: `${percent}%` }} />
            </div>
          </div>
        )}

        <div className="mt-6 space-y-4">
          {notice && <p className="text-xs text-slate-400 print:hidden">{notice}</p>}
          {error && <div className="rounded-lg border border-red-900 bg-red-950/40 p-4 text-sm text-red-300 print:hidden">{error}</div>}
          {running && !displayedReport && <LoadingSkeleton />}
          {displayedReport && <ResultTabs report={displayedReport} graph={graph} onInspect={inspectRaw} />}
          {report && (
            <div className="flex flex-wrap gap-2 print:hidden">
              <button type="button" onClick={() => expandMutation.mutate(jobId!)} className="rounded border border-slate-700 px-3 py-1 text-xs text-slate-300">
                Expand graph (+1 depth)
              </button>
              <a href="/api/graph/graphml" className="rounded border border-slate-700 px-3 py-1 text-xs text-slate-300">GraphML</a>
              <a href={`/api/jobs/${jobId}/explain`} className="rounded border border-slate-700 px-3 py-1 text-xs text-slate-300">Explain (JSON)</a>
            </div>
          )}
        </div>
      </div>

      {rawInspect && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-6 print:hidden" onClick={() => setRawInspect(null)}>
          <div className="max-h-[80vh] w-full max-w-3xl overflow-auto rounded-lg border border-slate-700 bg-slate-950 p-4" onClick={(e) => e.stopPropagation()}>
            <div className="mb-3 flex items-center justify-between">
              <h3 className="font-mono text-xs text-sky-300">Raw artifact {rawInspect.sha}</h3>
              <button type="button" onClick={() => setRawInspect(null)} className="text-xs text-slate-400">Close</button>
            </div>
            <pre className="mb-3 overflow-x-auto rounded bg-slate-900 p-3 text-[11px] text-slate-400">
              {JSON.stringify(rawInspect.sidecar, null, 2)}
            </pre>
            <pre className="overflow-x-auto whitespace-pre-wrap rounded bg-slate-900 p-3 text-[11px] text-slate-200">
              {rawInspect.body}
            </pre>
          </div>
        </div>
      )}
    </div>
  )
}
