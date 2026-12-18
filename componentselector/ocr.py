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
from typing import Callable, Iterator

import cv2
import numpy as np

ALLOWED_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-"
TARGET_SIZE = 1400        # maior lado para o pré-processamento
TEXT_HEIGHT = 40          # altura de letra (px) em que o Tesseract lê melhor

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

    def __init__(self):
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
        self._config = "--oem 1 --psm {} -c tessedit_char_whitelist=" + ALLOWED_CHARS

    def read(self, img: np.ndarray, sparse: bool = False) -> str:
        # psm 6 = bloco de texto (melhor em imagem limpa); psm 11 = texto esparso (tolera fundo)
        return self._tess.image_to_string(img, config=self._config.format(11 if sparse else 6))


class EasyOcrBackend:
    name = "easyocr"
    # Detector próprio, tolera fundo e polaridade: uma passada na foto em cinza costuma bastar
    single_pass = True

    def __init__(self, gpu: bool = False):
        try:
            import easyocr
        except ImportError as e:
            raise OcrUnavailable("EasyOCR não instalado: pip install easyocr") from e
        import warnings
        warnings.filterwarnings("ignore", module="torch")
        print("Carregando EasyOCR (a primeira vez baixa ~100 MB de modelos; depois funciona offline)...")
        self._reader = easyocr.Reader(["en"], gpu=gpu, verbose=False)

    def read(self, img: np.ndarray, sparse: bool = False) -> str:
        return "\n".join(self._reader.readtext(img, detail=0, allowlist=ALLOWED_CHARS, paragraph=False))


def make_backend(name: str = "auto"):
    if name == "auto":
        # EasyOCR lê bem melhor marcação gravada; usa se estiver instalado
        try:
            import easyocr  # noqa: F401
            return EasyOcrBackend()
        except ImportError:
            return TesseractBackend()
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
    # Black-hat realça traços finos ESCUROS (texto escuro em corpo cinza, ex. IRF3205);
    # top-hat realça traços finos CLAROS (texto claro em corpo preto, ex. CIs DIP).
    # Ambos eliminam o fundo desigual: aba metálica brilhante, sombras, textura.
    k = (max(gray.shape) // 34) | 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    out = []
    for name, op in (("texto-escuro", cv2.MORPH_BLACKHAT), ("texto-claro", cv2.MORPH_TOPHAT)):
        hat = cv2.GaussianBlur(cv2.morphologyEx(gray, op, kernel), (5, 5), 0)
        _, binary = cv2.threshold(hat, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        out.append((name, _despeckle(255 - binary)))
    out.append(("contraste", clahe))      # o OCR binariza sozinho
    # O Tesseract lê melhor letras com ~40 px de altura: ajusta a escala pelo tamanho medido.
    heights = [_char_height(b) for _, b in out[:2]]
    found = [h for h in heights if h]
    if found:
        f = min(2.0, max(0.2, TEXT_HEIGHT / max(found)))
        if abs(f - 1) > 0.15:
            interp = cv2.INTER_AREA if f < 1 else cv2.INTER_CUBIC
            out = [(n, cv2.resize(v, None, fx=f, fy=f, interpolation=interp)) for n, v in out]
    return out


def _char_height(binary: np.ndarray) -> float | None:
    """Altura típica das letras (mediana dos componentes com formato de caractere)."""
    ink = 255 - binary
    n, _, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    H = binary.shape[0]
    hs = []
    for i in range(1, n):
        w, h = stats[i, cv2.CC_STAT_WIDTH], stats[i, cv2.CC_STAT_HEIGHT]
        if 0.02 * H <= h <= 0.3 * H and 0.9 <= h / max(w, 1) <= 8:
            hs.append(h)
    if len(hs) < 3:
        return None
    return float(np.median(hs))


FAST_SIZE = 640    # EasyOCR: maior lado da imagem. O detector custa proporcional aos pixels, e
                   # em 640 px a marcação de TO-220/DIP no microscópio ainda é lida inteira.


def fast_passes(img: np.ndarray, rotations=(0, 180, 90, 270)) -> Iterator[tuple[int, str, np.ndarray]]:
    """Passadas do EasyOCR, da mais provável à mais trabalhosa (calculadas sob demanda).

    O EasyOCR já lida com fundo e polaridade sozinho: a foto em cinza costuma bastar.
    Só se ela não der resultado tenta as outras rotações e, por fim, o realce de texto escuro.
    """
    gray = img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    f = FAST_SIZE / max(gray.shape)
    if abs(f - 1) > 0.05:
        gray = cv2.resize(gray, None, fx=f, fy=f,
                          interpolation=cv2.INTER_AREA if f < 1 else cv2.INTER_CUBIC)
    for rot in rotations:
        code = ROTATIONS[rot]
        yield rot, f"cinza@{rot}°", gray if code is None else cv2.rotate(gray, code)
    dark = dict(variants(gray))["texto-escuro"]
    yield 0, "texto-escuro@0°", cv2.resize(dark, (gray.shape[1], gray.shape[0]), interpolation=cv2.INTER_AREA)


# (variante, modo esparso?) na ordem em que são tentadas dentro de cada rotação
PASSES = (("texto-escuro", False), ("texto-claro", False), ("contraste", True), ("texto-escuro", True))


def read_all(img: np.ndarray, backend, rotations=(0, 180, 90, 270)) -> Iterator[tuple[int, str, Callable[[], str]]]:
    """Gera (rotação, nome_da_passada, ler) para cada passada de OCR.

    `ler()` só executa o OCR quando chamada: quem consome decide parar antes de pagar a próxima
    leitura (o OCR é a parte cara; o pré-processamento é barato).
    """
    if getattr(backend, "single_pass", False):
        for rot, name, v in fast_passes(img, rotations):
            yield rot, name, (lambda v=v: backend.read(v))
        return
    base = dict(variants(img))
    for rot in rotations:
        code = ROTATIONS[rot]
        for name, sparse in PASSES:
            v = base[name]
            vr = v if code is None else cv2.rotate(v, code)
            label = f"{name}{'/esparso' if sparse else ''}@{rot}°"
            yield rot, label, (lambda vr=vr, sparse=sparse: backend.read(vr, sparse=sparse))
