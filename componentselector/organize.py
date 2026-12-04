"""Fase 3: em qual espaço da caixa organizadora cada peça fica.

A caixa tem 17 espaços: 1–5 grandes (≈100 TO-220) e 6–17 pequenos (≈50 TO-220). O 17 é sempre
"Diversos". Cada espaço tem *regras* (categoria, subcategoria ou part number); uma peça vai para o
espaço cuja regra é a mais específica que a descreve.

Volume é medido em "TO-220 equivalentes", estimado pelo encapsulamento.

O plano é refeito a partir do inventário inteiro: categorias grandes são divididas
(categoria → subcategoria → part number com muitas peças, ex. um espaço só para o 7805) enquanto
houver espaços livres; e os espaços são escolhidos de modo a mexer o mínimo no que já está guardado.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

BIG_SLOTS = (1, 2, 3, 4, 5)
SMALL_SLOTS = tuple(range(6, 18))
ALL_SLOTS = BIG_SLOTS + SMALL_SLOTS
DIVERSOS = 17
CAP_BIG = 100.0
CAP_SMALL = 50.0

# quando dividir um grupo para abrir um espaço novo
PEEL_MIN = 15.0       # o pedaço que sai precisa ter pelo menos isso (TO-220 eq.)
PEEL_CROWDED = 40.0   # ...e o grupo de origem precisa estar cheio assim
PEEL_MANY = 25.0      # ...ou o pedaço sozinho já ser grande (ex. "muitos 7805")
REMAIN_MIN = 5.0      # ...e o que fica no grupo de origem precisa justificar um espaço


def capacity(slot: int) -> float:
    return CAP_BIG if slot in BIG_SLOTS else CAP_SMALL


# ---------------------------------------------------------------------- volume
_FIXED = [
    ("MULTIWATT", 2.0), ("TO-247", 2.0), ("TOP-3", 2.0), ("TO-3P", 2.0), ("TO-220", 1.0),
    ("TO-263", 0.8), ("D2PAK", 0.8), ("TO-252", 0.4), ("DPAK", 0.4), ("TO-126", 0.6),
    ("TO-92", 0.25), ("TO-18", 0.2), ("TO-39", 0.3), ("SOT-223", 0.2), ("SOT", 0.05),
    ("SSOP", 0.15), ("SOP", 0.15), ("SO-", 0.15), ("DO-201", 0.3), ("DO-41", 0.15),
    ("DO-35", 0.08), ("TO-3", 4.0),
]
_DIP = re.compile(r"DIP-?(\d+)")


def package_volume(pkg: str) -> float:
    """Volume de uma peça em TO-220 equivalentes (1 TO-220 = 1,0)."""
    p = (pkg or "").upper().replace(" ", "")
    m = _DIP.search(p)
    if m:
        return max(0.3, int(m.group(1)) * 0.075)
    if p.startswith("DIP"):
        return 0.8
    for prefix, vol in _FIXED:
        if p.startswith(prefix):
            return vol
    return 1.0   # desconhecido: conta como um TO-220 para não subestimar


# ---------------------------------------------------------------------- regras
@dataclass(frozen=True)
class Rule:
    kind: str                # "pn" | "sub" | "cat" | "any"
    cat: str = ""
    sub: str = ""
    pn: str = ""

    SPEC = {"pn": 3, "sub": 2, "cat": 1, "any": 0}

    def matches(self, cat: str, sub: str, pn: str) -> bool:
        if self.kind == "any":
            return True
        if self.kind == "cat":
            return cat == self.cat
        if self.kind == "sub":
            return cat == self.cat and sub == self.sub
        return pn == self.pn

    @property
    def specificity(self) -> int:
        return self.SPEC[self.kind]

    def to_json(self) -> dict:
        return {k: v for k, v in (("kind", self.kind), ("cat", self.cat), ("sub", self.sub),
                                  ("pn", self.pn)) if v}

    @classmethod
    def from_json(cls, d: dict) -> "Rule":
        return cls(d["kind"], d.get("cat", ""), d.get("sub", ""), d.get("pn", ""))

    def label(self) -> str:
        if self.kind == "pn":
            return self.pn
        if self.kind == "sub":
            return f"{self.cat} › {self.sub}"
        if self.kind == "cat":
            return self.cat
        return "Diversos"


@dataclass
class Slot:
    number: int
    label: str = ""
    rules: list[Rule] = field(default_factory=list)

    @property
    def free(self) -> bool:
        return not self.rules


def empty_box() -> dict[int, Slot]:
    box = {n: Slot(n) for n in ALL_SLOTS}
    box[DIVERSOS] = Slot(DIVERSOS, "Diversos", [Rule("any")])
    return box


def route(box: dict[int, Slot], cat: str, sub: str, pn: str) -> int | None:
    """Espaço de destino de uma peça, ou None se nenhum espaço a descreve (fora o Diversos)."""
    best, best_spec = None, -1.0
    for slot in sorted(box.values(), key=lambda s: s.number):
        for r in slot.rules:
            if r.matches(cat, sub, pn):
                spec = r.specificity
            elif r.kind != "any" and r.cat == cat:
                spec = 0.5          # mesma categoria, outra subcategoria: melhor que Diversos
            else:
                continue
            if spec > best_spec:
                best, best_spec = slot.number, spec
    if best_spec <= 0:
        return None                 # só o Diversos aceitaria
    return best


def open_slot_for(box: dict[int, Slot], cat: str) -> int:
    """Abre o próximo espaço livre para uma categoria nova (ou devolve o Diversos)."""
    # As primeiras peças lidas tendem a ser das categorias mais numerosas, então os
    # espaços grandes (1–5) são abertos primeiro.
    for n in ALL_SLOTS:
        if n != DIVERSOS and box[n].free:
            box[n].rules = [Rule("cat", cat)]
            box[n].label = cat
            return n
    return DIVERSOS


# ---------------------------------------------------------------------- plano
@dataclass(frozen=True)
class Group:
    """Um part number no inventário, com seu volume total."""
    cat: str
    sub: str
    pn: str
    volume: float


def _owner(units: list[Rule], g: Group) -> Rule | None:
    best = None
    for u in units:
        if u.matches(g.cat, g.sub, g.pn) and (best is None or u.specificity > best.specificity):
            best = u
    return best


def _volumes(units: list[Rule], groups: list[Group]) -> dict[Rule, float]:
    vols = {u: 0.0 for u in units}
    for g in groups:
        o = _owner(units, g)
        if o is not None:
            vols[o] += g.volume
    return vols


def _peel_options(unit: Rule, units: list[Rule], groups: list[Group]) -> list[tuple[Rule, float]]:
    """Pedaços que podem sair do grupo, do mais geral ao mais específico:
    a maior subcategoria e o part number mais numeroso."""
    mine = [g for g in groups if _owner(units, g) == unit]
    opts: list[tuple[Rule, float]] = []
    if unit.kind == "cat":
        subs: dict[str, float] = {}
        for g in mine:
            subs[g.sub] = subs.get(g.sub, 0) + g.volume
        if len(subs) > 1:
            sub, vol = max(subs.items(), key=lambda kv: kv[1])
            opts.append((Rule("sub", unit.cat, sub), vol))
    if unit.kind in ("cat", "sub"):
        pns: dict[tuple, float] = {}
        for g in mine:
            pns[(g.sub, g.pn)] = pns.get((g.sub, g.pn), 0) + g.volume
        if len(pns) > 1:
            (sub, pn), vol = max(pns.items(), key=lambda kv: kv[1])
            opts.append((Rule("pn", unit.cat, sub, pn), vol))
    return opts


def plan_units(groups: list[Group], n_slots: int = len(ALL_SLOTS) - 1) -> tuple[list[Rule], list[Rule]]:
    """Divide o inventário em até n_slots grupos (+ os que vão para o Diversos)."""
    cats: dict[str, float] = {}
    for g in groups:
        cats[g.cat] = cats.get(g.cat, 0) + g.volume
    units = [Rule("cat", c) for c in sorted(cats, key=lambda c: -cats[c])]
    diversos: list[Rule] = []
    while len(units) > n_slots:                     # categorias demais: as menores vão para o Diversos
        diversos.append(units.pop())

    while len(units) < n_slots:
        vols = _volumes(units, groups)
        best = None
        for u in units:
            uvol = vols[u]
            for child, cvol in _peel_options(u, units, groups):
                must = uvol > CAP_BIG * 0.9
                want = cvol >= PEEL_MIN and (uvol > PEEL_CROWDED or cvol >= PEEL_MANY)
                # não vale abrir espaço se o que sobra no grupo de origem é quase nada
                if (must or (want and uvol - cvol >= REMAIN_MIN)) and (best is None or uvol > best[0]):
                    best = (uvol, child)
                    break
        if best is None:
            break
        units.append(best[1])
    return units, diversos


def unit_label(unit: Rule, units: list[Rule]) -> str:
    base = unit.label()
    if unit.kind == "pn":
        return base + (f" ({unit.sub})" if unit.sub else "")
    carved = any(u is not unit and u.cat == unit.cat and u.specificity > unit.specificity
                 and (unit.kind == "cat" or u.sub == unit.sub) for u in units)
    return base + (" (demais)" if carved else "")


@dataclass
class Placed:
    """Peças fisicamente num espaço (slot None = pilha de lidos ainda não guardados)."""
    slot: int | None
    cat: str
    sub: str
    pn: str
    volume: float


def plan_box(placed: list[Placed], current: dict[int, Slot] | None = None) -> dict[int, Slot]:
    """Plano completo para a caixa, mexendo o mínimo no que já está guardado.

    `current` (a caixa atual) serve de desempate: um grupo que já tem espaço mantém o número,
    mesmo que o espaço ainda esteja vazio.
    """
    groups_d: dict[tuple, float] = {}
    for p in placed:
        groups_d[(p.cat, p.sub, p.pn)] = groups_d.get((p.cat, p.sub, p.pn), 0) + p.volume
    groups = [Group(c, s, n, v) for (c, s, n), v in groups_d.items()]
    units, diversos = plan_units(groups)
    vols = _volumes(units, groups)

    # quanto de cada grupo já está em cada espaço
    overlap: dict[tuple[Rule, int], float] = {}
    for p in placed:
        if p.slot is None:
            continue
        o = _owner(units, Group(p.cat, p.sub, p.pn, 0))
        if o is not None:
            overlap[(o, p.slot)] = overlap.get((o, p.slot), 0) + p.volume
    if current:
        for n, slot in current.items():
            for r in slot.rules:
                if r in units:
                    overlap[(r, n)] = overlap.get((r, n), 0) + 1e-3

    def ov_big(u):
        return sum(overlap.get((u, s), 0) for s in BIG_SLOTS)

    def ov_small(u):
        return sum(overlap.get((u, s), 0) for s in SMALL_SLOTS)

    # quem fica nos espaços grandes: 1) os que não cabem num pequeno; 2) os que já estão num
    # grande; 3) grupos ainda não guardados, dos maiores para os menores. Um grupo já guardado
    # num espaço pequeno só sobe se não couber mais nele (evita mudança à toa).
    by_vol = sorted(units, key=lambda u: -vols[u])
    big = [u for u in by_vol if vols[u] > CAP_SMALL * 0.9][:len(BIG_SLOTS)]
    candidates = sorted((u for u in units if ov_big(u) > 0), key=lambda u: -ov_big(u)) + \
        [u for u in by_vol if ov_big(u) == 0 and ov_small(u) == 0]
    for u in candidates:
        if len(big) >= len(BIG_SLOTS):
            break
        if u not in big:
            big.append(u)
    small = [u for u in units if u not in big]

    box = empty_box()
    for members, slots in ((big, list(BIG_SLOTS)), (small, [s for s in SMALL_SLOTS if s != DIVERSOS])):
        pairs = sorted(((overlap.get((u, s), 0), u, s) for u in members for s in slots),
                       key=lambda t: -t[0])
        done_u, done_s = set(), set()
        for ov, u, s in pairs:                      # primeiro mantém o que já está no lugar
            if ov <= 0:
                break
            if u in done_u or s in done_s:
                continue
            box[s].rules, box[s].label = [u], unit_label(u, units)
            done_u.add(u)
            done_s.add(s)
        rest_slots = [s for s in slots if s not in done_s]
        for u in sorted((u for u in members if u not in done_u), key=lambda u: -vols[u]):
            s = rest_slots.pop(0)
            box[s].rules, box[s].label = [u], unit_label(u, units)

    if diversos:
        box[DIVERSOS].rules = [Rule("any")] + diversos
        box[DIVERSOS].label = "Diversos: " + ", ".join(u.cat for u in diversos)
    return box


# ---------------------------------------------------------------------- reorganização
@dataclass
class Move:
    source: int | None              # None = pilha de lidos
    dest: int
    volume: float
    pieces: int


def pending_moves(box: dict[int, Slot], placed_items) -> dict[int | None, list[Move]]:
    """Para cada espaço de origem, o que precisa sair e para onde.

    placed_items: iterável de (slot, cat, sub, pn, volume, quantity).
    """
    out: dict[int | None, dict[int, Move]] = {}
    for slot, cat, sub, pn, vol, qty in placed_items:
        dest = route(box, cat, sub, pn) or DIVERSOS
        if dest == slot:
            continue
        m = out.setdefault(slot, {}).setdefault(dest, Move(slot, dest, 0.0, 0))
        m.volume += vol
        m.pieces += qty
    return {s: sorted(d.values(), key=lambda m: m.dest) for s, d in out.items()}
