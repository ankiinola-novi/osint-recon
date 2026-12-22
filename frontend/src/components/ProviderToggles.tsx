import type { LookupKind, ProviderInfo } from "../types"

interface Props {
  providers: ProviderInfo[]
  kind: LookupKind
  disabled: string[]
  onToggle: (name: string, enable: boolean) => void
}

export function ProviderToggles({ providers, kind, disabled, onToggle }: Props) {
  const relevant = providers.filter((p) => p.kind === kind || p.kind === "both")
  if (relevant.length === 0) return null

  return (
    <details className="rounded-lg border border-slate-800 bg-slate-900/40 p-3 text-xs">
      <summary className="cursor-pointer font-medium text-slate-300">
        Providers ({relevant.filter((p) => p.enabled && !disabled.includes(p.name)).length}/
        {relevant.length} enabled)
      </summary>
      <div className="mt-3 grid gap-2 sm:grid-cols-2">
        {relevant.map((provider) => {
          const checked = provider.enabled && !disabled.includes(provider.name)
          return (
            <label
              key={provider.name}
              className={`flex items-start gap-2 rounded border p-2 ${
                checked
                  ? "border-slate-700 bg-slate-900"
                  : "border-slate-800 bg-slate-950 text-slate-500"
              }`}
            >
              <input
                type="checkbox"
                checked={checked}
                onChange={(e) => onToggle(provider.name, e.target.checked)}
                className="mt-0.5 accent-emerald-500"
              />
              <span className="min-w-0">
                <span className="block font-mono text-slate-200">{provider.name}</span>
                <span className="text-[11px] text-slate-500">
                  {provider.cost_class}
                  {provider.experimental ? " · experimental" : ""}
                  {provider.reason ? ` · ${provider.reason}` : ""}
                </span>
              </span>
            </label>
          )
        })}
      </div>
    </details>
  )
}
