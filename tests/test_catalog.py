import pytest

from componentselector.catalog import Catalog, Part, canonical, tokens_from_text


@pytest.fixture(scope="module")
def cat():
    return Catalog.load()


def best(cat, text):
    cands = cat.match_text(text)
    return cands[0] if cands else None


def test_exact_match(cat):
    c = best(cat, "IRLZ44N")
    assert c.pn == "IRLZ44N" and c.score == 100
    assert c.part.logic_level is True


def test_ocr_confusions(cat):
    # I->1, O->0, Z->2 são erros típicos do OCR
    assert best(cat, "1RLZ44N").pn == "IRLZ44N"
    assert best(cat, "IRL244N").pn == "IRLZ44N"


def test_suffix_and_noise(cat):
    c = best(cat, "IR\nIRLZ44NPBF\nP432A")
    assert c.pn == "IRLZ44N"


def test_split_line(cat):
    assert best(cat, "IRLZ 44N").pn == "IRLZ44N"


def test_brand_prefix_regulator(cat):
    assert best(cat, "L7805CV").pn == "7805"
    assert best(cat, "LM7805CT").pn == "7805"


def test_irf_vs_irl_both_shown(cat):
    pns = [c.pn for c in cat.match_text("IRFZ44N")]
    assert pns[0] == "IRFZ44N"
    assert "IRLZ44N" in pns            # o usuário vê a alternativa parecida
    assert cat.parts["IRFZ44N"].logic_level is False


def test_rule_fallback(cat):
    c = best(cat, "IRLB4030")
    assert c.source == "regra"
    assert c.part.subcategory == "MOSFET N logic level"
    c = best(cat, "SN74HC4040N")
    assert c.part.category == "CIs lógicos"


def test_garbage_gives_nothing(cat):
    assert cat.match_text("XQ\n--\nE3") == []


def test_lookup(cat):
    assert cat.lookup("ne555p").pn == "NE555"
    assert cat.lookup("2N7OOO").pn == "2N7000"   # O no lugar de 0
    assert cat.lookup("NAOEXISTE123") is None


def test_user_catalog_roundtrip(tmp_path):
    cat = Catalog.load(tmp_path)
    cat.add_user_part(Part(pn="XYZ123", category="Outros", subcategory="Outros",
                           attrs={"logic_level": True}))
    again = Catalog.load(tmp_path)
    assert again.lookup("XYZ123").attrs["logic_level"] is True
    assert best(again, "XYZ123").pn == "XYZ123"


def test_helpers():
    assert canonical("IOSBZG") == "105826"
    toks = tokens_from_text("AB CD\nEFG")
    assert "ABCD" in toks and "EFG" in toks
