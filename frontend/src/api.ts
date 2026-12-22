import type { GraphData, JobProgress, ProvidersResponse, Report } from "./types"

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: { "Content-Type": "application/json", ...init?.headers },
  })
  const body = await response.json().catch(() => ({}))
  if (!response.ok) {
    const detail = typeof body.detail === "string" ? body.detail : `HTTP ${response.status}`
    throw new Error(detail)
  }
  return body as T
}

export interface JobRequest {
  subjectType: "phone" | "email"
  subjectValue: string
  disabledProviders: string[]
  enabledProviders: string[]
  tiers: string[]
  revealSecrets: boolean
  noCache: boolean
}

export async function createJob(payload: JobRequest): Promise<{ job_id: string; status: string }> {
  return request("/api/jobs", {
    method: "POST",
    body: JSON.stringify({
      subject_type: payload.subjectType,
      subject_value: payload.subjectValue,
      disabled_providers: payload.disabledProviders,
      enabled_providers: payload.enabledProviders,
      tiers: payload.tiers,
      reveal_secrets: payload.revealSecrets,
      no_cache: payload.noCache,
    }),
  })
}

export async function dryRun(payload: JobRequest): Promise<{
  estimated_cost_units: number
  budget: number
  providers: Array<{ provider: string; tier: string; cost_units: number; enabled: boolean; reason: string | null }>
}> {
  return request("/api/jobs/dry-run", {
    method: "POST",
    body: JSON.stringify({
      subject_type: payload.subjectType,
      subject_value: payload.subjectValue,
      disabled_providers: payload.disabledProviders,
      enabled_providers: payload.enabledProviders,
      tiers: payload.tiers,
    }),
  })
}

export async function cancelJob(jobId: string): Promise<void> {
  await request(`/api/jobs/${jobId}`, { method: "DELETE" })
}

export async function resumeJob(jobId: string): Promise<void> {
  await request(`/api/jobs/${jobId}/resume`, { method: "POST" })
}

export async function getJob(jobId: string): Promise<JobProgress> {
  return request(`/api/jobs/${jobId}`)
}

export async function getReport(jobId: string): Promise<{ report: Report; cost_units: number }> {
  return request(`/api/jobs/${jobId}/report`)
}

export async function getExplain(jobId: string): Promise<Record<string, unknown>> {
  return request(`/api/jobs/${jobId}/explain`)
}

export async function getProviders(): Promise<ProvidersResponse> {
  return request("/api/providers")
}

export async function getGraph(): Promise<GraphData> {
  return request("/api/graph")
}

export async function expandJob(jobId: string): Promise<{ enqueued: string[] }> {
  return request(`/api/jobs/${jobId}/expand`, { method: "POST" })
}

export async function clearCache(): Promise<number> {
  const data = await request<{ cleared: number }>("/api/cache/clear", { method: "POST" })
  return data.cleared
}

export async function getRawSidecar(sha: string): Promise<Record<string, unknown>> {
  return request(`/api/raw/${sha}/sidecar`)
}
