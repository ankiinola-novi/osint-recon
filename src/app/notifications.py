"""Diff-gated notifiers: ntfy, Discord webhook, Telegram bot."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

import httpx

from .exports import format_value

logger = logging.getLogger(__name__)


def format_notification(
    subject: str, changes: list[dict[str, Any]], job_url: str, max_lines: int = 3
) -> tuple[str, str]:
    """Return (title, body) with at most three change lines and no extra field values."""
    title = f"OSINT change: {subject} ({len(changes)} field(s))"
    lines = [f"Subject: {subject}", f"Changed fields: {len(changes)}"]
    for change in changes[:max_lines]:
        before = format_value(change.get("before"))[:60]
        after = format_value(change.get("after"))[:60]
        lines.append(f"- {change['field']} [{change['direction']}]: {before} -> {after}")
    lines.append(f"Report: {job_url}")
    return title, "\n".join(lines)


async def send_notification(
    notifier: str,
    target: str,
    default_config: dict[str, Any],
    *,
    title: str,
    body: str,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Send a notification; returns True on transport success, False on skip/failure."""
    cfg = {**default_config, **(default_config.get(notifier) or {})}
    if notifier == "ntfy":
        topic = target or str(cfg.get("ntfy_topic", ""))
        if not topic:
            return False
        url = f"https://ntfy.sh/{quote(topic, safe='')}"
        headers = {"Title": title, "Content-Type": "text/plain"}
        token = cfg.get("ntfy_token")
        if token:
            headers["Authorization"] = f"Bearer {token}"
        payload: dict[str, Any] = {"data": body}
        method = "POST"
    elif notifier == "discord":
        url = target or str(cfg.get("discord_webhook", ""))
        if not url:
            return False
        headers = {"Content-Type": "application/json"}
        payload = {"content": f"**{title}**\n{body}"[:2000]}
        method = "POST"
    elif notifier == "telegram":
        token = str(cfg.get("telegram_bot_token", ""))
        chat_id = target or str(cfg.get("telegram_chat_id", ""))
        if not token or not chat_id:
            return False
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        headers = {"Content-Type": "application/json"}
        payload = {"chat_id": chat_id, "text": f"{title}\n{body}"[:4000]}
        method = "POST"
    else:
        logger.warning("notification_unknown_notifier", extra={"context": {"notifier": notifier}})
        return False

    owns_client = client is None
    client = client or httpx.AsyncClient(timeout=8.0)
    try:
        resp = await client.request(method, url, headers=headers, json=payload)
        if resp.status_code >= 400:
            logger.warning(
                "notification_failed",
                extra={"context": {"notifier": notifier, "status": resp.status_code}},
            )
            return False
        return True
    except Exception as exc:  # noqa: BLE001 - notifications never abort jobs
        logger.warning(
            "notification_error",
            extra={"context": {"notifier": notifier, "error": exc.__class__.__name__}},
        )
        return False
    finally:
        if owns_client:
            await client.aclose()


async def notify_if_changed(
    subject: str,
    changes: list[dict[str, Any]],
    job_id: str,
    base_url: str,
    notifier: str,
    target: str,
    default_config: dict[str, Any],
    *,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Notify only when the diff is non-empty (mandatory anti-noise gate)."""
    if not changes:
        return False
    title, body = format_notification(subject, changes, f"{base_url}/api/jobs/{job_id}")
    return await send_notification(
        notifier, target, default_config, title=title, body=body, client=client
    )
