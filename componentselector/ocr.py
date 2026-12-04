"""Leitura offline da marcação do componente: pré-processamento (OpenCV) + OCR.

Backends:
  * tesseract (padrão): leve, instala em qualquer sistema.
  * easyocr (opcional): costuma ler melhor marcação gravada, mas instala o PyTorch (~1 GB).
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Iterator

import cv2
import numpy as np

ALLOWED_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-"
TARGET_SIZE = 1400        # maior lado após ampliar: texto pequeno lê melhor ampliado

ROTATIONS = {
    0: None,
    180: cv2.ROTATE_180,
    90: cv2.ROTATE_90_CLOCKWISE,
    270: cv2.ROTATE_90_COUNTERCLOCKWISE,
}


class OcrUnavailable(RuntimeError):
    pass


# ---------------------------------------------------------------------- backends
class TesseractBackend:
    name = "tesseract"

    def __init__(self, psm: int = 11):
        try:
            import pytesseract
        except ImportError as e:
            raise OcrUnavailable("Pacote pytesseract não instalado: pip install pytesseract") from e
        cmd = _find_tesseract()
        if cmd is None:
            raise OcrUnavailable(
                "Executável do Tesseract não encontrado.\n"
                "  Windows: instale de https://github.com/UB-Mannheim/tesseract/wiki e/ou defina\n"
                "           a variável TESSERACT_CMD com o caminho do tesseract.exe\n"
                "  Linux:   sudo apt install tesseract-ocr\n"
                "  macOS:   brew install tesseract")
        pytesseract.pytesseract.tesseract_cmd = cmd
        self._tess = pytesseract
        # psm 11 = texto esparso: tolera fundo, logos e linhas soltas
        self._config = f"--oem 1 --psm {psm} -c tessedit_char_whitelist={ALLOWED_CHARS}"

    def read(self, img: np.ndarray) -> str:
        return self._tess.image_to_string(img, config=self._config)


class EasyOcrBackend:
    name = "easyocr"

    def __init__(self, gpu: bool = False):
        try:
            import easyocr
        except ImportError as e:
            raise OcrUnavailable("EasyOCR não instalado: pip install easyocr") from e
        self._reader = easyocr.Reader(["en"], gpu=gpu, verbose=False)

    def read(self, img: np.ndarray) -> str:
        lines = self._reader.readtext(img, detail=0, allowlist=ALLOWED_CHARS, paragraph=False)
        return "\n".join(lines)


def make_backend(name: str = "tesseract"):
    if name == "tesseract":
        return TesseractBackend()
    if name == "easyocr":
        return EasyOcrBackend()
    raise ValueError(f"backend de OCR desconhecido: {name}")


def _find_tesseract() -> str | None:
    env = os.environ.get("TESSERACT_CMD")
    if env and Path(env).exists():
        return env
    found = shutil.which("tesseract")
    if found:
        return found
    if sys.platform.startswith("win"):
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                     os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                     os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
            cand = Path(base) / "Tesseract-OCR" / "tesseract.exe"
            if cand.exists():
                return str(cand)
    return None


# ---------------------------------------------------------------------- imagem
def center_crop(img: np.ndarray, fraction: float) -> np.ndarray:
    if fraction >= 1.0:
        return img
    h, w = img.shape[:2]
    ch, cw = int(h * fraction), int(w * fraction)
    y, x = (h - ch) // 2, (w - cw) // 2
    return img[y:y + ch, x:x + cw]


def sharpness(img: np.ndarray) -> float:
    """Variância do Laplaciano: quanto maior, mais nítido (ajuda a focar o microscópio)."""
    gray = img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def _dark_text_on_light(binary: np.ndarray) -> np.ndarray:
    # Corpo do componente é escuro e o texto claro; o OCR prefere texto escuro em fundo claro.
    return 255 - binary if binary.mean() < 127 else binary


def _despeckle(binary: np.ndarray) -> np.ndarray:
    """Remove manchas pequenas (textura do corpo, poeira) de uma imagem texto-escuro/fundo-claro."""
    ink = 255 - binary
    n, labels, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    if n <= 1:
        return binary
    area_min = max(25, int(binary.size * 4e-5))
    h_min = binary.shape[0] * 0.012
    keep = np.zeros(n, bool)
    keep[1:] = (stats[1:, cv2.CC_STAT_AREA] >= area_min) & (stats[1:, cv2.CC_STAT_HEIGHT] >= h_min)
    return np.where(keep[labels], 0, 255).astype(np.uint8)


def variants(img: np.ndarray) -> list[tuple[str, np.ndarray]]:
    """Versões pré-processadas da mesma foto; cada uma favorece um tipo de marcação."""
    gray = img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    # tira o ruído/textura na resolução original, antes que a ampliação o espalhe
    gray = cv2.medianBlur(gray, 3)
    gray = cv2.bilateralFilter(gray, 7, 40, 7)
    h, w = gray.shape
    scale = TARGET_SIZE / max(h, w)
    if scale > 1.05:
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    clahe = cv2.createCLAHE(clipLimit=1.5, tileGridSize=(4, 4)).apply(gray)
    clahe = cv2.GaussianBlur(clahe, (5, 5), 0)
    _, otsu = cv2.threshold(clahe, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    block = (max(clahe.shape) // 30) | 1
    adaptive = cv2.adaptiveThreshold(clahe, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                     cv2.THRESH_BINARY, block, -12)
    return [
        ("otsu", _despeckle(_dark_text_on_light(otsu))),          # bom contraste
        ("adaptativo", _despeckle(_dark_text_on_light(adaptive))),  # iluminação desigual
        ("contraste", clahe),                                     # o OCR binariza sozinho
    ]


def read_all(img: np.ndarray, backend, rotations=(0, 180, 90, 270)) -> Iterator[tuple[str, str]]:
    """Gera (nome_da_variante, texto) para cada rotação × pré-processamento.

    É um gerador para que quem chama possa parar cedo ao achar um casamento forte.
    """
    base = variants(img)
    for rot in rotations:
        code = ROTATIONS[rot]
        for name, v in base:
            vr = v if code is None else cv2.rotate(v, code)
            yield f"{name}@{rot}°", backend.read(vr)
