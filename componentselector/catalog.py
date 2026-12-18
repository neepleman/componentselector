"""Catálogo de peças conhecidas e casamento aproximado com o texto lido pelo OCR.

O OCR erra bastante em marcação gravada a laser (troca O/0, I/1, S/5, B/8...).
Em vez de confiar no texto cru, comparamos cada trecho lido com os part numbers
conhecidos numa forma "canônica" em que esses caracteres parecidos viram o mesmo,
e usamos similaridade de strings para tolerar letras faltando ou sobrando.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

try:
    from rapidfuzz import fuzz as _fuzz

    def _ratio(a: str, b: str) -> float:
        return _fuzz.ratio(a, b)

    def _partial(short: str, long: str) -> float:
        return _fuzz.partial_ratio(short, long)

except ImportError:  # pragma: no cover - alternativa sem dependência
    from difflib import SequenceMatcher

    def _ratio(a: str, b: str) -> float:
        return 100.0 * SequenceMatcher(None, a, b).ratio()

    def _partial(short: str, long: str) -> float:
        n = len(short)
        if n == 0 or n > len(long):
            return _ratio(short, long)
        return max(_ratio(short, long[i:i + n]) for i in range(len(long) - n + 1))


USER_CATALOG_NAME = "catalogo_usuario.json"

# Caracteres que o OCR costuma confundir: ambos os lados viram o mesmo símbolo.
_CONFUSIONS = str.maketrans({"O": "0", "Q": "0", "D": "0", "I": "1", "T": "1", "S": "5", "B": "8",
                             "Z": "2", "G": "6"})
_NON_ALNUM = re.compile(r"[^A-Z0-9]")

MIN_SCORE = 70.0     # abaixo disso o candidato não é mostrado
RULE_SCORE = 80.0    # pontuação de um palpite vindo de regra (prefixo conhecido)


def clean(text: str) -> str:
    """Maiúsculas, só letras e números."""
    return _NON_ALNUM.sub("", text.upper())


def canonical(text: str) -> str:
    return clean(text).translate(_CONFUSIONS)


@dataclass
class Part:
    pn: str
    category: str
    subcategory: str
    package: str = ""
    description: str = ""
    aliases: list[str] = field(default_factory=list)
    attrs: dict = field(default_factory=dict)

    @property
    def logic_level(self):
        """True, False, "parcial" ou None (desconhecido)."""
        return self.attrs.get("logic_level")

    def to_json(self) -> dict:
        d = {"pn": self.pn, "cat": self.category, "sub": self.subcategory,
             "pkg": self.package, "desc": self.description}
        if self.aliases:
            d["aliases"] = self.aliases
        if self.attrs:
            d["attrs"] = self.attrs
        return d

    @classmethod
    def from_json(cls, d: dict) -> "Part":
        return cls(pn=d["pn"], category=d["cat"], subcategory=d["sub"], package=d.get("pkg", ""),
                   description=d.get("desc", ""), aliases=list(d.get("aliases", [])),
                   attrs=dict(d.get("attrs", {})))


@dataclass
class Rule:
    pattern: re.Pattern
    category: str
    subcategory: str
    note: str = ""


@dataclass
class Candidate:
    pn: str
    score: float
    source: str                 # "catalogo" | "regra"
    part: Part                  # para "regra", uma peça provisória
    hits: int = 1               # em quantas leituras (variantes) apareceu
    note: str = ""


class Catalog:
    def __init__(self, categories: dict[str, list[str]], parts: list[Part], rules: list[Rule],
                 user_path: Path | None = None):
        self.categories = categories
        self.rules = rules
        self.user_path = user_path
        self.parts: dict[str, Part] = {}
        self._keys: list[tuple[str, str, Part]] = []   # (chave limpa, chave canônica, peça)
        for p in parts:
            self._add(p)

    # ------------------------------------------------------------------ carga
    @classmethod
    def load(cls, data_dir: Path | None = None) -> "Catalog":
        raw = json.loads(resources.files("componentselector.data").joinpath("catalog.json")
                         .read_text(encoding="utf-8"))
        categories = {k: list(v) for k, v in raw["categories"].items()}
        parts = [Part.from_json(p) for p in raw["parts"]]
        rules = [Rule(re.compile(r["pattern"]), r["cat"], r["sub"], r.get("note", ""))
                 for r in raw["rules"]]
        user_path = None
        if data_dir is not None:
            user_path = Path(data_dir) / USER_CATALOG_NAME
            if user_path.exists():
                user = json.loads(user_path.read_text(encoding="utf-8"))
                for p in user.get("parts", []):
                    part = Part.from_json(p)
                    parts.append(part)  # substitui a embutida de mesmo pn em _add
                    subs = categories.setdefault(part.category, [])
                    if part.subcategory not in subs:
                        subs.append(part.subcategory)
        return cls(categories, parts, rules, user_path)

    def _add(self, part: Part) -> None:
        old = self.parts.get(part.pn)
        if old is not None:
            self._keys = [k for k in self._keys if k[2] is not old]
        self.parts[part.pn] = part
        for key in [part.pn, *part.aliases]:
            c = clean(key)
            if len(c) >= 3:
                self._keys.append((c, canonical(c), part))

    def add_user_part(self, part: Part) -> None:
        """Acrescenta (ou substitui) uma peça e grava no catálogo do usuário."""
        self._add(part)
        subs = self.categories.setdefault(part.category, [])
        if part.subcategory not in subs:
            subs.append(part.subcategory)
        if self.user_path is None:
            return
        data = {"parts": []}
        if self.user_path.exists():
            data = json.loads(self.user_path.read_text(encoding="utf-8"))
        data["parts"] = [p for p in data.get("parts", []) if p["pn"] != part.pn] + [part.to_json()]
        self.user_path.parent.mkdir(parents=True, exist_ok=True)
        self.user_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    # ------------------------------------------------------------------ busca
    def lookup(self, text: str) -> Part | None:
        """Peça cujo part number/alias é exatamente o texto (ignorando confusões de OCR)."""
        c = clean(text)
        cc = canonical(c)
        for key, ckey, part in self._keys:
            if key == c:
                return part
        for key, ckey, part in self._keys:
            if ckey == cc:
                return part
        return None

    def score_token(self, token: str) -> list[tuple[float, Part]]:
        """Pontua um trecho limpo contra todas as chaves; devolve a melhor nota por peça."""
        t = clean(token)
        if len(t) < 3:
            return []
        ct = canonical(t)
        best: dict[str, tuple[float, Part]] = {}
        for key, ckey, part in self._keys:
            if t == key:
                s = 100.0
            elif ct == ckey:
                s = 97.0
            else:
                s = _ratio(ct, ckey)
                # trecho maior que contém o part number (ex.: IRLZ44NPBF, LM7805CT)
                if len(ct) > len(ckey) >= 4:
                    p = _partial(ckey, ct)
                    s = max(s, p * (0.85 + 0.1 * len(ckey) / len(ct)))
                # trecho menor: prefixo da marca ausente/apagado (ex.: "317T" de LM317T)
                elif len(ckey) > len(ct) >= 4 and sum(ch.isdigit() for ch in ct) >= 3:
                    p = _partial(ct, ckey)
                    s = max(s, p * (0.80 + 0.1 * len(ct) / len(ckey)))
            if s >= MIN_SCORE and s > best.get(part.pn, (0, None))[0]:
                best[part.pn] = (s, part)
        return list(best.values())

    def apply_rules(self, token: str) -> Candidate | None:
        t = clean(token)
        if len(t) < 4:
            return None
        for t in dict.fromkeys((t, _fix_digits(t))):
            cand = self._rule_for(t)
            if cand is not None:
                return cand
        return None

    def _rule_for(self, t: str) -> Candidate | None:
        for rule in self.rules:
            if rule.pattern.match(t):
                part = Part(pn=t, category=rule.category, subcategory=rule.subcategory,
                            description=rule.note)
                return Candidate(pn=t, score=RULE_SCORE, source="regra", part=part, note=rule.note)
        return None

    def match_text(self, text: str) -> list[Candidate]:
        """Candidatos para um bloco de texto do OCR (várias linhas/palavras)."""
        found: dict[str, Candidate] = {}
        for token in tokens_from_text(text):
            strong = False
            for score, part in self.score_token(token):
                strong = strong or score >= 90
                cur = found.get(part.pn)
                if cur is None or score > cur.score:
                    found[part.pn] = Candidate(pn=part.pn, score=score, source="catalogo", part=part)
            if not strong:
                cand = self.apply_rules(token)
                if cand is not None and cand.pn not in found:
                    found[cand.pn] = cand
        return sorted(found.values(), key=lambda c: (-c.score, -len(c.pn)))


_DIGIT_LOOKALIKE = {"O": "0", "Q": "0", "I": "1", "Z": "2"}


def _fix_digits(t: str) -> str:
    """Troca letra parecida com dígito quando está entre dois dígitos (IRF32O5 -> IRF3205)."""
    chars = list(t)
    for i in range(1, len(chars) - 1):
        if chars[i] in _DIGIT_LOOKALIKE and chars[i - 1].isdigit() and chars[i + 1].isdigit():
            chars[i] = _DIGIT_LOOKALIKE[chars[i]]
    return "".join(chars)


def tokens_from_text(text: str) -> list[str]:
    """Trechos a testar: cada palavra, cada linha sem espaços e pares de palavras vizinhas."""
    out: list[str] = []
    for line in text.splitlines():
        words = [clean(w) for w in line.split()]
        words = [w for w in words if w]
        # linha com muitas "palavras" é textura/ruído lido como letras: juntar gera falsos positivos
        if len(words) > 5:
            out.extend(w for w in words if len(w) >= 5)
            continue
        out.extend(words)
        if 1 < len(words) <= 4:
            out.append("".join(words))
            out.extend(a + b for a, b in zip(words, words[1:]))
    seen = set()
    return [t for t in out if len(t) >= 3 and not (t in seen or seen.add(t))]


def similar(a: str, b: str) -> float:
    """Similaridade (0-100) entre dois part numbers, ignorando confusões de OCR."""
    return _ratio(canonical(a), canonical(b))


def describe_attrs(part: Part) -> str:
    a = part.attrs
    bits = []
    if "vds_v" in a:
        bits.append(f"{a['vds_v']}V {a.get('id_a', '?')}A")
    if "vgs_th_v" in a:
        lo, hi = a["vgs_th_v"]
        bits.append(f"Vgs(th) {lo}~{hi}V")
    if "vout_v" in a:
        bits.append(f"Vout {a['vout_v']}V")
    return " ".join(bits)
