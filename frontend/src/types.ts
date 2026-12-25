export type LookupKind = "phone" | "email"

export interface EvidenceContribution {
  provider: string
  value: unknown
  reliability: number
  weight: number
  half_life_days: number
  age_days: number
  decay_factor: number
  cache_factor: number
  log_odds: number
  contribution: number
  timestamp: string
  from_cache: boolean
  artifact_sha256: string | null
}

export interface FieldResult {
  key: string
  value: unknown
  confidence: number
  source: string
  timestamp: string
  from_cache: boolean
  half_life_days: number | null
  reliability: number | null
  weight: number
  artifact_sha256: string | null
  sensitive: boolean
}

export interface FieldCandidate {
  key: string
  value: unknown
  confidence: number
  source: string
  timestamp: string
  from_cache: boolean
  half_life_days: number | null
  reliability: number | null
  weight: number
  artifact_sha256: string | null
  sensitive: boolean
  weight_score: number
}

export interface FieldEntry {
  key: string
  value: unknown
  confidence: number
  score: number
  source: string | null
  timestamp: string | null
  from_cache: boolean
  contradiction: boolean
  contradicting_values: unknown[]
  candidates: FieldCandidate[]
  evidence: EvidenceContribution[]
}

export interface ProviderError {
  provider: string
  message: string
  timestamp: string
  status?: string
}

export interface Change {
  field: string
  before: unknown
  after: unknown
  direction: "added" | "removed" | "changed"
}

export interface Report {
  [key: string]: unknown
  e164?: string
  email?: string
  sources: string[]
  errors: ProviderError[]
  fields: FieldEntry[]
  evidence: EvidenceContribution[]
  changes: Change[]
  generated_at: string
}

export interface ProviderInfo {
  name: string
  kind: "phone" | "email" | "both"
  tier: "static" | "tier1" | "tier2" | "tier3" | "tier4"
  cost_class: "free" | "free_tier" | "paid"
  reliability: number
  cost_units: number
  requires_key: boolean
  experimental: boolean
  scrape: boolean
  weight: number
  declared_fields: string[]
  enabled: boolean
  reason: string | null
}

export interface ProvidersResponse {
  providers: ProviderInfo[]
  tiers: Record<string, boolean>
  budget: number
}

export interface JobProgress {
  job_id: string
  status: string
  done: number
  total: number
  current_provider: string | null
  cost_units?: number
}

export interface GraphNode {
  id: string
  type: string
  value: string
  confidence: number
  source: string | null
}

export interface GraphEdge {
  id: string
  source_id: string
  target_id: string
  relation: string
  confidence: number
}

export interface GraphData {
  nodes: GraphNode[]
  edges: GraphEdge[]
  mermaid: string
}
