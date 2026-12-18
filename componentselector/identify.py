"""Junta OCR + catálogo: dada uma foto, devolve os candidatos mais prováveis."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np

from .catalog import Candidate, Catalog, similar
from .ocr import read_all

STOP_SCORE = 97.0     # casamento tão bom que não vale testar mais nada
GOOD_SCORE = 85.0     # ao fim de uma rotação com um candidato assim, não testa as outras
WEAK_SCORE = 80.0     # havendo candidato bom, os abaixo disso são só ruído
MAX_CANDIDATES = 6


@dataclass
class IdentifyResult:
    candidates: list[Candidate]
    texts: list[tuple[str, str]] = field(default_factory=list)   # (variante, texto cru)
    elapsed: float = 0.0
    source_text: dict[str, str] = field(default_factory=dict)    # pn -> leitura que o gerou

    @property
    def best(self) -> Candidate | None:
        return self.candidates[0] if self.candidates else None

    def raw_text(self) -> str:
        """Texto da leitura que gerou o melhor candidato (ou a primeira não vazia)."""
        text = self.source_text.get(self.best.pn, "") if self.best else ""
        if not text:
            text = next((t for _, t in self.texts if t.strip()), "")
        return " | ".join(line.strip() for line in text.splitlines() if line.strip())


def identify(img: np.ndarray, backend, catalog: Catalog, rotations=(0, 180, 90, 270)) -> IdentifyResult:
    t0 = time.perf_counter()
    merged: dict[str, Candidate] = {}
    texts: list[tuple[str, str]] = []
    source_text: dict[str, str] = {}
    last_rot = None
    single = getattr(backend, "single_pass", False)
    for rot, name, read in read_all(img, backend, rotations):
        # Com candidato bom, não tenta mais nada (Tesseract: ao trocar de rotação; EasyOCR: a cada
        # passada). No EasyOCR um palpite por prefixo também basta: é peça fora do catálogo
        # lida com clareza, e insistir nas outras rotações só gastaria tempo.
        if merged and (single or (last_rot is not None and rot != last_rot)):
            best = max(merged.values(), key=lambda c: c.score)
            if best.score >= GOOD_SCORE or (single and best.source == "regra"):
                break
        last_rot = rot
        text = read()
        texts.append((name, text))
        for cand in catalog.match_text(text):
            cur = merged.get(cand.pn)
            if cur is None:
                merged[cand.pn] = cand
                source_text[cand.pn] = text
            else:
                cur.hits += 1
                if cand.score > cur.score:
                    cur.score, cur.source, cur.part, cur.note = cand.score, cand.source, cand.part, cand.note
                    source_text[cand.pn] = text
        if merged and max(c.score for c in merged.values()) >= STOP_SCORE:
            break
    # leitura repetida em várias variantes aumenta a confiança
    for c in merged.values():
        c.score = min(100.0, c.score + 2 * (c.hits - 1))
    ranked = sorted(merged.values(), key=lambda c: (-c.score, -len(c.pn)))
    # palpite por prefixo que é só uma leitura torta de uma peça já reconhecida: descarta
    strong = [c.pn for c in ranked if c.source == "catalogo" and c.score >= 90]
    ranked = [c for c in ranked
              if not (c.source == "regra" and any(similar(c.pn, pn) >= 80 for pn in strong))]
    if ranked and ranked[0].score >= GOOD_SCORE:
        ranked = [c for c in ranked if c.score >= WEAK_SCORE]
    return IdentifyResult(ranked[:MAX_CANDIDATES], texts, time.perf_counter() - t0, source_text)
