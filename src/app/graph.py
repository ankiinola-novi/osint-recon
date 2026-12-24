"""Entity graph: automatic high-confidence edges, GraphML and Mermaid export."""

from __future__ import annotations

from typing import Any
from xml.sax.saxutils import escape

from sqlalchemy.engine import Engine
from sqlmodel import Session, delete, select

from .models import GraphEdge, GraphNode

NODE_TYPES = ("phone", "email", "name", "username", "domain", "org", "url", "site_account")
EDGE_MIN_CONFIDENCE = 70


def _upsert_node(
    session: Session,
    node_type: str,
    value: str,
    confidence: int,
    source: str | None,
    job_id: str | None,
) -> GraphNode:
    node = session.exec(
        select(GraphNode).where(GraphNode.type == node_type, GraphNode.value == value)
    ).first()
    if node is None:
        node = GraphNode(
            type=node_type,
            value=value,
            confidence=confidence,
            source=source,
            job_id=job_id,
        )
        session.add(node)
        session.flush()
    else:
        node.confidence = max(node.confidence, confidence)
    return node


def _add_edge(
    session: Session,
    src: GraphNode,
    dst: GraphNode,
    relation: str,
    confidence: int,
    source: str | None,
) -> None:
    existing = session.exec(
        select(GraphEdge).where(
            GraphEdge.source_id == src.id,
            GraphEdge.target_id == dst.id,
            GraphEdge.relation == relation,
        )
    ).first()
    if existing is None:
        session.add(
            GraphEdge(
                source_id=src.id,
                target_id=dst.id,
                relation=relation,
                confidence=confidence,
                source=source,
            )
        )
    else:
        existing.confidence = max(existing.confidence, confidence)


def upsert_graph_from_fields(
    engine: Engine,
    subject_value: str,
    subject_type: str,
    fields: Any,
    job_id: str | None = None,
) -> None:
    """Emit graph nodes/edges for high-confidence fields."""
    field_map = {f.key: f for f in fields} if not isinstance(fields, dict) else fields

    def conf(key: str) -> int:
        entry = field_map.get(key)
        return int(entry.confidence) if entry is not None and hasattr(entry, "confidence") else 80

    def val(key: str) -> Any:
        entry = field_map.get(key)
        return entry.value if entry is not None else None

    with Session(engine) as session:
        root = _upsert_node(session, subject_type, subject_value, 100, "subject", job_id)

        for key, node_type, relation in (
            ("whatsapp_name", "name", "whatsapp_name"),
            ("telegram_first_name", "name", "telegram_first_name"),
            ("tenant_org_name", "org", "tenant_org"),
            ("github_username", "username", "github_username"),
            ("telegram_username", "username", "telegram_username"),
            ("domain", "domain", "domain"),
        ):
            c = conf(key)
            v = val(key)
            if v and c >= EDGE_MIN_CONFIDENCE:
                dst = _upsert_node(
                    session,
                    node_type,
                    str(v),
                    c,
                    field_map[key].source if hasattr(field_map[key], "source") else None,
                    job_id,
                )
                _add_edge(session, root, dst, relation, c, dst.source)

        names = val("name_candidates") or []
        if isinstance(names, str):
            names = [names]
        for name in names:
            c = conf("name_candidates")
            if c >= EDGE_MIN_CONFIDENCE:
                dst = _upsert_node(session, "name", str(name), c, "name_candidates", job_id)
                _add_edge(session, root, dst, "name_candidate", c, "name_candidates")

        hits = val("account_hits") or {}
        if isinstance(hits, dict):
            for site, status in hits.items():
                if status is True:
                    dst = _upsert_node(
                        session, "site_account", str(site), 75, "account_enum", job_id
                    )
                    _add_edge(session, root, dst, "account_on", 75, "account_enum")

        for url in (val("dork_hits") or []) + (val("olx_listings") or []):
            if isinstance(url, dict) and url.get("url"):
                c = 60
                dst = _upsert_node(session, "url", str(url["url"]), c, url.get("source"), job_id)
                _add_edge(session, root, dst, "mentioned_in", c, url.get("source"))

        session.commit()


