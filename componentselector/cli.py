"""Linha de comando do componentselector (fase 1: identificar e inventariar)."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import __version__
from .catalog import Candidate, Catalog, Part, clean, describe_attrs

DEFAULT_DATA = Path.home() / "componentselector_dados"

# ------------------------------------------------------------------ terminal
if os.name == "nt":
    os.system("")  # liga as cores ANSI no console do Windows

_COLOR = sys.stdout.isatty()


def _c(text: str, code: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _COLOR else text


def bold(t): return _c(t, "1")
def green(t): return _c(t, "32")
def yellow(t): return _c(t, "33")
def red(t): return _c(t, "31")
def dim(t): return _c(t, "2")


def ll_badge(value) -> str:
    if value is True:
        return green(bold("★ LOGIC LEVEL"))
    if value == "parcial":
        return yellow("◐ logic level parcial (5 V sim, 3,3 V fraco)")
    if value is False:
        return dim("não é logic level")
    return ""


# Enquanto o terminal espera uma resposta, a janela da câmera precisa continuar recebendo
# eventos; senão o Windows a marca como "Não está respondendo".
_pump = None


def _read_line(prompt: str) -> str:
    if _pump is None:
        return input(prompt)
    import threading
    box: dict = {}

    def worker():
        try:
            box["line"] = input(prompt)
        except BaseException as e:  # EOFError / KeyboardInterrupt
            box["error"] = e

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    while t.is_alive():
        _pump()
        t.join(0.03)
    if "error" in box:
        raise box["error"]
    return box["line"]


def ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        ans = _read_line(f"{prompt}{suffix}: ").strip()
    except EOFError:
        raise KeyboardInterrupt
    return ans or default


def choose(title: str, options: list[str], default: str | None = None, allow_new: bool = False) -> str:
    print(bold(title))
    for i, opt in enumerate(options, 1):
        mark = " ←" if opt == default else ""
        print(f"  {i:2d}. {opt}{dim(mark)}")
    hint = "número" + (" ou texto novo" if allow_new else "")
    while True:
        ans = ask(f"  Escolha ({hint})", str(options.index(default) + 1) if default in options else "")
        if ans.isdigit() and 1 <= int(ans) <= len(options):
            return options[int(ans) - 1]
        if allow_new and ans and not ans.isdigit():
            return ans
        print(red("  opção inválida"))


# ------------------------------------------------------------------ apresentação
def format_part(part: Part) -> str:
    bits = [bold(part.pn), f"{part.category} › {part.subcategory}"]
    if part.package:
        bits.append(dim(part.package))
    extra = describe_attrs(part)
    if extra:
        bits.append(extra)
    badge = ll_badge(part.logic_level)
    if badge:
        bits.append(badge)
    return "  ".join(bits)


def print_candidates(cands: list[Candidate]) -> None:
    if not cands:
        print(yellow("  Nenhum candidato reconhecido."))
        return
    for i, c in enumerate(cands, 1):
        conf = f"{c.score:3.0f}%"
        conf = green(conf) if c.score >= 90 else yellow(conf) if c.score >= 80 else dim(conf)
        origem = dim(" (palpite por prefixo)") if c.source == "regra" else ""
        print(f"  [{i}] {conf}  {format_part(c.part)}{origem}")
        if c.note and c.source == "regra":
            print(f"        {dim(c.note)}")


# ------------------------------------------------------------------ peça manual
def register_part(catalog: Catalog, pn: str, suggestion: Part | None = None) -> Part:
    """Cadastra uma peça desconhecida (vai para o catálogo do usuário)."""
    print(yellow(f"\n'{pn}' não está no catálogo. Vamos cadastrar (fica salvo para as próximas leituras)."))
    cats = list(catalog.categories)
    cat = choose("Categoria:", cats, suggestion.category if suggestion else None, allow_new=True)
    subs = catalog.categories.get(cat, [])
    sub = choose("Subcategoria:", subs, suggestion.subcategory if suggestion else None, allow_new=True) \
        if subs else ask("Subcategoria")
    pkg = ask("Encapsulamento (ex. TO-220, DIP-8; Enter para pular)")
    desc = ask("Descrição curta (Enter para pular)", suggestion.description if suggestion else "")
    attrs: dict = {}
    if "MOSFET" in cat.upper() or "MOSFET" in sub.upper():
        ll = ask("É logic level? (s = sim, n = não, p = parcial, Enter = não sei)").lower()
        attrs["logic_level"] = {"s": True, "n": False, "p": "parcial"}.get(ll[:1]) if ll else None
        if attrs["logic_level"] is None:
            attrs.pop("logic_level")
        if attrs.get("logic_level") is True and "logic level" not in sub.lower():
            print(dim("  dica: use a subcategoria 'MOSFET N/P logic level' para separá-los na caixa"))
    part = Part(pn=pn, category=cat, subcategory=sub, package=pkg, description=desc, attrs=attrs)
    catalog.add_user_part(part)
    return part


def resolve_typed(catalog: Catalog, text: str) -> Part:
    pn = clean(text)
    part = catalog.lookup(pn)
    if part is not None:
        return part
    rule = catalog.apply_rules(pn)
    return register_part(catalog, pn, rule.part if rule else None)


# ------------------------------------------------------------------ comandos
def cmd_cameras(args) -> int:
    from .camera import list_cameras
    cams = list_cameras()
    if not cams:
        print(red("Nenhuma câmera encontrada."))
        return 1
    for i, w, h in cams:
        print(f"  câmera {i}: {w}x{h}")
    print(dim("Use --camera N no comando escanear."))
    return 0


def _setup(args):
    from .db import Database
    from .ocr import OcrUnavailable, make_backend
    data = Path(args.dados)
    catalog = Catalog.load(data)
    try:
        backend = make_backend(args.ocr)
    except OcrUnavailable as e:
        print(red(str(e)))
        sys.exit(2)
    return data, catalog, backend, Database(data / "inventario.db")


def _rotations(args) -> tuple[int, ...]:
    return tuple(int(r) for r in args.rotacoes.split(","))


def cmd_testar_ocr(args) -> int:
    import cv2

    from .identify import identify
    from .ocr import center_crop
    _, catalog, backend, _db = _setup(args)
    for path in args.imagens:
        img = cv2.imread(path)
        if img is None:
            print(red(f"não consegui abrir {path}"))
            continue
        res = identify(center_crop(img, args.recorte), backend, catalog, _rotations(args))
        print(bold(f"\n{path}") + dim(f"  ({res.elapsed:.1f}s)"))
        for name, text in res.texts:
            flat = " | ".join(t for t in text.splitlines() if t.strip())
            print(dim(f"  {name:16s} {flat}"))
        print_candidates(res.candidates)
    return 0


def cmd_escanear(args) -> int:
    global _pump
    import cv2

    from .identify import identify
    from .ocr import center_crop
    data, catalog, backend, db = _setup(args)
    images_dir = data / "imagens"
    images_dir.mkdir(parents=True, exist_ok=True)

    cam = None
    files = list(args.imagens)
    if not files:
        from .camera import Camera
        cam = Camera(args.camera, args.largura, args.altura, args.recorte)
        _pump = cam.pump

    print(bold("componentselector") + f" — dados em {data}")
    print(dim("Coloque o componente sob o microscópio e aperte ESPAÇO na janela da câmera."))
    total = 0
    try:
        while True:
            if cam is not None:
                img = cam.capture()
                if img is None:
                    break
                cam.show_still(img, "lendo...")
            else:
                if not files:
                    break
                path = files.pop(0)
                img = cv2.imread(path)
                if img is None:
                    print(red(f"não consegui abrir {path}"))
                    continue
                img = center_crop(img, args.recorte)
                print(bold(f"\n== {path}"))

            res = identify(img, backend, catalog, _rotations(args))
            if cam is not None:
                cam.show_still(img, "confirme no terminal")
            print(f"\nTexto lido: {res.raw_text() or dim('(nada)')}  {dim(f'{res.elapsed:.1f}s')}")
            print_candidates(res.candidates)
            print(dim("Enter = aceitar [1] | número = escolher | texto = digitar o part number | "
                      "r = refazer | p = pular | d = desfazer último | s = sair"))

            ans = ask(">")
            low = ans.lower()
            if low == "s":
                break
            if low == "p":
                continue
            if low == "r":
                if cam is None:
                    files.insert(0, path)
                continue
            if low == "d":
                last = db.last_item()
                if last and ask(f"Apagar #{last.id} {last.part_number} x{last.quantity}? (s/n)", "n") == "s":
                    db.delete_item(last.id)
                    print(yellow(f"  #{last.id} apagado."))
                continue

            if ans == "" and res.candidates:
                chosen = res.candidates[0]
            elif ans.isdigit() and 1 <= int(ans) <= len(res.candidates):
                chosen = res.candidates[int(ans) - 1]
            elif ans == "":
                ans = ask("Digite o part number (ou Enter para pular)")
                if not ans:
                    continue
                chosen = None
            else:
                chosen = None

            if chosen is None:
                part, source = resolve_typed(catalog, ans), "manual"
            elif chosen.source == "regra":
                part, source = register_part(catalog, chosen.pn, chosen.part), "regra"
            else:
                part, source = chosen.part, "catalogo"

            qty_txt = ask("Quantidade", "1")
            qty = int(qty_txt) if qty_txt.isdigit() and int(qty_txt) > 0 else 1
            item_id = db.add_item(part, qty, source, res.raw_text())
            img_path = images_dir / f"{item_id:05d}_{part.pn}.jpg"
            cv2.imwrite(str(img_path), img)
            db.set_image(item_id, str(img_path))
            total += qty
            print(green(f"✔ #{item_id} salvo: ") + format_part(part) + f"  x{qty}")
    except KeyboardInterrupt:
        print()
    finally:
        _pump = None
        if cam is not None:
            cam.close()
        db.close()
    print(bold(f"\n{total} peça(s) registradas nesta sessão."))
    return 0


def cmd_buscar(args) -> int:
    from .db import Database
    db = Database(Path(args.dados) / "inventario.db")
    items = db.search(" ".join(args.texto), logic_level=args.logic_level)
    if not items:
        print(yellow("Nada encontrado."))
        return 1
    for it in items:
        slot = f"espaço {it.slot}" if it.slot else dim("sem espaço")
        badge = ll_badge(it.logic_level)
        print(f"  #{it.id:<5d} {bold(it.part_number):20s} x{it.quantity:<3d} {it.category} › "
              f"{it.subcategory}  {dim(it.package)}  {slot}  {badge}")
    print(dim(f"{sum(i.quantity for i in items)} peça(s) em {len(items)} registro(s)"))
    return 0


def cmd_resumo(args) -> int:
    from .db import Database
    db = Database(Path(args.dados) / "inventario.db")
    rows = db.summary()
    if not rows:
        print(yellow("Inventário vazio."))
        return 0
    last = (None, None)
    for r in rows:
        if r["category"] != last[0]:
            print(bold(f"\n{r['category']}"))
        if (r["category"], r["subcategory"]) != last:
            print(f"  {r['subcategory']}")
        last = (r["category"], r["subcategory"])
        print(f"      {r['qty']:4d}  {r['part_number']}")
    pieces, distinct = db.totals()
    print(bold(f"\nTotal: {pieces} peças, {distinct} part numbers diferentes"))
    return 0


def cmd_apagar(args) -> int:
    from .db import Database
    db = Database(Path(args.dados) / "inventario.db")
    ok = db.delete_item(args.id)
    print(green("apagado") if ok else red("registro não encontrado"))
    return 0 if ok else 1


# ------------------------------------------------------------------ argparse
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="componentselector",
                                description="Identifica componentes pelo microscópio USB e monta o inventário.")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--dados", default=os.environ.get("COMPONENTSELECTOR_DADOS", str(DEFAULT_DATA)),
                   help=f"pasta do inventário, fotos e catálogo do usuário (padrão: {DEFAULT_DATA})")
    sub = p.add_subparsers(dest="cmd", required=True)

    def ocr_opts(sp):
        sp.add_argument("--ocr", choices=["auto", "tesseract", "easyocr"], default="auto",
                        help="auto = EasyOCR se instalado, senão Tesseract")
        sp.add_argument("--recorte", type=float, default=1.0,
                        help="usa só o centro da imagem (ex. 0.6 = 60%%); ignora o fundo")
        sp.add_argument("--rotacoes", default="0,180,90,270",
                        help="rotações testadas, em ordem (padrão: 0,180,90,270)")

    sp = sub.add_parser("cameras", help="lista as câmeras disponíveis")
    sp.set_defaults(func=cmd_cameras)

    sp = sub.add_parser("escanear", help="identifica componentes e grava no inventário")
    sp.add_argument("imagens", nargs="*", help="arquivos de imagem (sem isso, usa a câmera)")
    sp.add_argument("--camera", type=int, default=0)
    sp.add_argument("--largura", type=int)
    sp.add_argument("--altura", type=int)
    ocr_opts(sp)
    sp.set_defaults(func=cmd_escanear)

    sp = sub.add_parser("testar-ocr", help="mostra o que o OCR lê em imagens (sem gravar)")
    sp.add_argument("imagens", nargs="+")
    ocr_opts(sp)
    sp.set_defaults(func=cmd_testar_ocr)

    sp = sub.add_parser("buscar", help="procura no inventário")
    sp.add_argument("texto", nargs="*", help="part number, categoria ou descrição")
    sp.add_argument("--logic-level", action="store_true", help="só MOSFETs logic level")
    sp.set_defaults(func=cmd_buscar)

    sp = sub.add_parser("resumo", help="totais por categoria")
    sp.set_defaults(func=cmd_resumo)

    sp = sub.add_parser("apagar", help="apaga um registro pelo número (#id)")
    sp.add_argument("id", type=int)
    sp.set_defaults(func=cmd_apagar)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
