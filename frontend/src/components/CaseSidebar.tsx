import { useEffect, useState } from "react"
import type { FormEvent } from "react"
import {
  addCaseNote,
  addCaseSubject,
  caseBundleUrl,
  createCase,
  getCase,
  getCases,
  getTags,
} from "../api"
import type { CaseItem } from "../api"

function Markdown({ body }: { body: string }) {
  return (
    <div className="space-y-1 text-xs text-slate-300">
      {body.split("\n").map((line, i) => {
        if (line.startsWith("## ")) {
          return <div key={i} className="font-semibold text-sky-300">{line.slice(3)}</div>
        }
        if (line.startsWith("- ")) {
          return <div key={i} className="pl-3">• {line.slice(2)}</div>
        }
        if (!line.trim()) return <div key={i} className="h-1" />
        return <p key={i} className="break-words">{line}</p>
      })}
    </div>
  )
}

export function CaseSidebar({
  currentSubject,
  onSelectSubject,
}: {
  currentSubject: string
  onSelectSubject: (value: string) => void
}) {
  const [cases, setCases] = useState<CaseItem[]>([])
  const [tags, setTags] = useState<Array<{ name: string; color: string }>>([])
  const [tagFilter, setTagFilter] = useState("")
  const [active, setActive] = useState<CaseItem | null>(null)
  const [newCase, setNewCase] = useState("")
  const [noteBody, setNoteBody] = useState("")
  const [subjectToAdd, setSubjectToAdd] = useState(currentSubject)

  const reload = async (tag?: string) => {
    try {
      setCases(await getCases(tag))
      setTags(await getTags())
    } catch { /* backend unavailable */ }
  }
  useEffect(() => { void reload() }, [tagFilter])
  useEffect(() => { setSubjectToAdd(currentSubject) }, [currentSubject])

  const open = async (id: string) => {
    try { setActive(await getCase(id)) } catch { /* ignore */ }
  }
  const create = async (e: FormEvent) => {
    e.preventDefault()
    if (!newCase.trim()) return
    const created = await createCase(newCase.trim())
    setNewCase("")
    await reload(tagFilter)
    await open(created.id)
  }

  return (
    <div className="rounded-lg border border-slate-800 bg-slate-900/40 p-3 text-xs print:hidden">
      <div className="mb-2 flex items-center justify-between">
        <h3 className="font-semibold uppercase tracking-wider text-slate-400">Cases</h3>
        <select
          value={tagFilter}
          onChange={(e) => setTagFilter(e.target.value)}
          className="rounded border border-slate-700 bg-slate-950 px-1.5 py-0.5 text-[11px]"
        >
          <option value="">All tags</option>
          {tags.map((t) => <option key={t.name} value={t.name}>{t.name}</option>)}
        </select>
      </div>
      <form onSubmit={create} className="mb-3 flex gap-1">
        <input
          value={newCase}
          onChange={(e) => setNewCase(e.target.value)}
          placeholder="new case name"
          className="min-w-0 flex-1 rounded border border-slate-700 bg-slate-950 px-2 py-1"
        />
        <button type="submit" className="rounded bg-slate-800 px-2 py-1 text-slate-200">+</button>
      </form>
      <div className="max-h-56 space-y-1 overflow-y-auto">
        {cases.length === 0 && <p className="text-slate-500">No cases yet.</p>}
        {cases.map((c) => (
          <button
            key={c.id}
            type="button"
            onClick={() => void open(c.id)}
            className={`flex w-full items-center justify-between rounded border px-2 py-1 text-left ${
              active?.id === c.id ? "border-emerald-700 bg-emerald-950/30" : "border-slate-800"
            }`}
          >
            <span className="truncate text-slate-200">{c.name}</span>
            <span className="flex items-center gap-1 text-[10px] text-slate-500">
              <span>{c.subject_count} subj</span>
              {c.changed_since_last_run && (
                <span className="rounded bg-amber-900 px-1 text-amber-200">changed</span>
              )}
            </span>
          </button>
        ))}
      </div>
      {active && (
        <div className="mt-3 space-y-2 border-t border-slate-800 pt-3">
          <div className="flex items-center justify-between">
            <span className="font-mono text-sky-300">{active.name}</span>
            <a href={caseBundleUrl(active.id)} className="text-sky-400 underline">bundle.zip</a>
          </div>
          <div className="text-[10px] text-slate-500">
            last run: {active.last_run ? new Date(active.last_run * 1000).toLocaleString() : "never"}
          </div>
          <div className="flex gap-1">
            <input
              value={subjectToAdd}
              onChange={(e) => setSubjectToAdd(e.target.value)}
              placeholder="subject to add"
              className="min-w-0 flex-1 rounded border border-slate-700 bg-slate-950 px-2 py-1"
            />
            <button
              type="button"
              onClick={async () => {
                if (!subjectToAdd.trim()) return
                await addCaseSubject(active.id, subjectToAdd.trim())
                await open(active.id)
              }}
              className="rounded bg-slate-800 px-2 py-1"
            >
              Add
            </button>
          </div>
          <div className="flex flex-wrap gap-1">
            {active.subjects.map((s) => (
              <button
                key={s.id}
                type="button"
                onClick={() => onSelectSubject(s.value)}
                className="rounded border border-slate-700 px-1.5 py-0.5 font-mono text-[10px] text-slate-300"
              >
                {s.value}
              </button>
            ))}
          </div>
          <div className="space-y-1">
            {(active.notes ?? []).map((n) => (
              <div key={n.id} className="rounded border border-slate-800 bg-slate-950 p-2">
                <Markdown body={n.body} />
              </div>
            ))}
          </div>
          <textarea
            value={noteBody}
            onChange={(e) => setNoteBody(e.target.value)}
            placeholder="Markdown note…"
            rows={2}
            className="w-full rounded border border-slate-700 bg-slate-950 p-2"
          />
          <button
            type="button"
            onClick={async () => {
              if (!noteBody.trim()) return
              await addCaseNote(active.id, noteBody)
              setNoteBody("")
              await open(active.id)
            }}
            className="rounded bg-emerald-800 px-2 py-1"
          >
            Save note
          </button>
        </div>
      )}
    </div>
  )
}
