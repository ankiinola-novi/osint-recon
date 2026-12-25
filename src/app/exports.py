"""Export builders: json, md, csv, graphml, obsidian with a common manifest header."""

from __future__ import annotations

import csv
import io
import json
import zipfile
from datetime import UTC, datetime
from typing import Any

from .graph import export_graphml, graph_payload

TOOL_VERSION = "0.2.0"
CONFIDENCE_MODEL_VERSION = "log-odds-v1"


def build_manifest(
    summary: dict[str, Any], job_id: str, subject: str
) -> dict[str, Any]:
    report = summary.get("report", {})
    return {
        "subject": subject,
        "run_id": job_id,
        "generated_at": datetime.now(UTC).isoformat(),
        "providers": list(report.get("sources") or []),
        "tool_version": TOOL_VERSION,
        "confidence_model_version": CONFIDENCE_MODEL_VERSION,
        "snapshot_hash": summary.get("snapshot_hash"),
        "cost_units": summary.get("cost_units"),
    }


def format_value(value: Any) -> str:
    if value is None or value == "":
        return "not found"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def _manifest_lines(manifest: dict[str, Any]) -> list[str]:
    return [f"# {k}: {v}" for k, v in manifest.items()]


def export_json(summary: dict[str, Any], job_id: str, subject: str) -> str:
    manifest = build_manifest(summary, job_id, subject)
    payload = {**summary, "manifest": manifest}
    return json.dumps(payload, indent=2, ensure_ascii=False, default=str)


def export_markdown(summary: dict[str, Any], job_id: str, subject: str) -> str:
    manifest = build_manifest(summary, job_id, subject)
    report = summary.get("report", {})
    lines: list[str] = ["---"] + [f"{k}: {json.dumps(v)}" for k, v in manifest.items()] + [
        "---",
        "",
        f"# OSINT Recon report — {subject}",
        "",
        f"Run ID: `{job_id}` · Generated: `{manifest['generated_at']}` · "
        f"Confidence model: `{CONFIDENCE_MODEL_VERSION}`",
        "",
        f"Providers: {', '.join(manifest['providers']) or 'none'}",
        "",
        "## Fields",
        "",
        "| Field | Value | Confidence | Source | Timestamp | Raw |",
        "| --- | --- | ---: | --- | --- | --- |",
    ]
    for entry in sorted(report.get("fields", []), key=lambda f: f["key"]):
        first_ev = (entry.get("evidence") or [{}])[0]
        sha = first_ev.get("artifact_sha256") or ""
        raw = f"`{sha[:12]}`" if sha else "—"
        lines.append(
            f"| `{entry['key']}` | {format_value(entry['value']).replace('|', chr(92) + '|')} "
            f"| {entry['confidence']} | `{entry.get('source') or '—'}` "
            f"| `{entry.get('timestamp') or '—'}` | {raw} |"
        )
        if entry.get("contradiction"):
            competing = " | ".join(format_value(v) for v in entry.get("contradicting_values", []))
            lines += [
                "",
                "> [!warning] Contradiction on `" + entry["key"] + "`",
                "> Competing values: " + competing,
                "",
            ]
    if report.get("changes"):
        lines += ["", "## Changes since last run", ""]
        for c in report["changes"]:
            lines.append(
                f"- `{c['field']}` [{c['direction']}]: "
                f"{format_value(c['before'])} → {format_value(c['after'])}"
            )
    lines += ["", "## Provider issues", ""]
    errors = report.get("errors") or []
    lines += (
        [f"- **{e['provider']}** [{e.get('status', 'failed')}]: {e['message']}" for e in errors]
        if errors
        else ["None."]
    )
    lines += ["", "## Evidence ledger", ""]
    for entry in sorted(report.get("fields", []), key=lambda f: f["key"]):
        if not entry.get("evidence"):
            continue
        lines.append(f"### `{entry['key']}` → {format_value(entry['value'])} (L={entry['score']})")
        lines.append("")
        lines.append("| Provider | Candidate | Prior | Weight | Decay | Cache | Contribution |")
        lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: |")
        for ev in entry["evidence"]:
            lines.append(
                f"| `{ev['provider']}` | {format_value(ev['value']).replace('|', chr(92) + '|')} "
                f"| {ev['reliability']} | {ev['weight']} | {ev['decay_factor']} "
                f"| {ev['cache_factor']} | {ev['contribution']} |"
            )
        lines.append("")
    return "\n".join(lines) + "\n"


