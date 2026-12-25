"""`nishan` CLI — Typer app talking to the running API over localhost.

Does not import the collector application; only stdlib, httpx, and Typer.
Exit codes: 0 clean, 1 provider errors, 2 nothing found, 3 job failed, 4 usage.
"""

from __future__ import annotations

import csv
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import typer

app = typer.Typer(
    name="nishan",
    help="Local-first OSINT reconnaissance CLI (talks to the running API on 127.0.0.1:8000).",
    no_args_is_help=True,
)
lookup_app = typer.Typer(help="Submit phone or email lookups.")
job_app = typer.Typer(help="Inspect and control jobs.")
case_app = typer.Typer(help="Manage cases.")
schedule_app = typer.Typer(help="Manage watchlist schedules.")
audit_app = typer.Typer(help="Inspect the append-only audit log.")
fixtures_app = typer.Typer(help="Maintain recorded parser fixtures.")
app.add_typer(lookup_app, name="lookup")
app.add_typer(job_app, name="job")
app.add_typer(case_app, name="case")
app.add_typer(schedule_app, name="schedule")
app.add_typer(audit_app, name="audit")
app.add_typer(fixtures_app, name="fixtures")

API_URL = "http://127.0.0.1:8000"
TOKEN_FILE = Path("data/token")


def _client() -> httpx.Client:
    headers = {}
    token = TOKEN_FILE.read_text().strip() if TOKEN_FILE.is_file() else ""
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx.Client(base_url=API_URL, timeout=30.0, headers=headers)


def _die(msg: str, code: int = 4) -> None:
    typer.echo(msg, err=True)
    raise typer.Exit(code)


def _emit(data: Any, as_json: bool, *, text: str | None = None) -> None:
    typer.echo(json.dumps(data, indent=2, default=str) if as_json else (text or str(data)))


def _mode_tiers(mode: str) -> list[str]:
    return {
        "quick": ["static"],
        "full": ["static", "tier1", "tier2"],
        "deep": ["static", "tier1", "tier2", "tier3", "tier4"],
    }[mode]


