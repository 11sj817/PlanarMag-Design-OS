"""Read-only Zotero catalog export.

The live Zotero database is opened with ``mode=ro&immutable=1`` so the project
never modifies the user's reference library.  No Zotero item or attachment is
changed.  Records include real metadata and attachment paths only; abstracts are
keywords, not evidence of full-text reading.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any

from planarmag.core.io import sha256_file
from planarmag.knowledge.models import KnowledgeStatus, LiteratureAttachment, LiteratureRecord

DEFAULT_ZOTERO_DIR = r"D:\文献\ZoteroData"

DEFAULT_COLLECTIONS = [
    "01_高频磁",
    "02_平面变压器设计",
    "03_磁集成",
    "04_AIDC供电",
    "绕组铜损与2D–3D建模",
    "PCB",
    "PCB_补充参考（经典/基础）",
    "01 样机与整流端接",
    "02 过孔位置、孔径与电流",
    "03 多层绕组与铜箔出线",
    "04 绕组损耗与温升",
]

TOPIC_PATTERNS: list[tuple[str, str]] = [
    ("planar_transformer", r"planar|平面变压器|平面磁"),
    ("pcb_winding", r"pcb winding|pcb.*winding|绕组|winding|铜箔"),
    ("dowell", r"dowell|一维|1-?d|analytical|解析|损耗模型"),
    ("via_array", r"\bvia|过孔|through[- ]hole|plated"),
    ("termination", r"termination|interconnect|端接|出线|互连"),
    ("matrix_magnetic_integration", r"matrix|integrat|磁集成|矩阵"),
    ("leakage_magnetizing_parasitic", r"leakage|magnetizing|parasitic|漏感|励磁|寄生"),
    ("multiphysics_thermal", r"thermal|temperature|electro-?thermal|温升|热"),
    ("optimization", r"optimiz|optimis|优化|nsga|bayesian|genetic"),
    ("ml_surrogate", r"neural|machine learning|surrogate|ann\b|代理|机器学习"),
    ("review", r"review|overview|综述|进展"),
    ("manufacturer_reference", r"infineon|英飞凌|innoscience|英诺赛科|ti\b|德州仪器|power integrations|standex|ferroxcube|tdk|application note|design guide|参考设计"),
]


def _connect_readonly(db_path: str | Path) -> sqlite3.Connection:
    db = Path(db_path).resolve()
    uri = "file:///" + str(db).replace("\\", "/") + "?mode=ro&immutable=1"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    return con


def _table_exists(con: sqlite3.Connection, name: str) -> bool:
    return con.execute("select 1 from sqlite_master where type='table' and name=?", (name,)).fetchone() is not None


def _collection_tree(con: sqlite3.Connection) -> tuple[dict[int, sqlite3.Row], dict[int, list[int]]]:
    rows = {r["collectionID"]: r for r in con.execute("select collectionID, collectionName, key, parentCollectionID from collections")}
    children: dict[int, list[int]] = {}
    for cid, r in rows.items():
        parent = r["parentCollectionID"]
        if parent is not None:
            children.setdefault(parent, []).append(cid)
    return rows, children


def _descendant_ids(root_id: int, children: dict[int, list[int]]) -> set[int]:
    out = {root_id}
    stack = [root_id]
    while stack:
        cur = stack.pop()
        for ch in children.get(cur, []):
            if ch not in out:
                out.add(ch)
                stack.append(ch)
    return out


def _item_field(con: sqlite3.Connection, item_id: int) -> dict[str, str]:
    q = """
    select f.fieldName, v.value
    from itemData d
    join fields f on f.fieldID = d.fieldID
    join itemDataValues v on v.valueID = d.valueID
    where d.itemID = ?
    """
    return {r["fieldName"]: r["value"] for r in con.execute(q, (item_id,))}


def _authors(con: sqlite3.Connection, item_id: int) -> list[str]:
    q = """
    select c.firstName, c.lastName, c.fieldMode
    from itemCreators ic join creators c on c.creatorID = ic.creatorID
    where ic.itemID = ? order by ic.orderIndex
    """
    out = []
    for r in con.execute(q, (item_id,)):
        if r["fieldMode"] == 1 or not r["firstName"]:
            out.append(r["lastName"] or "")
        else:
            out.append(f"{r['firstName']} {r['lastName']}".strip())
    return [a for a in out if a]


def _tags(con: sqlite3.Connection, item_id: int) -> list[str]:
    if not _table_exists(con, "itemTags"):
        return []
    return [r["name"] for r in con.execute("select t.name from itemTags it join tags t on t.tagID=it.tagID where it.itemID=?", (item_id,))]


def _attachments(con: sqlite3.Connection, item_id: int, storage_dir: Path, hash_files: bool = False) -> list[LiteratureAttachment]:
    if not _table_exists(con, "itemAttachments"):
        return []
    q = """
    select ia.itemID, ia.path, ia.contentType, i.key
    from itemAttachments ia join items i on i.itemID = ia.itemID
    where ia.parentItemID = ?
    """
    out: list[LiteratureAttachment] = []
    for r in con.execute(q, (item_id,)):
        raw = r["path"]
        resolved: Path | None = None
        if raw and raw.startswith("storage:"):
            fname = raw.split("storage:", 1)[1]
            resolved = storage_dir / r["key"] / fname
        elif raw:
            resolved = Path(raw)
        att = LiteratureAttachment(
            attachment_key=r["key"],
            path=str(resolved) if resolved else None,
            content_type=r["contentType"],
            exists=bool(resolved and resolved.exists()),
            size_bytes=resolved.stat().st_size if resolved and resolved.exists() else None,
            sha256=sha256_file(resolved) if hash_files and resolved and resolved.exists() else None,
        )
        out.append(att)
    return out


def _year(date: str | None) -> int | None:
    if not date:
        return None
    m = re.search(r"(19|20)\d{2}", str(date))
    return int(m.group(0)) if m else None


def classify_topics(title: str, abstract: str | None = None, venue: str | None = None, tags: list[str] | None = None) -> list[str]:
    text = " ".join([title or "", abstract or "", venue or "", " ".join(tags or [])]).lower()
    return [name for name, pattern in TOPIC_PATTERNS if re.search(pattern, text, flags=re.IGNORECASE)]


def export_zotero_catalog(
    db_path: str | Path | None = None,
    *,
    collection_names: list[str] | None = None,
    storage_dir: str | Path | None = None,
    hash_attachments: bool = False,
    only_with_pdf: bool = False,
    records_out: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Return catalogued records from the real Zotero DB (read-only)."""
    zdir = Path(DEFAULT_ZOTERO_DIR)
    db_path = Path(db_path) if db_path else zdir / "zotero.sqlite"
    storage_dir = Path(storage_dir) if storage_dir else zdir / "storage"
    if not db_path.exists():
        raise FileNotFoundError(f"Zotero DB not found: {db_path}")
    con = _connect_readonly(db_path)
    try:
        collections, children = _collection_tree(con)
        wanted = set(collection_names or DEFAULT_COLLECTIONS)
        root_ids = [cid for cid, r in collections.items() if r["collectionName"] in wanted]
        selected_col_ids: set[int] = set()
        for rid in root_ids:
            selected_col_ids |= _descendant_ids(rid, children)

        item_collections: dict[int, list[str]] = {}
        for cid in selected_col_ids:
            cname = collections[cid]["collectionName"]
            for r in con.execute("select itemID from collectionItems where collectionID=?", (cid,)):
                item_collections.setdefault(r["itemID"], [])
                if cname not in item_collections[r["itemID"]]:
                    item_collections[r["itemID"]].append(cname)

        records: list[dict[str, Any]] = []
        for item_id, colls in sorted(item_collections.items()):
            it = con.execute(
                """select i.itemID, i.key, it.typeName
                   from items i join itemTypes it on it.itemTypeID=i.itemTypeID where i.itemID=?""",
                (item_id,),
            ).fetchone()
            if not it or it["typeName"] in ("attachment", "note", "annotation"):
                continue
            f = _item_field(con, item_id)
            title = f.get("title", "").strip()
            if not title:
                # fall back to short title for items whose title is not populated
                title = f.get("shortTitle", "").strip() or f"(untitled item {it['key']})"
            authors = _authors(con, item_id)
            tags = _tags(con, item_id)
            atts = _attachments(con, item_id, storage_dir, hash_files=hash_attachments)
            abstract = f.get("abstractNote")
            venue = f.get("publicationTitle") or f.get("proceedingsTitle") or f.get("publisher") or f.get("university")
            rec = LiteratureRecord(
                record_id=f"zot-{it['key']}",
                zotero_item_id=item_id,
                zotero_key=it["key"],
                item_type=it["typeName"],
                title=title,
                authors=authors,
                date=f.get("date"),
                year=_year(f.get("date")),
                venue=venue,
                doi=(f.get("DOI") or "").strip() or None,
                url=f.get("url"),
                abstract=abstract[:4000] if abstract else None,
                collections=sorted(colls),
                tags=tags,
                attachments=atts,
                fulltext_available=any(a.exists and (a.content_type == "application/pdf" or (a.path or "").lower().endswith(".pdf")) for a in atts),
                evidence_status=KnowledgeStatus.CATALOGED,
                research_topics=classify_topics(title, abstract, venue, tags),
            ).model_dump(mode="json")
            if only_with_pdf and not rec["fulltext_available"]:
                continue
            records.append(rec)
    finally:
        con.close()
    records.sort(key=lambda r: ((r.get("year") or 0), r["title"]))
    if records_out is not None:
        records_out.extend(records)
    return records


def zotero_stats(db_path: str | Path | None = None) -> dict[str, Any]:
    db_path = Path(db_path) if db_path else Path(DEFAULT_ZOTERO_DIR) / "zotero.sqlite"
    if not db_path.exists():
        return {"exists": False, "path": str(db_path)}
    con = _connect_readonly(db_path)
    try:
        stats: dict[str, Any] = {
            "exists": True,
            "path": str(db_path),
            "readonly_uri": "mode=ro&immutable=1",
            "items": con.execute("select count(*) from items").fetchone()[0],
            "collections": [dict(r) for r in con.execute("select collectionID, collectionName, key, parentCollectionID from collections order by collectionID")],
            "attachments": con.execute("select count(*) from itemAttachments").fetchone()[0] if _table_exists(con, "itemAttachments") else 0,
        }
        return stats
    finally:
        con.close()
