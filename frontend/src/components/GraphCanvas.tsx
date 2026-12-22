import { useEffect, useRef } from "react"
import type { GraphData, GraphNode } from "../types"

const COLORS: Record<string, string> = {
  phone: "#34d399",
  email: "#60a5fa",
  name: "#f472b6",
  username: "#fbbf24",
  domain: "#a78bfa",
  org: "#f87171",
  url: "#94a3b8",
  site_account: "#38bdf8",
}

interface Point {
  x: number
  y: number
  vx: number
  vy: number
}

export function GraphCanvas({ data }: { data: GraphData }) {
  const canvasRef = useRef<HTMLCanvasElement>(null)

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas || data.nodes.length === 0) return
    const ctx = canvas.getContext("2d")
    if (!ctx) return
    const width = (canvas.width = 820)
    const height = (canvas.height = 420)
    const index = new Map<string, number>()
    data.nodes.forEach((n, i) => index.set(n.id, i))
    const pts: Point[] = data.nodes.map((_, i) => {
      const angle = (i / Math.max(1, data.nodes.length)) * Math.PI * 2
      return { x: width / 2 + Math.cos(angle) * 130, y: height / 2 + Math.sin(angle) * 100, vx: 0, vy: 0 }
    })

    let frame = 0
    const tick = () => {
      // Repulsion
      for (let i = 0; i < pts.length; i++) {
        for (let j = i + 1; j < pts.length; j++) {
          const dx = pts[i].x - pts[j].x || 0.1
          const dy = pts[i].y - pts[j].y || 0.1
          const dist2 = dx * dx + dy * dy + 1
          const force = 2200 / dist2
          pts[i].vx += (dx / Math.sqrt(dist2)) * force
          pts[i].vy += (dy / Math.sqrt(dist2)) * force
          pts[j].vx -= (dx / Math.sqrt(dist2)) * force
          pts[j].vy -= (dy / Math.sqrt(dist2)) * force
        }
      }
      // Springs
      for (const edge of data.edges) {
        const a = index.get(edge.source_id)
        const b = index.get(edge.target_id)
        if (a === undefined || b === undefined) continue
        const dx = pts[b].x - pts[a].x
        const dy = pts[b].y - pts[a].y
        const dist = Math.sqrt(dx * dx + dy * dy) || 1
        const force = (dist - 110) * 0.008
        pts[a].vx += (dx / dist) * force
        pts[a].vy += (dy / dist) * force
        pts[b].vx -= (dx / dist) * force
        pts[b].vy -= (dy / dist) * force
      }
      for (const p of pts) {
        p.vx = (p.vx + (width / 2 - p.x) * 0.0015) * 0.84
        p.vy = (p.vy + (height / 2 - p.y) * 0.0015) * 0.84
        p.x = Math.max(30, Math.min(width - 30, p.x + p.vx))
        p.y = Math.max(24, Math.min(height - 24, p.y + p.vy))
      }

      ctx.clearRect(0, 0, width, height)
      ctx.fillStyle = "#020617"
      ctx.fillRect(0, 0, width, height)

      for (const edge of data.edges) {
        const a = index.get(edge.source_id)
        const b = index.get(edge.target_id)
        if (a === undefined || b === undefined) continue
        ctx.strokeStyle = "rgba(148,163,184,0.4)"
        ctx.lineWidth = 1
        ctx.beginPath()
        ctx.moveTo(pts[a].x, pts[a].y)
        ctx.lineTo(pts[b].x, pts[b].y)
        ctx.stroke()
        ctx.fillStyle = "#94a3b8"
        ctx.font = "10px monospace"
        ctx.fillText(`${edge.relation} (${edge.confidence})`, (pts[a].x + pts[b].x) / 2, (pts[a].y + pts[b].y) / 2 - 4)
      }
      data.nodes.forEach((node: GraphNode, i: number) => {
        ctx.fillStyle = COLORS[node.type] ?? "#cbd5e1"
        ctx.beginPath()
        ctx.arc(pts[i].x, pts[i].y, 6, 0, Math.PI * 2)
        ctx.fill()
        ctx.fillStyle = "#e2e8f0"
        ctx.font = "11px monospace"
        ctx.fillText(`${node.type}: ${node.value.slice(0, 34)}`, pts[i].x + 9, pts[i].y + 4)
      })
      frame = requestAnimationFrame(tick)
    }
    frame = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame)
  }, [data])

  if (data.nodes.length === 0) {
    return <p className="text-sm text-slate-500">No graph nodes yet. Raise field confidence to emit edges.</p>
  }
  return (
    <div className="space-y-2">
      <canvas ref={canvasRef} className="w-full rounded-lg border border-slate-800" />
      <details className="text-xs text-slate-400">
        <summary className="cursor-pointer">Mermaid rendering</summary>
        <pre className="mt-2 overflow-x-auto rounded bg-slate-900 p-3 font-mono">{data.mermaid}</pre>
      </details>
    </div>
  )
}
