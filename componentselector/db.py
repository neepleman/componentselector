"""Inventário em SQLite: cada linha é uma leitura confirmada (uma peça ou um lote igual)."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from .catalog import Part

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    part_number  TEXT NOT NULL,
    category     TEXT NOT NULL,
    subcategory  TEXT NOT NULL,
    package      TEXT,
    description  TEXT,
    attributes   TEXT,               -- JSON
    quantity     INTEGER NOT NULL DEFAULT 1,
    slot         INTEGER,            -- espaço da caixa (fase 3)
    source       TEXT,               -- catalogo | regra | manual
    ocr_text     TEXT,
    image_path   TEXT,
    created_at   TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_items_pn  ON items(part_number);
CREATE INDEX IF NOT EXISTS idx_items_cat ON items(category, subcategory);
"""


@dataclass
class Item:
    id: int
    part_number: str
    category: str
    subcategory: str
    package: str
    description: str
    attributes: dict
    quantity: int
    slot: int | None
    source: str
    ocr_text: str
    image_path: str
    created_at: str

    @property
    def logic_level(self):
        return self.attributes.get("logic_level")


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    def add_item(self, part: Part, quantity: int = 1, source: str = "", ocr_text: str = "",
                 image_path: str = "") -> int:
        cur = self.conn.execute(
            "INSERT INTO items (part_number, category, subcategory, package, description,"
            " attributes, quantity, source, ocr_text, image_path) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (part.pn, part.category, part.subcategory, part.package, part.description,
             json.dumps(part.attrs, ensure_ascii=False), quantity, source, ocr_text, image_path))
        self.conn.commit()
        return cur.lastrowid

    def set_image(self, item_id: int, image_path: str) -> None:
        self.conn.execute("UPDATE items SET image_path=? WHERE id=?", (image_path, item_id))
        self.conn.commit()

    def delete_item(self, item_id: int) -> bool:
        cur = self.conn.execute("DELETE FROM items WHERE id=?", (item_id,))
        self.conn.commit()
        return cur.rowcount > 0

    def last_item(self) -> Item | None:
        row = self.conn.execute("SELECT * FROM items ORDER BY id DESC LIMIT 1").fetchone()
        return _item(row) if row else None

    def search(self, text: str = "", logic_level: bool = False) -> list[Item]:
        sql = "SELECT * FROM items WHERE 1=1"
        args: list = []
        if text:
            like = f"%{text}%"
            sql += (" AND (part_number LIKE ? OR category LIKE ? OR subcategory LIKE ?"
                    " OR description LIKE ? OR package LIKE ?)")
            args += [like] * 5
        if logic_level:
            sql += (" AND (json_extract(attributes, '$.logic_level') IN (1, 'parcial')"
                    " OR subcategory LIKE '%logic level%')")
        sql += " ORDER BY category, subcategory, part_number, id"
        return [_item(r) for r in self.conn.execute(sql, args)]

    def summary(self) -> list[sqlite3.Row]:
        """Totais por categoria/subcategoria/part number."""
        return list(self.conn.execute(
            "SELECT category, subcategory, part_number, SUM(quantity) AS qty, COUNT(*) AS readings"
            " FROM items GROUP BY category, subcategory, part_number"
            " ORDER BY category, subcategory, qty DESC, part_number"))

    def totals(self) -> tuple[int, int]:
        row = self.conn.execute("SELECT COALESCE(SUM(quantity),0), COUNT(DISTINCT part_number)"
                                " FROM items").fetchone()
        return int(row[0]), int(row[1])


def _item(row: sqlite3.Row) -> Item:
    d = dict(row)
    d["attributes"] = json.loads(d["attributes"] or "{}")
    for k in ("package", "description", "source", "ocr_text", "image_path"):
        d[k] = d[k] or ""
    return Item(**d)