def export_graphml(engine: Engine) -> str:
    """Serialize the whole graph as GraphML."""
    with Session(engine) as session:
        nodes = session.exec(select(GraphNode)).all()
        edges = session.exec(select(GraphEdge)).all()
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">',
        '<key id="type" for="node" attr.name="type" attr.type="string"/>',
        '<key id="confidence" for="node" attr.name="confidence" attr.type="int"/>',
        '<key id="relation" for="edge" attr.name="relation" attr.type="string"/>',
        '<key id="edge_confidence" for="edge" attr.name="confidence" attr.type="int"/>',
        '<graph id="osint" edgedefault="directed">',
    ]
    for n in nodes:
        lines.append(
            f'  <node id="{escape(n.id)}"><data key="type">{escape(n.type)}</data>'
            f'<data key="confidence">{n.confidence}</data>'
            f'<data key="label">{escape(n.value)}</data></node>'
        )
    for e in edges:
        lines.append(
            f'  <edge id="{escape(e.id)}" source="{escape(e.source_id)}" '
            f'target="{escape(e.target_id)}">'
            f'<data key="relation">{escape(e.relation)}</data>'
            f'<data key="edge_confidence">{e.confidence}</data></edge>'
        )
    lines.extend(["</graph>", "</graphml>"])
    return "\n".join(lines)


def export_mermaid(engine: Engine) -> str:
    """Render the graph as a Mermaid flowchart."""
    with Session(engine) as session:
        nodes = {n.id: n for n in session.exec(select(GraphNode)).all()}
        edges = session.exec(select(GraphEdge)).all()
    lines = ["flowchart LR"]
    for n in nodes.values():
        label = n.value.replace('"', "'")[:60]
        lines.append(f'  {n.id}["{n.type}: {label}"]')
    for e in edges:
        lines.append(f'  {e.source_id} -->|"{e.relation} ({e.confidence})"| {e.target_id}')
    return "\n".join(lines)


def graph_payload(engine: Engine) -> dict[str, Any]:
    """Return nodes and edges for the UI canvas."""
    with Session(engine) as session:
        nodes = session.exec(select(GraphNode)).all()
        edges = session.exec(select(GraphEdge)).all()
    return {
        "nodes": [n.model_dump() for n in nodes],
        "edges": [e.model_dump() for e in edges],
        "mermaid": export_mermaid(engine),
    }


def expansion_candidates(
    engine: Engine,
    *,
    min_confidence: int = 80,
    visited: set[str] | None = None,
    limit: int = 10,
) -> list[tuple[str, str]]:
    """Return high-confidence expandable nodes (phone/email/domain) not yet visited."""
    visited = visited or set()
    from urllib.parse import urlparse

    with Session(engine) as session:
        nodes = session.exec(select(GraphNode)).all()
    out: list[tuple[str, str]] = []
    seen: set[str] = set(visited)
    for node in nodes:
        if node.confidence < min_confidence:
            continue
        if node.type == "phone":
            candidate = node.value
            kind = "phone"
        elif node.type in ("email", "domain"):
            candidate = node.value if node.type == "email" else f"contact@{node.value}"
            kind = "email"
        elif node.type == "username":
            candidate = f"{node.value}@users.noreply.github.com"
            kind = "email"
        elif node.type == "url":
            host = urlparse(node.value).netloc.removeprefix("www.")
            if "@" not in host and "." in host:
                candidate = f"contact@{host}"
                kind = "email"
            else:
                continue
        else:
            continue
        if candidate not in seen:
            seen.add(candidate)
            out.append((kind, candidate))
        if len(out) >= limit:
            break
    return out


def clear_graph(engine: Engine) -> int:
    with Session(engine) as session:
        count = len(session.exec(select(GraphNode)).all())
        session.exec(delete(GraphEdge))
        session.exec(delete(GraphNode))
        session.commit()
        return count
