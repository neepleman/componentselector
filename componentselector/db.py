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
CREATE TABLE IF NOT EXISTS slots (
    slot   INTEGER PRIMARY KEY,
    label  TEXT NOT NULL DEFAULT '',
    rules  TEXT NOT NULL DEFAULT '[]'   -- JSON: regras de organize.Rule
);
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


    # ------------------------------------------------------------ caixa (fase 3)
    def load_box(self):
        from .organize import Rule, Slot, empty_box
        box = empty_box()
        rows = list(self.conn.execute("SELECT slot, label, rules FROM slots"))
        for r in rows:
            box[r["slot"]] = Slot(r["slot"], r["label"], [Rule.from_json(x) for x in json.loads(r["rules"])])
        return box

    def has_box(self) -> bool:
        return self.conn.execute("SELECT COUNT(*) FROM slots").fetchone()[0] > 0

    def save_box(self, box) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM slots")
            self.conn.executemany(
                "INSERT INTO slots (slot, label, rules) VALUES (?,?,?)",
                [(s.number, s.label, json.dumps([r.to_json() for r in s.rules], ensure_ascii=False))
                 for s in box.values()])

    def set_slot(self, item_id: int, slot: int | None) -> None:
        self.conn.execute("UPDATE items SET slot=? WHERE id=?", (slot, item_id))
        self.conn.commit()

    def items_in(self, slot: int | None) -> list[Item]:
        if slot is None:
            rows = self.conn.execute("SELECT * FROM items WHERE slot IS NULL ORDER BY id")
        else:
            rows = self.conn.execute("SELECT * FROM items WHERE slot=? ORDER BY id", (slot,))
        return [_item(r) for r in rows]

    def all_items(self) -> list[Item]:
        return [_item(r) for r in self.conn.execute("SELECT * FROM items ORDER BY id")]

    def move(self, pn: str, source: int | None, dest: int | None, qty: int) -> int:
        """Move até qty peças de um part number entre espaços; devolve quantas moveu."""
        moved = 0
        for it in self.items_in(source):
            if it.part_number != pn or moved >= qty:
                continue
            take = min(it.quantity, qty - moved)
            if take == it.quantity:
                self.conn.execute("UPDATE items SET slot=? WHERE id=?", (dest, it.id))
            else:
                self.conn.execute("UPDATE items SET quantity=quantity-? WHERE id=?", (take, it.id))
                self.conn.execute(
                    "INSERT INTO items (part_number, category, subcategory, package, description,"
                    " attributes, quantity, slot, source, ocr_text, image_path, created_at)"
                    " SELECT part_number, category, subcategory, package, description, attributes,"
                    " ?, ?, source, ocr_text, image_path, created_at FROM items WHERE id=?",
                    (take, dest, it.id))
            moved += take
        self.conn.commit()
        return moved

    def move_all(self, source: int, dest: int, only=None) -> int:
        """Move todas as peças de um espaço (opcionalmente só as que `only(item)` aceita)."""
        n = 0
        for it in self.items_in(source):
            if only is None or only(it):
                self.conn.execute("UPDATE items SET slot=? WHERE id=?", (dest, it.id))
                n += it.quantity
        self.conn.commit()
        return n


def _item(row: sqlite3.Row) -> Item:
    d = dict(row)
    d["attributes"] = json.loads(d["attributes"] or "{}")
    for k in ("package", "description", "source", "ocr_text", "image_path"):
        d[k] = d[k] or ""
    return Item(**d)
