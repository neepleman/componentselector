"""Teste de ponta a ponta com imagens sintéticas (texto claro sobre corpo escuro)."""

import cv2
import numpy as np
import pytest

from componentselector.catalog import Catalog
from componentselector.db import Database
from componentselector.identify import identify
from componentselector.ocr import OcrUnavailable, TesseractBackend


@pytest.fixture(scope="module")
def backend():
    try:
        return TesseractBackend()
    except OcrUnavailable:
        pytest.skip("tesseract não instalado")


def fake_component(lines, rotate=None, noise=8, seed=0):
    rng = np.random.default_rng(seed)
    img = np.full((480, 640, 3), 35, np.uint8)                   # corpo preto do CI
    img = cv2.add(img, rng.integers(0, noise, img.shape, dtype=np.uint8))
    for i, text in enumerate(lines):
        cv2.putText(img, text, (90, 200 + 70 * i), cv2.FONT_HERSHEY_SIMPLEX, 1.6,
                    (185, 185, 185), 3, cv2.LINE_AA)
    img = cv2.GaussianBlur(img, (3, 3), 0)
    if rotate is not None:
        img = cv2.rotate(img, rotate)
    return img


@pytest.mark.parametrize("lines,expected", [
    (["IRLZ44N", "PBF"], "IRLZ44N"),
    (["L7805CV", "GK123"], "7805"),
    (["NE555P"], "NE555"),
])
def test_identify_synthetic(backend, lines, expected):
    res = identify(fake_component(lines), backend, Catalog.load())
    assert res.best is not None, res.texts
    assert res.best.pn == expected, (res.texts, [c.pn for c in res.candidates])


def test_identify_low_contrast_noisy(backend):
    """Textura do corpo do componente não pode virar texto."""
    rng = np.random.default_rng(1)
    img = cv2.add(np.full((480, 640, 3), 50, np.uint8), rng.integers(0, 20, (480, 640, 3), dtype=np.uint8))
    cv2.putText(img, "IRLB8721", (220, 230), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (110, 110, 110), 2, cv2.LINE_AA)
    res = identify(img, backend, Catalog.load())
    assert res.best.pn == "IRLB8721"
    assert res.elapsed < 20


def test_identify_upside_down(backend):
    img = fake_component(["IRLZ44N"], rotate=cv2.ROTATE_180)
    res = identify(img, backend, Catalog.load())
    assert res.best.pn == "IRLZ44N"


def test_db_roundtrip(tmp_path):
    cat = Catalog.load()
    db = Database(tmp_path / "inv.db")
    db.add_item(cat.parts["IRLZ44N"], 3, "catalogo", "IRLZ44N")
    db.add_item(cat.parts["2N7000"], 2, "catalogo")
    db.add_item(cat.parts["IRFZ44N"], 5, "catalogo")
    ll = {i.part_number for i in db.search(logic_level=True)}
    assert ll == {"IRLZ44N", "2N7000"}
    assert [i.part_number for i in db.search("7805")] == []
    assert db.totals() == (10, 3)
    last = db.last_item()
    assert db.delete_item(last.id) and db.totals() == (5, 2)


def test_real_photo_dark_text_on_gray(backend):
    """Foto real do microscópio: IRF3205 com texto escuro em corpo cinza e aba metálica clara."""
    from pathlib import Path
    img = cv2.imread(str(Path(__file__).parent / "fixtures" / "irf3205_real.jpg"))
    res = identify(img, backend, Catalog.load())
    assert res.best.pn == "IRF3205", (res.texts, [c.pn for c in res.candidates])


def test_rule_guess_hidden_when_catalog_matches(backend):
    rng = np.random.default_rng(1)
    img = cv2.add(np.full((480, 640, 3), 50, np.uint8), rng.integers(0, 20, (480, 640, 3), dtype=np.uint8))
    cv2.putText(img, "IRLB8721", (220, 230), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (110, 110, 110), 2, cv2.LINE_AA)
    res = identify(img, backend, Catalog.load())
    assert all(c.source == "catalogo" for c in res.candidates if c.pn.startswith("IRLB"))


def test_easyocr_real_photos():
    """Com EasyOCR: LM317 pirata sem o prefixo 'LM' bem marcado e o IRF3205."""
    pytest.importorskip("easyocr")
    from pathlib import Path
    from componentselector.ocr import EasyOcrBackend
    be = EasyOcrBackend()
    fx = Path(__file__).parent / "fixtures"
    for name, pn in (("lm317_sem_prefixo_real.jpg", "LM317"), ("irf3205_real.jpg", "IRF3205")):
        res = identify(cv2.imread(str(fx / name)), be, Catalog.load())
        assert res.best.pn == pn, (name, res.texts)


def test_easyocr_fast_paths():
    """EasyOCR: uma passada para peça na posição normal; rotações só quando preciso;
    peça fora do catálogo vira palpite por prefixo sem varrer todas as rotações."""
    pytest.importorskip("easyocr")
    from pathlib import Path
    from componentselector.ocr import EasyOcrBackend
    be = EasyOcrBackend()
    img = cv2.imread(str(Path(__file__).parent / "fixtures" / "irf3205_real.jpg"))
    cat = Catalog.load()

    res = identify(img, be, cat)
    assert res.best.pn == "IRF3205" and len(res.texts) == 1

    res = identify(cv2.rotate(img, cv2.ROTATE_180), be, cat)
    assert res.best.pn == "IRF3205" and len(res.texts) == 2

    unknown = Catalog.load()
    unknown._keys = [k for k in unknown._keys if not k[0].startswith(("IRF3", "IRF5"))]
    res = identify(img, be, unknown)
    assert res.best.source == "regra" and res.best.pn == "IRF3205" and len(res.texts) == 1
