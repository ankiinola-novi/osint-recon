import { useState } from "react"
import type { FormEvent } from "react"
import { getPresets, savePreset } from "../api"

interface Props {
  preset: string
  tiers: string[]
  onSelect: (preset: string, tiers: string[]) => void
}

const BUILTIN: Record<string, string[]> = {
  quick: ["static"],
  full: ["static", "tier1", "tier2"],
  deep: ["static", "tier1", "tier2", "tier3", "tier4"],
}

export function PresetBar({ preset, tiers, onSelect }: Props) {
  const [custom, setCustom] = useState<Record<string, string[]>>({})
  const [saving, setSaving] = useState(false)
  const [newName, setNewName] = useState("")

  const loadCustom = async () => {
    try {
      const all = await getPresets()
      const rest: Record<string, string[]> = {}
      for (const [name, cfg] of Object.entries(all)) {
        if (!BUILTIN[name]) rest[name] = cfg.tiers
      }
      setCustom(rest)
    } catch { /* keep built-in presets */ }
  }

  const save = async (e: FormEvent) => {
    e.preventDefault()
    if (!newName.trim()) return
    try {
      await savePreset(newName.trim(), tiers)
      await loadCustom()
      onSelect(newName.trim(), tiers)
      setNewName("")
      setSaving(false)
    } catch { /* ignore save errors */ }
  }

  return (
    <div className="flex flex-wrap items-center gap-2 text-xs print:hidden">
      <span className="text-slate-500">Preset</span>
      {Object.keys(BUILTIN).map((name) => (
        <button
          key={name}
          type="button"
          onClick={() => onSelect(name, BUILTIN[name])}
          className={`rounded border px-2.5 py-1 capitalize ${
            preset === name
              ? "border-emerald-600 bg-emerald-950 text-emerald-200"
              : "border-slate-800 bg-slate-900 text-slate-400"
          }`}
        >
          {name}
        </button>
      ))}
      {Object.entries(custom).map(([name, customTiers]) => (
        <button
          key={name}
          type="button"
          onClick={() => onSelect(name, customTiers)}
          className={`rounded border px-2.5 py-1 ${
            preset === name
              ? "border-sky-600 bg-sky-950 text-sky-200"
              : "border-slate-800 bg-slate-900 text-slate-400"
          }`}
        >
          {name}
        </button>
      ))}
      <button
        type="button"
        onClick={() => { setSaving((s) => !s); void loadCustom() }}
        className="rounded border border-slate-800 px-2 py-1 text-slate-500 hover:text-slate-300"
      >
        + custom
      </button>
      {saving && (
        <form onSubmit={save} className="flex items-center gap-1">
          <input
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            placeholder="preset name"
            className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs"
          />
          <button type="submit" className="rounded bg-slate-800 px-2 py-1 text-slate-200">Save</button>
        </form>
      )}
    </div>
  )
}
