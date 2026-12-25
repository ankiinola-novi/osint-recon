import { useState } from "react"
import { replayArtifact } from "../api"

interface Props {
  sha: string
  sidecar: Record<string, unknown> | null
  body: string | null
  onClose: () => void
}

function highlight(text: string): string {
  const escaped = text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
  const trimmed = escaped.trimStart()
  if (trimmed.startsWith("{") || trimmed.startsWith("[")) {
    return escaped
      .replace(/("(?:\\.|[^"\\])*")(\s*:)/g, '<span class="text-sky-300">$1</span>$2')
      .replace(/:\s*("(?:\\.|[^"\\])*")/g, ': <span class="text-emerald-300">$1</span>')
      .replace(/\b(true|false|null|\d+(?:\.\d+)?)\b/g, '<span class="text-amber-300">$1</span>')
  }
  return escaped
    .replace(/(&lt;[^&]+&gt;)/g, '<span class="text-sky-300">$1</span>')
    .replace(/(&quot;[^&]*&quot;)/g, '<span class="text-emerald-300">$1</span>')
}

export function RawViewer({ sha, sidecar, body, onClose }: Props) {
  const [replay, setReplay] = useState<string | null>(null)
  const [tab, setTab] = useState<"body" | "headers" | "replay">("body")
  const headers = (sidecar?.headers as Record<string, unknown>) || {}

  const runReplay = async () => {
    try {
      const out = await replayArtifact(sha)
      setReplay(JSON.stringify(out, null, 2))
      setTab("replay")
    } catch (err) {
      setReplay(String(err))
      setTab("replay")
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-6 print:hidden"
      onClick={onClose}
    >
      <div
        className="max-h-[85vh] w-full max-w-4xl overflow-auto rounded-lg border border-slate-700 bg-slate-950 p-4"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <h3 className="font-mono text-xs text-sky-300">Raw artifact {sha}</h3>
            <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
              {String(sidecar?.bytes ?? "?")} bytes · status {String(sidecar?.status ?? "?")} · {String(sidecar?.elapsed_s ?? "?")}s
            </span>
          </div>
          <div className="flex gap-2 text-xs">
            <button type="button" onClick={() => setTab("body")} className="rounded border border-slate-700 px-2 py-1 text-slate-300">Body</button>
            <button type="button" onClick={() => setTab("headers")} className="rounded border border-slate-700 px-2 py-1 text-slate-300">Headers</button>
            <button type="button" onClick={runReplay} className="rounded border border-emerald-700 px-2 py-1 text-emerald-300">Replay parser</button>
            <button type="button" onClick={onClose} className="text-slate-400">Close</button>
          </div>
        </div>
        <pre className="mb-3 overflow-x-auto rounded bg-slate-900 p-3 font-mono text-[10px] text-slate-400">
          {JSON.stringify({ ...sidecar, headers: undefined }, null, 2)}
        </pre>
        {tab === "body" && (
          <pre
            className="overflow-x-auto whitespace-pre-wrap break-words rounded bg-slate-900 p-3 font-mono text-[11px] text-slate-200"
            dangerouslySetInnerHTML={{ __html: highlight((body ?? "").slice(0, 20000)) }}
          />
        )}
        {tab === "headers" && (
          <table className="w-full font-mono text-[11px]">
            <tbody>
              {Object.entries(headers).map(([k, v]) => (
                <tr key={k} className="border-b border-slate-800">
                  <td className="py-1 pr-3 text-sky-300">{k}</td>
                  <td className="py-1 text-slate-300">{String(v)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {tab === "replay" && (
          <pre className="overflow-x-auto whitespace-pre-wrap rounded bg-slate-900 p-3 font-mono text-[11px] text-emerald-200">
            {replay ?? "Replaying…"}
          </pre>
        )}
      </div>
    </div>
  )
}
