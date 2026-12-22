import type { ProviderInfo } from "../types"

const TIER_LABELS: Record<string, string> = {
  static: "Static / offline",
  tier1: "Tier 1 · protocol",
  tier2: "Tier 2 · scrape / code",
  tier3: "Tier 3 · dorks / enum",
  tier4: "Tier 4 · paid (opt-in)",
}
const TIERS = ["static", "tier1", "tier2", "tier3", "tier4"]

interface Props {
  providers: ProviderInfo[]
  kind: "phone" | "email"
  disabled: string[]
  enabled: string[]
  activeTiers: string[]
  estimatedCost: number | null
  budget: number
  revealSecrets: boolean
  onToggleProvider: (name: string, enable: boolean) => void
  onToggleTier: (tier: string) => void
  onToggleSecrets: (value: boolean) => void
}

export function ProviderChecklist({
  providers, kind, disabled, enabled, activeTiers, estimatedCost, budget,
  revealSecrets, onToggleProvider, onToggleTier, onToggleSecrets,
}: Props) {
  const relevant = providers.filter((p) => p.kind === kind || p.kind === "both")
  return (
    <details className="rounded-lg border border-slate-800 bg-slate-900/40 p-3 text-xs">
      <summary className="cursor-pointer font-medium text-slate-300">
        Providers &amp; tiers · est. cost {estimatedCost === null ? "—" : estimatedCost} / {budget} units
      </summary>
      <div className="mt-3 flex flex-wrap gap-2">
        {TIERS.map((tier) => (
          <label key={tier} className="flex items-center gap-1.5 rounded border border-slate-800 px-2 py-1 text-slate-300">
            <input
              type="checkbox"
              checked={activeTiers.length === 0 || activeTiers.includes(tier)}
              onChange={() => onToggleTier(tier)}
              className="accent-emerald-500"
            />
            {TIER_LABELS[tier]}
          </label>
        ))}
        <label className="flex items-center gap-1.5 rounded border border-slate-800 px-2 py-1 text-slate-300">
          <input
            type="checkbox"
            checked={revealSecrets}
            onChange={(e) => onToggleSecrets(e.target.checked)}
            className="accent-amber-500"
          />
          Reveal secrets
        </label>
      </div>
      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        {TIERS.map((tier) => {
          const rows = relevant.filter((p) => p.tier === tier)
          if (!rows.length) return null
          return (
            <div key={tier}>
              <h4 className="mb-1 font-semibold uppercase tracking-wide text-slate-500">{TIER_LABELS[tier]}</h4>
              <div className="space-y-1">
                {rows.map((p) => {
                  const checked = (p.enabled || enabled.includes(p.name)) && !disabled.includes(p.name)
                  return (
                    <label key={p.name} className="flex items-center gap-2 rounded border border-slate-800/80 px-2 py-1">
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={(e) => onToggleProvider(p.name, e.target.checked)}
                        className="accent-emerald-500"
                      />
                      <span className="flex-1 truncate font-mono text-slate-200">{p.name}</span>
                      {p.scrape && <span className="text-[10px] text-amber-400">scrape</span>}
                      <span className="text-[10px] text-slate-500">p={p.reliability}</span>
                      {p.cost_units > 0 && <span className="text-[10px] text-sky-400">{p.cost_units}u</span>}
                      {p.reason && <span className="text-[10px] text-slate-600" title={p.reason}>off</span>}
                    </label>
                  )
                })}
              </div>
            </div>
          )
        })}
      </div>
    </details>
  )
}
