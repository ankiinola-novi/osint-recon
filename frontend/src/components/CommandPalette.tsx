import { useEffect, useState } from "react"
import type { FormEvent } from "react"

interface Props {
  open: boolean
  onClose: () => void
  preset: string
  onPreset: (name: string, tiers: string[]) => void
  revealSecrets: boolean
  onToggleSecrets: () => void
  onJump: (value: string) => void
  onExport: (format: string) => void
  onCancel: () => void
  hasJob: boolean
}

const PRESETS: Record<string, string[]> = {
  quick: ["static"],
  full: ["static", "tier1", "tier2"],
  deep: ["static", "tier1", "tier2", "tier3", "tier4"],
}

export function CommandPalette({
  open, onClose, preset, onPreset, revealSecrets, onToggleSecrets,
  onJump, onExport, onCancel, hasJob,
}: Props) {
  const [query, setQuery] = useState("")
  useEffect(() => { if (open) setQuery("") }, [open])

  if (!open) return null
  const actions = [
    {
      label: `Jump to subject: ${query}`,
      hint: "submit lookup",
      run: () => { if (query.trim()) onJump(query.trim()) },
    },
    ...Object.entries(PRESETS).map(([name, tiers]) => ({
      label: `Preset: ${name}${preset === name ? " (active)" : ""}`,
      hint: "switch tiers",
      run: () => onPreset(name, tiers),
    })),
    {
      label: `${revealSecrets ? "Hide" : "Reveal"} secrets`,
      hint: "toggle",
      run: onToggleSecrets,
    },
    ...["json", "md", "csv", "graphml", "obsidian"].map((fmt) => ({
      label: `Export as ${fmt}`,
      hint: "download",
      run: () => onExport(fmt),
    })),
    ...(hasJob ? [{ label: "Cancel current job", hint: "delete", run: onCancel }] : []),
  ].filter((a) => !query || a.label.toLowerCase().includes(query.toLowerCase()))

  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (actions[0]) { actions[0].run(); onClose() }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/70 pt-24 print:hidden" onClick={onClose}>
      <div className="w-full max-w-lg rounded-lg border border-slate-700 bg-slate-950 p-3" onClick={(e) => e.stopPropagation()}>
        <form onSubmit={submit}>
          <input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Type a subject or command… (Esc to close)"
            className="w-full rounded border border-slate-700 bg-slate-900 px-3 py-2 font-mono text-sm text-slate-100 focus:border-emerald-600 focus:outline-none"
          />
        </form>
        <div className="mt-2 max-h-72 space-y-1 overflow-y-auto">
          {actions.map((a, i) => (
            <button
              key={`${a.label}-${i}`}
              type="button"
              onClick={() => { a.run(); onClose() }}
              className="flex w-full items-center justify-between rounded px-2 py-1.5 text-left text-xs text-slate-200 hover:bg-slate-800"
            >
              <span>{a.label}</span>
              <span className="text-[10px] text-slate-500">{a.hint}</span>
            </button>
          ))}
        </div>
      </div>
    </div>
  )
}
