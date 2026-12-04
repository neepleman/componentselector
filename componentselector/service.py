"""Operações de inventário e caixa sem interface (usadas pela janela)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .catalog import Catalog, Part
from .db import Database, Item
from .organize import (BIG_SLOTS, Placed, Slot, capacity, empty_box, open_slot_for, package_volume,
                       pending_moves, plan_box, route)


@dataclass
class Instruction:
    kind: str                 # "reler" | "mover" | "pilha"
    source: int | None
    dests: list[int]
    pieces: int

    def text(self) -> str:
        if self.kind == "mover":
            return f"Mova TUDO do espaço {self.source} para o espaço {self.dests[0]} ({self.pieces} peças; não precisa reler)"
        if self.kind == "pilha":
            return f"Guarde a pilha de lidos ({self.pieces} peças): modo Reler → pilha"
        dests = ", ".join(map(str, self.dests))
        return f"Releia o espaço {self.source}: {self.pieces} peça(s) vão para {dests}"


@dataclass
class Proposal:
    box: dict[int, Slot]
    changes: list[tuple[int, str, str]]     # (espaço, rótulo antigo, rótulo novo)
    pieces_to_move: int


class Inventory:
    def __init__(self, data_dir: Path):
        self.data = Path(data_dir)
        self.data.mkdir(parents=True, exist_ok=True)
        self.images = self.data / "imagens"
        self.images.mkdir(exist_ok=True)
        self.catalog = Catalog.load(self.data)
        self.db = Database(self.data / "inventario.db")
        self.box = self._ensure_box()

    def close(self) -> None:
        self.db.close()

    # ------------------------------------------------------------ caixa
    def _placed(self) -> list[Placed]:
        return [Placed(it.slot, it.category, it.subcategory, it.part_number,
                       package_volume(it.package) * it.quantity) for it in self.db.all_items()]

    def _ensure_box(self) -> dict[int, Slot]:
        if self.db.has_box():
            return self.db.load_box()
        placed = self._placed()
        box = plan_box(placed) if placed else empty_box()
        self.db.save_box(box)
        return box

    def fill(self, n: int) -> float:
        return sum(package_volume(it.package) * it.quantity for it in self.db.items_in(n))

    @staticmethod
    def capacity(n: int) -> float:
        return capacity(n)

    @staticmethod
    def is_big(n: int) -> bool:
        return n in BIG_SLOTS

    def destination(self, part: Part) -> tuple[int, bool]:
        """(espaço, abriu_espaço_novo)."""
        dest = route(self.box, part.category, part.subcategory, part.pn)
        if dest is not None:
            return dest, False
        dest = open_slot_for(self.box, part.category)
        self.db.save_box(self.box)
        return dest, self.box[dest].label == part.category

    def slot_items(self, n: int | None) -> list[Item]:
        return self.db.items_in(n)

    def pile_count(self) -> int:
        return sum(i.quantity for i in self.db.items_in(None))

    # ------------------------------------------------------------ peças
    def add_new(self, part: Part, qty: int, source: str, raw: str, img=None) -> tuple[int, int, bool]:
        """Registra peça nova já no espaço de destino: (id, espaço, abriu_espaço)."""
        import cv2
        dest, opened = self.destination(part)
        item_id = self.db.add_item(part, qty, source, raw)
        self.db.set_slot(item_id, dest)
        if img is not None:
            path = self.images / f"{item_id:05d}_{part.pn}.jpg"
            cv2.imwrite(str(path), img)
            self.db.set_image(item_id, str(path))
        return item_id, dest, opened

    def default_qty(self, part: Part, source: int | None) -> int:
        return max(1, sum(i.quantity for i in self.db.items_in(source) if i.part_number == part.pn))

    def reread(self, part: Part, qty: int, source_slot: int | None, source: str, raw: str) -> tuple[int, bool, int]:
        """Peça relida de um espaço (ou da pilha): (destino, fica, peças_não_registradas)."""
        dest, _ = self.destination(part)
        if dest == source_slot:
            return dest, True, 0
        moved = self.db.move(part.pn, source_slot, dest, qty)
        extra = qty - moved
        if extra > 0:
            item_id = self.db.add_item(part, extra, source, raw)
            self.db.set_slot(item_id, dest)
        return dest, False, extra

    def undo_last(self) -> Item | None:
        last = self.db.last_item()
        if last:
            self.db.delete_item(last.id)
        return last

    def leftovers(self, source_slot: int | None) -> list[Item]:
        return [i for i in self.db.items_in(source_slot)
                if route(self.box, i.category, i.subcategory, i.part_number) != source_slot]

    # ------------------------------------------------------------ reorganização
    def _rows(self):
        return [(it.slot, it.category, it.subcategory, it.part_number,
                 package_volume(it.package) * it.quantity, it.quantity) for it in self.db.all_items()]

    def proposal(self) -> Proposal | None:
        """Plano melhor que o atual, ou None se o atual já é o melhor."""
        placed = self._placed()
        if not placed:
            return None
        new = plan_box(placed, current=self.box)

        def rules_of(box):
            return {n: sorted((r.kind, r.cat, r.sub, r.pn) for r in s.rules) for n, s in box.items()}

        if rules_of(new) == rules_of(self.box):
            if any(self.box[n].label != new[n].label for n in new):
                self.apply(new)
            return None
        changes = [(n, self.box[n].label, new[n].label) for n in sorted(new)
                   if (self.box[n].label or "") != (new[n].label or "")]
        moves = pending_moves(new, self._rows())
        pieces = sum(m.pieces for src, ms in moves.items() if src is not None for m in ms)
        return Proposal(new, changes, pieces)

    def apply(self, box: dict[int, Slot]) -> None:
        self.box = box
        self.db.save_box(box)

    def instructions(self) -> list[Instruction]:
        moves = pending_moves(self.box, self._rows())
        out = []
        for src in sorted((s for s in moves if s is not None)):
            ms = moves[src]
            leaving = sum(m.pieces for m in ms)
            total = sum(i.quantity for i in self.db.items_in(src))
            if len(ms) == 1 and leaving == total:
                out.append(Instruction("mover", src, [ms[0].dest], leaving))
            else:
                out.append(Instruction("reler", src, [m.dest for m in ms], leaving))
        if None in moves:
            out.append(Instruction("pilha", None, [], sum(m.pieces for m in moves[None])))
        return out

    def move_all(self, source: int, dest: int) -> int:
        return self.db.move_all(source, dest)

    # ------------------------------------------------------------ etiquetas
    def write_labels(self) -> Path:
        """Página HTML com as etiquetas dos 17 espaços, pronta para imprimir."""
        import html
        cards = []
        for n in sorted(self.box):
            s = self.box[n]
            counts: dict[str, int] = {}
            for it in self.db.items_in(n):
                counts[it.part_number] = counts.get(it.part_number, 0) + it.quantity
            top = sorted(counts.items(), key=lambda kv: -kv[1])[:8]
            contents = ", ".join(f"{html.escape(pn)} ({q})" for pn, q in top) or "&nbsp;"
            cls = "big" if n in BIG_SLOTS else "small"
            cards.append(f'<div class="card {cls}"><div class="num">{n}</div>'
                         f'<div class="label">{html.escape(s.label or "livre")}</div>'
                         f'<div class="contents">{contents}</div></div>')
        doc = f"""<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">
    <title>Etiquetas da caixa organizadora</title><style>
    body{{font-family:Arial,Helvetica,sans-serif;margin:10mm}}
    .grid{{display:flex;flex-wrap:wrap;gap:4mm}}
    .card{{border:1px dashed #555;padding:3mm;box-sizing:border-box;break-inside:avoid}}
    .big{{width:80mm;min-height:30mm}} .small{{width:55mm;min-height:22mm}}
    .num{{font-size:20pt;font-weight:bold;float:left;margin-right:3mm}}
    .label{{font-size:11pt;font-weight:bold}} .contents{{font-size:7pt;color:#333;margin-top:2mm;clear:both}}
    @media print{{.hint{{display:none}}}}
    </style></head><body><p class="hint">Imprima (Ctrl+P) e recorte nas linhas tracejadas.</p>
    <div class="grid">{''.join(cards)}</div></body></html>"""
        out = self.data / "etiquetas.html"
        out.write_text(doc, encoding="utf-8")
        return out