def export_csv(summary: dict[str, Any], job_id: str, subject: str) -> str:
    manifest = build_manifest(summary, job_id, subject)
    buf = io.StringIO()
    for line in _manifest_lines(manifest):
        buf.write(line + "\n")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["field", "value", "confidence", "source", "timestamp"])
    for entry in sorted(summary.get("report", {}).get("fields", []), key=lambda f: f["key"]):
        writer.writerow(
            [
                entry["key"],
                format_value(entry["value"]),
                entry["confidence"],
                entry.get("source") or "",
                entry.get("timestamp") or "",
            ]
        )
    return buf.getvalue()


def export_graphml_with_manifest(
    engine: Any, summary: dict[str, Any], job_id: str, subject: str
) -> str:
    manifest = build_manifest(summary, job_id, subject)
    body = export_graphml(engine)
    comment = "<!-- " + json.dumps(manifest, default=str).replace("--", "- -") + " -->"
    return body.replace("<graphml ", comment + "\n<graphml ", 1)


def export_obsidian(
    engine: Any, summary: dict[str, Any], job_id: str, subject: str
) -> bytes:
    """Zip of one .md per graph node with YAML frontmatter and wikilinks."""
    manifest = build_manifest(summary, job_id, subject)
    graph = graph_payload(engine)
    nodes = {n["id"]: n for n in graph["nodes"]}
    links: dict[str, list[str]] = {}
    for edge in graph["edges"]:
        links.setdefault(edge["source_id"], []).append(edge["target_id"])
        links.setdefault(edge["target_id"], []).append(edge["source_id"])
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("MANIFEST.md", "---\n" + "\n".join(
            f"{k}: {json.dumps(v)}" for k, v in manifest.items()
        ) + "\n---\n\n# Obsidian export\n")
        for node in sorted(nodes.values(), key=lambda n: (n["type"], n["value"])):
            safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in node["value"])[:60]
            filename = f"{node['type']}/{node['type']}_{safe}_{node['id'][:8]}.md"
            frontmatter = {
                "type": node["type"],
                "value": node["value"],
                "confidence": node["confidence"],
                "source": node["source"],
                "run_id": job_id,
                "subject": subject,
            }
            body = [
                "---",
                *[f"{k}: {json.dumps(v)}" for k, v in frontmatter.items()],
                "---",
                "",
                f"# {node['type']}: {node['value']}",
                "",
                "## Relations",
                "",
            ]
            related = links.get(node["id"], [])
            body += (
                [f"- [[{nodes[t]['type']}_{nodes[t]['value']}]] ({nodes[t]['type']})"
                 for t in related if t in nodes]
                or ["- No linked entities."]
            )
            zf.writestr(filename, "\n".join(body) + "\n")
    return buf.getvalue()


def build_export(
    fmt: str, engine: Any, summary: dict[str, Any], job_id: str, subject: str
) -> tuple[bytes, str, str]:
    """Return (content, media_type, suggested_filename)."""
    if fmt == "json":
        return export_json(summary, job_id, subject).encode(), "application/json", f"{subject}-report.json"
    if fmt == "md":
        return export_markdown(summary, job_id, subject).encode(), "text/markdown; charset=utf-8", f"{subject}-report.md"
    if fmt == "csv":
        return export_csv(summary, job_id, subject).encode(), "text/csv; charset=utf-8", f"{subject}-report.csv"
    if fmt == "graphml":
        return (
            export_graphml_with_manifest(engine, summary, job_id, subject).encode(),
            "application/xml",
            f"{subject}-graph.graphml",
        )
    if fmt == "obsidian":
        return (
            export_obsidian(engine, summary, job_id, subject),
            "application/zip",
            f"{subject}-obsidian.zip",
        )
    raise ValueError(f"Unsupported export format: {fmt}")