def _wait_report(client: httpx.Client, job_id: str, timeout: float = 180.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r = client.get(f"/api/jobs/{job_id}/report")
        if r.status_code == 200:
            return r.json()
        j = client.get(f"/api/jobs/{job_id}").json()
        if j.get("status") in ("failed", "cancelled", "stale"):
            raise RuntimeError(f"job {job_id}: {j.get('status')} ({j.get('error')})")
        time.sleep(0.2)
    raise TimeoutError(f"job {job_id} did not finish within {timeout}s")


def _report_exit(report: dict[str, Any]) -> int:
    r = report.get("report", {})
    if report.get("status") in ("failed", "cancelled"):
        return 3
    if r.get("errors"):
        return 1
    if not r.get("fields"):
        return 2
    return 0


def _submit_lookup(
    subject_type: str,
    value: str,
    mode: str = "full",
    providers: str | None = None,
    as_json: bool = False,
    out: Path | None = None,
    *,
    client: httpx.Client | None = None,
    quiet: bool = False,
) -> int:
    body: dict[str, Any] = {
        "subject_type": subject_type,
        "subject_value": value,
        "tiers": _mode_tiers(mode),
    }
    if providers:
        body["enabled_providers"] = [p.strip() for p in providers.split(",") if p.strip()]
    owns = client is None
    c = client or _client()
    try:
        try:
            resp = c.post("/api/jobs", json=body)
        except httpx.HTTPError as exc:
            _die(f"API unreachable: {exc}", 3)
        if resp.status_code >= 400:
            _die(f"submit failed: {resp.status_code} {resp.text}", 3)
        job_id = resp.json()["job_id"]
        try:
            report = _wait_report(c, job_id)
        except (RuntimeError, TimeoutError) as exc:
            _die(str(exc), 3)
        if out:
            out.write_text(json.dumps(report, indent=2, default=str) + "\n")
        if not quiet:
            _emit(report if as_json else report.get("report", {}), as_json)
        return _report_exit(report)
    finally:
        if owns:
            c.close()


@lookup_app.command("phone")
def lookup_phone(
    value: str,
    mode: str = typer.Option("full", "--mode", help="quick | full | deep"),
    providers: str | None = typer.Option(None, "--providers", help="Comma-separated provider names"),
    as_json: bool = typer.Option(False, "--json"),
    out: Path | None = typer.Option(None, "--out"),
) -> None:
    """Look up a phone number."""
    if mode not in ("quick", "full", "deep"):
        _die(f"invalid mode: {mode}", 4)
    raise typer.Exit(_submit_lookup("phone", value, mode, providers, as_json, out))


@lookup_app.command("email")
def lookup_email(
    value: str,
    mode: str = typer.Option("full", "--mode", help="quick | full | deep"),
    providers: str | None = typer.Option(None, "--providers"),
    as_json: bool = typer.Option(False, "--json"),
    out: Path | None = typer.Option(None, "--out"),
) -> None:
    """Look up an email address."""
    if mode not in ("quick", "full", "deep"):
        _die(f"invalid mode: {mode}", 4)
    raise typer.Exit(_submit_lookup("email", value, mode, providers, as_json, out))


@job_app.command("status")
def job_status(job_id: str, as_json: bool = typer.Option(False, "--json")) -> None:
    with _client() as c:
        r = c.get(f"/api/jobs/{job_id}")
        if r.status_code == 404:
            _die("job not found", 3)
        _emit(r.json(), as_json)


@job_app.command("stream")
def job_stream(job_id: str) -> None:
    with _client() as c:
        try:
            with c.stream("GET", f"/api/jobs/{job_id}/stream") as r:
                if r.status_code == 404:
                    _die("job not found", 3)
                for line in r.iter_lines():
                    if line:
                        typer.echo(line)
        except httpx.HTTPError as exc:
            _die(f"stream error: {exc}", 3)


@job_app.command("cancel")
def job_cancel(job_id: str, as_json: bool = typer.Option(False, "--json")) -> None:
    with _client() as c:
        r = c.delete(f"/api/jobs/{job_id}")
        if r.status_code >= 400:
            _die(r.text, 3)
        _emit(r.json(), as_json)


@job_app.command("list")
def job_list(
    since: str | None = typer.Option(None, "--since", help="ISO-8601 timestamp"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """List recent jobs from local cache DB (no app imports)."""
    import sqlite3

    db = Path("data/cache.db")
    if not db.is_file():
        _emit([] if as_json else "No jobs.", as_json)
        return
    cutoff = 0.0
    if since:
        try:
            cutoff = datetime.fromisoformat(since.replace("Z", "+00:00")).timestamp()
        except ValueError:
            _die(f"invalid --since: {since}", 4)
    conn = sqlite3.connect(db)
    rows = conn.execute(
        "SELECT id, subject_type, subject_value, status, created_at, done_providers, "
        "total_providers FROM job WHERE created_at >= ? ORDER BY created_at DESC",
        (cutoff,),
    ).fetchall()
    conn.close()
    items = [
        dict(zip(["id", "type", "value", "status", "created_at", "done", "total"], row))
        for row in rows
    ]
    _emit(items, as_json, text="\n".join(
        f"{i['id'][:8]}  {i['status']:10} {i['type']:5} {i['value']} ({i['done']}/{i['total']})"
        for i in items
    ) or "No jobs.")


@case_app.command("new")
def case_new(name: str, description: str = "") -> None:
    with _client() as c:
        r = c.post("/api/cases", json={"name": name, "description": description})
        if r.status_code >= 400:
            _die(r.text, 3)
        typer.echo(r.json()["id"])


@case_app.command("add")
def case_add(case: str, subject: str) -> None:
    kind = "email" if "@" in subject else "phone"
    with _client() as c:
        r = c.post(
            f"/api/cases/{case}/subjects",
            json={"subject_type": kind, "subject_value": subject},
        )
        if r.status_code >= 400:
            _die(r.text, 3)
        typer.echo(f"added {subject} ({kind}) to {case}")


@case_app.command("list")
def case_list(as_json: bool = typer.Option(False, "--json")) -> None:
    with _client() as c:
        r = c.get("/api/cases")
        if r.status_code >= 400:
            _die(r.text, 3)
        cases = r.json()["cases"]
        _emit(cases, as_json, text="\n".join(
            f"{x['id'][:8]}  {x['name']:24} subjects={x['subject_count']} "
            f"changed={x['changed_since_last_run']}"
            for x in cases
        ) or "No cases.")


@case_app.command("export")
def case_export(case: str, out: Path = typer.Option(Path("case.zip"), "--out")) -> None:
    with _client() as c:
        r = c.get(f"/api/cases/{case}/bundle")
        if r.status_code >= 400:
            _die(r.text, 3)
        out.write_bytes(r.content)
        typer.echo(f"wrote {out} ({len(r.content)} bytes)")


@app.command("batch")
def batch(
    file: Path,
    mode: str = typer.Option("full", "--mode"),
    out_dir: Path = typer.Option(Path("reports"), "--out-dir"),
    concurrency: int = typer.Option(3, "--concurrency"),
) -> None:
    """Read type,value,case CSV and write one report per row plus a summary."""
    if mode not in ("quick", "full", "deep") or concurrency < 1:
        _die("invalid mode or concurrency", 4)
    rows: list[dict[str, str]] = []
    with file.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if row.get("type") in ("phone", "email") and row.get("value"):
                rows.append(row)
    out_dir.mkdir(parents=True, exist_ok=True)

    def run_one(row: dict[str, str]) -> dict[str, Any]:
        slug = "".join(c if c.isalnum() or c in "-_" else "_" for c in row["value"])
        out = out_dir / f"{row['type']}_{slug}.json"
        with _client() as c:
            code = _submit_lookup(
                row["type"], row["value"], mode, None, True, out, client=c, quiet=True
            )
        return {"type": row["type"], "value": row["value"], "case": row.get("case", ""),
                "out": str(out), "exit_code": code}

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        results = list(pool.map(run_one, rows))
    summary = {"total": len(results), "clean": sum(r["exit_code"] == 0 for r in results),
               "results": results}
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    typer.echo(json.dumps(summary, indent=2))
    raise typer.Exit(0 if summary["clean"] == summary["total"] else 1)


@schedule_app.command("add")
def schedule_add(
    subject: str,
    every: str = typer.Option("24h", "--every"),
    notify: str = typer.Option("ntfy", "--notify"),
    target: str = typer.Option("", "--target"),
) -> None:
    kind = "email" if "@" in subject else "phone"
    with _client() as c:
        r = c.post(
            "/api/schedules",
            json={
                "subject_type": kind,
                "subject_value": subject,
                "every": every,
                "notifier": notify,
                "target": target,
            },
        )
        if r.status_code >= 400:
            _die(r.text, 3)
        typer.echo(r.json()["id"])


@schedule_app.command("test")
def schedule_test(
    subject: str,
    notifier: str | None = typer.Option(None, "--notify"),
    target: str | None = typer.Option(None, "--target"),
) -> None:
    """Fire a test notification without running a lookup."""
    with _client() as c:
        r = c.post(
            "/api/notifications/test",
            json={"subject": subject, "notifier": notifier, "target": target},
        )
        if r.status_code >= 400:
            _die(r.text, 3)
        typer.echo(json.dumps(r.json(), indent=2))


@app.command("export")
def export_job(
    job: str,
    format: str = typer.Option("md", "--format", help="json | md | csv | graphml | obsidian"),
    out: Path | None = typer.Option(None, "--out"),
) -> None:
    with _client() as c:
        r = c.get(f"/api/jobs/{job}/export", params={"format": format})
        if r.status_code >= 400:
            _die(r.text, 3)
        if out:
            out.write_bytes(r.content)
            typer.echo(f"wrote {out} ({len(r.content)} bytes)")
        else:
            typer.echo(r.text if format in ("json", "md", "csv", "graphml") else r.content.hex())


# ---------------------------------------------------------------------------
# Batch B commands (API-backed)
# ---------------------------------------------------------------------------


@app.command("selftest")
def selftest(
    provider: str | None = typer.Option(None, "--provider"),
    live: bool = typer.Option(False, "--live"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    with _client() as c:
        r = c.post("/api/selftest", params={"provider": provider, "live": live})
        if r.status_code >= 400:
            _die(r.text, 3)
        data = r.json()
        _emit(data, as_json, text="\n".join(
            f"{x['provider']:26} {x['status']:14} {x.get('detail', '')}"
            for x in data.get("results", [])
        ))


@fixtures_app.command("refresh")
def fixtures_refresh(
    provider: str,
    accept: bool = typer.Option(False, "--accept", help="Accept refreshed fixture without prompt"),
) -> None:
    with _client() as c:
        r = c.post(f"/api/fixtures/refresh/{provider}", params={"accept": accept})
        if r.status_code >= 400:
            _die(r.text, 3)
        typer.echo(r.text)


@app.command("token")
def token_cmd(action: str = typer.Argument(..., help="rotate")) -> None:
    if action != "rotate":
        _die("usage: nishan token rotate", 4)
    with _client() as c:
        r = c.post("/api/token/rotate")
        if r.status_code >= 400:
            _die(r.text, 3)
        token = r.json()["token"]
        TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        TOKEN_FILE.write_text(token + "\n")
        TOKEN_FILE.chmod(0o600)
        typer.echo(f"Bearer token: {token}")
        typer.echo("New token written to data/token (chmod 600). Printed once by server.")


@app.command("backup")
def backup(out: Path = typer.Option(..., "--out")) -> None:
    if out.exists():
        _die(f"refusing to overwrite {out}", 4)
    with _client() as c:
        r = c.get("/api/backup")
        if r.status_code >= 400:
            _die(r.text, 3)
        out.write_bytes(r.content)
        typer.echo(f"wrote {out} ({len(r.content)} bytes)")


@app.command("restore")
def restore(file: Path, force: bool = typer.Option(False, "--force")) -> None:
    if not file.is_file():
        _die(f"missing backup: {file}", 4)
    with _client() as c:
        with file.open("rb") as fh:
            r = c.post("/api/restore", params={"force": force}, files={"file": (file.name, fh)})
        if r.status_code >= 400:
            _die(r.text, 3)
        typer.echo(json.dumps(r.json(), indent=2))


@app.command("prune")
def prune(
    commit: bool = typer.Option(False, "--commit", help="Actually delete (default dry-run)"),
    days: int | None = typer.Option(None, "--days"),
) -> None:
    with _client() as c:
        r = c.post("/api/prune", params={"commit": commit, "days": days})
        if r.status_code >= 400:
            _die(r.text, 3)
        typer.echo(json.dumps(r.json(), indent=2))


@audit_app.command("tail")
def audit_tail(n: int = typer.Option(20, "--lines"), as_json: bool = typer.Option(False, "--json")) -> None:
    path = Path("data/audit.jsonl")
    if not path.is_file():
        _emit([] if as_json else "No audit entries.", as_json)
        return
    entries = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    last = entries[-n:]
    _emit(last, as_json, text="\n".join(json.dumps(e) for e in last))


@audit_app.command("cost")
def audit_cost(
    since: str = typer.Option("30d", "--since"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    path = Path("data/audit.jsonl")
    if not path.is_file():
        _emit({"total_cost_units": 0, "runs": 0}, as_json, text="0 cost units (0 runs)")
        return
    days = 30
    if since.endswith("d") and since[:-1].isdigit():
        days = int(since[:-1])
    cutoff = (datetime.now(UTC) - timedelta(days=days)).timestamp()
    entries = [
        json.loads(line)
        for line in path.read_text().splitlines()
        if line.strip() and json.loads(line).get("ts", 0) >= cutoff
    ]
    total = sum(float(e.get("cost_units", 0)) for e in entries)
    _emit({"since": since, "runs": len(entries), "total_cost_units": round(total, 3)}, as_json,
          text=f"{round(total, 3)} cost units ({len(entries)} runs since {since})")


@app.command("health")
def health(as_json: bool = typer.Option(False, "--json")) -> None:
    with _client() as c:
        r = c.get("/api/health/providers")
        if r.status_code >= 400:
            _die(r.text, 3)
        data = r.json()
        _emit(data, as_json, text="\n".join(
            f"{x['provider']:26} state={x['breaker_state']:10} "
            f"rate={x['success_rate']:.2f} p95={x['p95_s']:.2f}s"
            for x in data.get("providers", [])
        ))


if __name__ == "__main__":
    sys.exit(app())
