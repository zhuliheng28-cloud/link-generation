"""
Thread-safe SQLite Task & Sync Persistence Store
Uses parameterized queries exclusively.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB_PATH = os.path.join(BASE_DIR, "data", "pipeline.db")

ALLOWED_UPDATE_FIELDS = {
    "status",
    "stage_message",
    "cost_cny",
    "source_cost_cny",
    "domestic_shipping_cny",
    "weight_g",
    "weight_kg",
    "quote_usd",
    "freight_cny",
    "profit_cny",
    "channel",
    "logistics_attr",
    "quote_source",
    "main_sku",
    "translated_title",
    "product_image",
    "product_title",
    "thumbnail_file",
    "ak_product_id",
    "ak_frontend_url",
    "ak_direct_url",
    "quote_xlsx_path",
    "result_json",
    "error",
    "archived",
    "archived_at",
    "updated_at",
    "completed_seq",
}


class TaskStore:
    def __init__(self, db_path: str = DEFAULT_DB_PATH) -> None:
        self.db_path = db_path
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        self._lock = threading.RLock()
        self.init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT UNIQUE NOT NULL,
                    client_name TEXT NOT NULL DEFAULT 'Win-Workstation',
                    url TEXT NOT NULL,
                    platform TEXT NOT NULL DEFAULT '1688',
                    country TEXT NOT NULL DEFAULT '巴西',
                    exchange_rate REAL NOT NULL DEFAULT 6.66,
                    margin_pct REAL NOT NULL DEFAULT 20.0,
                    cost_cny REAL,
                    source_cost_cny REAL,
                    domestic_shipping_cny REAL NOT NULL DEFAULT 0.0,
                    weight_g REAL,
                    weight_kg REAL,
                    preference TEXT NOT NULL DEFAULT 'Aliexpress 普货',
                    quote_usd REAL NOT NULL,
                    freight_cny REAL,
                    profit_cny REAL,
                    channel TEXT,
                    logistics_attr TEXT,
                    quote_source TEXT,
                    shipping_template TEXT NOT NULL DEFAULT '普货 包邮',
                    category TEXT NOT NULL DEFAULT '自动判断',
                    note TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'QUEUED',
                    stage_message TEXT NOT NULL DEFAULT '已同步到 Mac，等待队列处理',
                    main_sku TEXT,
                    translated_title TEXT,
                    product_image TEXT NOT NULL DEFAULT '',
                    product_title TEXT NOT NULL DEFAULT '',
                    thumbnail_file TEXT NOT NULL DEFAULT '',
                    ak_product_id TEXT,
                    ak_frontend_url TEXT,
                    ak_direct_url TEXT,
                    quote_xlsx_path TEXT,
                    result_json TEXT,
                    error TEXT,
                    archived INTEGER NOT NULL DEFAULT 0,
                    archived_at TEXT NOT NULL DEFAULT '',
                    completed_seq INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            existing_cols = {
                row["name"] for row in conn.execute("PRAGMA table_info(tasks)").fetchall()
            }
            for col_name, col_def in (
                ("source_cost_cny", "REAL"),
                ("domestic_shipping_cny", "REAL NOT NULL DEFAULT 0.0"),
                ("product_image", "TEXT NOT NULL DEFAULT ''"),
                ("product_title", "TEXT NOT NULL DEFAULT ''"),
                ("thumbnail_file", "TEXT NOT NULL DEFAULT ''"),
                ("archived", "INTEGER NOT NULL DEFAULT 0"),
                ("archived_at", "TEXT NOT NULL DEFAULT ''"),
            ):
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE tasks ADD COLUMN {col_name} {col_def}")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_seq ON tasks(completed_seq)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_archived ON tasks(archived)")
            conn.commit()

    def _row_to_dict(self, row: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
        if row is None:
            return None
        d = dict(row)
        raw_res = d.pop("result_json", None)
        if raw_res:
            try:
                d["result"] = json.loads(raw_res)
            except Exception:
                d["result"] = None
        else:
            d["result"] = None
        thumb = os.path.basename(str(d.get("thumbnail_file") or "").strip())
        d["thumbnail_file"] = thumb
        has_img = bool(thumb or str(d.get("product_image") or "").strip())
        d["thumbnail_url"] = f"/api/tasks/{d['task_id']}/thumbnail" if has_img else ""
        d["archived"] = bool(d.get("archived"))
        d["archived_at"] = str(d.get("archived_at") or "")
        return d

    def create_task(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        short_rand = uuid.uuid4().hex[:4].upper()
        task_id = f"T{datetime.now().strftime('%m%d%H%M%S')}-{short_rand}"
        raw_img = str(payload.get("product_image") or "").strip()
        if not raw_img.lower().startswith(("http://", "https://")):
            raw_img = ""
        raw_title = str(payload.get("product_title") or "").strip()[:300]
        raw_thumb = os.path.basename(str(payload.get("thumbnail_file") or "").strip())
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO tasks (
                    task_id, client_name, url, platform, country, exchange_rate, margin_pct,
                    cost_cny, source_cost_cny, domestic_shipping_cny, weight_g, weight_kg, preference, quote_usd, freight_cny, profit_cny,
                    channel, logistics_attr, quote_source, shipping_template, category, note,
                    product_image, product_title, thumbnail_file,
                    status, stage_message, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    str(payload.get("client_name") or "Win-Workstation")[:64],
                    str(payload["url"]).strip(),
                    str(payload.get("platform") or "other"),
                    str(payload.get("country") or "巴西"),
                    float(payload.get("exchange_rate") or 6.66),
                    float(payload["margin_pct"]) if payload.get("margin_pct") is not None else 20.0,
                    float(payload["cost_cny"]) if payload.get("cost_cny") is not None else None,
                    float(payload["source_cost_cny"]) if payload.get("source_cost_cny") is not None else None,
                    float(payload.get("domestic_shipping_cny") or 0.0),
                    float(payload["weight_g"]) if payload.get("weight_g") is not None else None,
                    float(payload["weight_kg"]) if payload.get("weight_kg") is not None else None,
                    str(payload.get("preference") or "Aliexpress 普货"),
                    round(float(payload.get("quote_usd") or 0.0), 2),
                    float(payload["freight_cny"]) if payload.get("freight_cny") is not None else None,
                    float(payload["profit_cny"]) if payload.get("profit_cny") is not None else None,
                    str(payload.get("channel") or ""),
                    str(payload.get("logistics_attr") or ""),
                    str(payload.get("quote_source") or "auto_calculated"),
                    str(payload.get("shipping_template") or "普货 包邮"),
                    str(payload.get("category") or "自动判断"),
                    str(payload.get("note") or "")[:300],
                    raw_img[:1024],
                    raw_title,
                    raw_thumb[:128],
                    "QUEUED",
                    "已同步至 Mac 队列，等待执行采集",
                    now,
                    now,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
            return self._row_to_dict(row)  # type: ignore[return-value]

    def find_cached_thumbnail_for_source(self, url: str, offer_id: str = "") -> Optional[Dict[str, str]]:
        """Look up an existing cached thumbnail/title for the exact URL or 1688/Taobao item ID."""
        clean_url = (url or "").strip()
        clean_id = (offer_id or "").strip()
        with self._lock, self._connect() as conn:
            row = None
            if clean_url:
                row = conn.execute(
                    "SELECT product_image, product_title, thumbnail_file FROM tasks WHERE url = ? AND thumbnail_file != '' ORDER BY id DESC LIMIT 1",
                    (clean_url,),
                ).fetchone()
            if row is None and len(clean_id) >= 6 and clean_id.isdigit():
                row = conn.execute(
                    "SELECT product_image, product_title, thumbnail_file FROM tasks WHERE url LIKE ? AND thumbnail_file != '' ORDER BY id DESC LIMIT 1",
                    (f"%{clean_id}%",),
                ).fetchone()
            if row is None:
                return None
            return {
                "product_image": str(row["product_image"] or ""),
                "product_title": str(row["product_title"] or ""),
                "thumbnail_file": os.path.basename(str(row["thumbnail_file"] or "").strip()),
            }

    def get_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
            return self._row_to_dict(row)

    def list_tasks(self, limit: int = 100, archived: Optional[bool] = None) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if archived is False:
                rows = conn.execute(
                    "SELECT * FROM tasks WHERE archived = 0 ORDER BY id DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
            elif archived is True:
                rows = conn.execute(
                    "SELECT * FROM tasks WHERE archived = 1 ORDER BY archived_at DESC, id DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM tasks ORDER BY id DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
            return [self._row_to_dict(r) for r in rows if r is not None]  # type: ignore[misc]

    def list_completed_since(self, since_seq: int = 0) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM tasks WHERE status = 'SUCCESS' AND completed_seq > ? ORDER BY completed_seq ASC",
                (int(since_seq),),
            ).fetchall()
            return [self._row_to_dict(r) for r in rows if r is not None]  # type: ignore[misc]

    def list_pending_tasks(self) -> List[Dict[str, Any]]:
        """Re-queue any interrupted PROCESSING tasks on startup and return pending QUEUED tasks FIFO."""
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE tasks SET status = 'QUEUED', stage_message = '服务重启恢复排队', updated_at = ? WHERE status = 'PROCESSING'",
                (now,),
            )
            conn.commit()
            rows = conn.execute(
                "SELECT * FROM tasks WHERE status = 'QUEUED' ORDER BY id ASC"
            ).fetchall()
            return [self._row_to_dict(r) for r in rows if r is not None]  # type: ignore[misc]

    def update_task(self, task_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
        clean = {k: v for k, v in fields.items() if k in ALLOWED_UPDATE_FIELDS}
        if not clean:
            return self.get_task(task_id)
        clean.setdefault("updated_at", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        assignments = ", ".join(f"{k} = ?" for k in clean.keys())
        values = list(clean.values()) + [task_id]
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE tasks SET {assignments} WHERE task_id = ?", values)
            conn.commit()
            row = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
            return self._row_to_dict(row)

    def mark_completed(self, task_id: str, result: Dict[str, Any], quote_xlsx_path: str = "") -> Optional[Dict[str, Any]]:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        ak_res = result.get("ak_result") or {}
        res_img = str(result.get("product_image") or ak_res.get("product_image") or "").strip()[:1024]
        res_title = str(result.get("product_title") or "").strip()[:300]
        res_thumb = os.path.basename(str(result.get("thumbnail_file") or "").strip())[:128]
        with self._lock, self._connect() as conn:
            max_row = conn.execute("SELECT COALESCE(MAX(completed_seq), 0) AS m FROM tasks").fetchone()
            next_seq = int(max_row["m"]) + 1
            conn.execute(
                """
                UPDATE tasks SET
                    status = 'SUCCESS',
                    stage_message = '已完成上架并生成 AK 链接，已同步回 Windows',
                    main_sku = ?,
                    translated_title = ?,
                    product_image = COALESCE(NULLIF(?, ''), product_image),
                    product_title = COALESCE(NULLIF(?, ''), product_title),
                    thumbnail_file = COALESCE(NULLIF(?, ''), thumbnail_file),
                    ak_product_id = ?,
                    ak_frontend_url = ?,
                    ak_direct_url = ?,
                    quote_xlsx_path = ?,
                    result_json = ?,
                    error = NULL,
                    completed_seq = ?,
                    updated_at = ?
                WHERE task_id = ?
                """,
                (
                    result.get("main_sku") or "",
                    result.get("translated_title") or "",
                    res_img,
                    res_title,
                    res_thumb,
                    str(ak_res.get("product_id") or ""),
                    str(ak_res.get("frontend_url") or ak_res.get("direct_product_url") or ""),
                    str(ak_res.get("direct_product_url") or ""),
                    quote_xlsx_path,
                    json.dumps(result, ensure_ascii=False),
                    next_seq,
                    now,
                    task_id,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
            return self._row_to_dict(row)

    def requeue_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE tasks SET
                    status = 'QUEUED',
                    stage_message = '已重新加入队列等待执行',
                    archived = 0,
                    archived_at = '',
                    error = NULL,
                    updated_at = ?
                WHERE task_id = ?
                """,
                (now, task_id),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
            return self._row_to_dict(row)

    def set_archived(self, task_id: str, archived: bool) -> Optional[Dict[str, Any]]:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE tasks SET archived = ?, archived_at = ?, updated_at = ? WHERE task_id = ?",
                (1 if archived else 0, now if archived else "", now, task_id),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
            return self._row_to_dict(row)

    def archive_batch(
        self,
        statuses: Optional[List[str]] = None,
        client_name: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        allowed_terminal = ("SUCCESS", "FAILED", "CANCELLED")
        target_statuses = [s for s in (statuses or ["SUCCESS"]) if s in allowed_terminal]
        if not target_statuses:
            return []
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        placeholders = ",".join("?" for _ in target_statuses)
        params: List[Any] = list(target_statuses)
        where = f"archived = 0 AND status IN ({placeholders})"
        clean_client = str(client_name or "").strip()
        if clean_client:
            where += " AND client_name = ?"
            params.append(clean_client)
        with self._lock, self._connect() as conn:
            rows = conn.execute(f"SELECT task_id FROM tasks WHERE {where}", params).fetchall()
            tids = [r["task_id"] for r in rows]
            if not tids:
                return []
            id_placeholders = ",".join("?" for _ in tids)
            conn.execute(
                f"UPDATE tasks SET archived = 1, archived_at = ?, updated_at = ? WHERE task_id IN ({id_placeholders})",
                [now, now] + tids,
            )
            conn.commit()
            updated_rows = conn.execute(
                f"SELECT * FROM tasks WHERE task_id IN ({id_placeholders}) ORDER BY id DESC",
                tids,
            ).fetchall()
            return [self._row_to_dict(r) for r in updated_rows if r is not None]  # type: ignore[misc]

    def delete_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
            if row is None:
                return None
            deleted = self._row_to_dict(row)
            conn.execute("DELETE FROM tasks WHERE task_id = ?", (task_id,))
            conn.commit()
            return deleted
