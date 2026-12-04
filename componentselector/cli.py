"""Linha de comando do componentselector: identificar, inventariar e organizar a caixa."""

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


# ------------------------------------------------------------------ caixa (fase 3)
def _item_vol(it) -> float:
    from .organize import package_volume
    return package_volume(it.package) * it.quantity


def _slot_fill(db, slot: int) -> float:
    return sum(_item_vol(it) for it in db.items_in(slot))


def _bar(frac: float, width: int = 12) -> str:
    n = max(0, min(width, round(frac * width)))
    bar = "█" * n + "░" * (width - n)
    return red(bar) if frac > 1 else yellow(bar) if frac > 0.85 else green(bar)


def _slot_line(box, db, n: int) -> str:
    from .organize import BIG_SLOTS, capacity
    fill = _slot_fill(db, n)
    cap = capacity(n)
    size = "G" if n in BIG_SLOTS else "p"
    label = box[n].label or dim("(livre)")
    return f"  {n:2d} {dim(size)}  {_bar(fill / cap)} {fill / cap:4.0%}  {label}"


def _announce(box, db, dest: int, verb: str = "→") -> str:
    from .organize import capacity
    fill = _slot_fill(db, dest)
    msg = bold(f"   {verb} ESPAÇO {dest}") + f"   {box[dest].label}   {_bar(fill / capacity(dest))} {fill / capacity(dest):.0%}"
    if fill > capacity(dest):
        msg += "\n" + red(f"   ⚠ espaço {dest} passou da capacidade: no fim da sessão aceite a reorganização")
    return msg


def _destination(db, box, part) -> int:
    """Espaço de destino; abre um espaço novo para uma categoria que ainda não tem lugar."""
    from .organize import open_slot_for, route
    dest = route(box, part.category, part.subcategory, part.pn)
    if dest is None:
        dest = open_slot_for(box, part.category)
        db.save_box(box)
        if box[dest].label == part.category:
            print(yellow(f"   novo espaço {dest} aberto para: {part.category}"))
    return dest


def _ensure_box(db) -> dict:
    """Carrega a caixa; na primeira vez, planeja a partir do que já foi lido (se houver)."""
    from .organize import Placed, empty_box, package_volume, plan_box
    if db.has_box():
        return db.load_box()
    items = db.all_items()
    if not items:
        box = empty_box()
    else:
        box = plan_box([Placed(it.slot, it.category, it.subcategory, it.part_number,
                               package_volume(it.package) * it.quantity) for it in items])
        print(bold(f"\nPlano inicial da caixa, feito a partir das {sum(i.quantity for i in items)} "
                   f"peça(s) já lidas:"))
    db.save_box(box)
    if items:
        for n in sorted(box):
            if box[n].rules:
                print(_slot_line(box, db, n))
        pile = db.items_in(None)
        if pile:
            print(yellow(f"\nHá {sum(i.quantity for i in pile)} peça(s) lidas ainda sem espaço (a pilha). "
                         "Para guardá-las: componentselector reler pilha"))
    return box


class _ScanHandler:
    """escanear: cada peça nova entra no inventário já com o espaço de destino."""
    title = "escanear"
    allow_undo = True

    def __init__(self, db, images_dir):
        self.db, self.images_dir = db, images_dir
        self.box = _ensure_box(db)
        self.total = 0

    def default_qty(self, part) -> int:
        return 1

    def confirm(self, part, qty, source, res, img) -> int:
        import cv2
        dest = _destination(self.db, self.box, part)
        item_id = self.db.add_item(part, qty, source, res.raw_text())
        self.db.set_slot(item_id, dest)
        img_path = self.images_dir / f"{item_id:05d}_{part.pn}.jpg"
        cv2.imwrite(str(img_path), img)
        self.db.set_image(item_id, str(img_path))
        self.total += qty
        print(green(f"✔ #{item_id} salvo: ") + format_part(part) + f"  x{qty}")
        print(_announce(self.box, self.db, dest))
        return dest

    def finish(self) -> None:
        print(bold(f"\n{self.total} peça(s) registradas nesta sessão."))
        if self.total:
            reorganize(self.db, interactive=True)


class _RereadHandler:
    """reler: as peças de um espaço (ou da pilha) passam de novo e vão para o destino atual."""
    title = "reler"
    allow_undo = False

    def __init__(self, db, source):
        self.db, self.source = db, source
        self.box = _ensure_box(db)
        self.name = "a pilha de lidos" if source is None else f"o espaço {source}"
        items = db.items_in(source)
        print(bold(f"\nRelendo {self.name}: {sum(i.quantity for i in items)} peça(s) registradas lá."))
        print(dim("Dica: para um lote de peças iguais, leia uma e confirme a quantidade total."))

    def default_qty(self, part) -> int:
        return max(1, sum(i.quantity for i in self.db.items_in(self.source) if i.part_number == part.pn))

    def confirm(self, part, qty, source, res, img) -> int:
        dest = _destination(self.db, self.box, part)
        if dest == self.source:
            print(green(f"✔ {part.pn} x{qty}: ") + bold(f"fica no espaço {dest}") + f"   {self.box[dest].label}")
            return dest
        moved = self.db.move(part.pn, self.source, dest, qty)
        if moved < qty:   # peça que não estava registrada neste espaço: entra no inventário
            item_id = self.db.add_item(part, qty - moved, source, res.raw_text())
            self.db.set_slot(item_id, dest)
            print(yellow(f"   ({qty - moved} peça(s) de {part.pn} não constavam em {self.name}; registradas agora)"))
        print(green(f"✔ {part.pn} x{qty}"))
        print(_announce(self.box, self.db, dest))
        return dest

    def finish(self) -> None:
        from .organize import route
        left = [i for i in self.db.items_in(self.source)
                if route(self.box, i.category, i.subcategory, i.part_number) != self.source]
        if left:
            print(yellow(f"\nAinda constam em {self.name} {sum(i.quantity for i in left)} peça(s) que "
                         "deveriam sair:"))
            for i in left:
                print(f"   {i.part_number} x{i.quantity}")
            print(dim("Se elas não estão mais lá, apague com 'componentselector apagar <#>' "
                      "(veja os números com 'componentselector buscar')."))
        else:
            print(green(f"\n{self.name.capitalize()} está em ordem."))


def _scan_session(args, make_handler) -> int:
    """Laço comum de escanear/reler: captura, identifica, confirma, delega ao handler."""
    global _pump
    import cv2

    from .identify import identify
    from .ocr import center_crop
    data, catalog, backend, db = _setup(args)
    images_dir = data / "imagens"
    images_dir.mkdir(parents=True, exist_ok=True)
    handler = make_handler(db, images_dir)

    cam = None
    files = list(getattr(args, "imagens", []) or [])
    if not files:
        from .camera import Camera
        cam = Camera(args.camera, args.largura, args.altura, args.recorte)
        _pump = cam.pump

    print(bold("componentselector") + f" — dados em {data}")
    print(dim("Coloque o componente sob o microscópio e aperte ESPAÇO na janela da câmera."))
    keys = "Enter = aceitar [1] | número = escolher | texto = digitar o part number | r = refazer | p = pular"
    keys += " | d = desfazer último" if handler.allow_undo else ""
    keys += " | s = sair"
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
            print(dim(keys))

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
            if low == "d" and handler.allow_undo:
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

            default = handler.default_qty(part)
            qty_txt = ask("Quantidade", str(default))
            qty = int(qty_txt) if qty_txt.isdigit() and int(qty_txt) > 0 else default
            dest = handler.confirm(part, qty, source, res, img)
            if cam is not None:
                cam.set_status(f"{part.pn} x{qty}", dest)
    except KeyboardInterrupt:
        print()
    finally:
        _pump = None
        if cam is not None:
            cam.close()
    try:
        handler.finish()
    except KeyboardInterrupt:
        print()
    finally:
        db.close()
    return 0


def cmd_escanear(args) -> int:
    return _scan_session(args, lambda db, images_dir: _ScanHandler(db, images_dir))


def cmd_reler(args) -> int:
    alvo = args.espaco.lower()
    if alvo == "pilha":
        source = None
    elif alvo.isdigit() and 1 <= int(alvo) <= 17:
        source = int(alvo)
    else:
        print(red("Use um número de espaço (1 a 17) ou 'pilha'."))
        return 1
    return _scan_session(args, lambda db, images_dir: _RereadHandler(db, source))


def reorganize(db, interactive: bool = True, force: bool = False) -> None:
    """Compara a caixa atual com o melhor plano; se mudar algo, mostra e (se aceito) aplica."""
    from .organize import Placed, package_volume, pending_moves, plan_box
    items = db.all_items()
    if not items:
        print(yellow("Inventário vazio."))
        return
    old = _ensure_box(db) if not db.has_box() else db.load_box()
    new = plan_box([Placed(it.slot, it.category, it.subcategory, it.part_number,
                           package_volume(it.package) * it.quantity) for it in items], current=old)
    rows = [(it.slot, it.category, it.subcategory, it.part_number, _item_vol(it), it.quantity)
            for it in items]

    def rules_of(box):
        return {n: sorted((r.kind, r.cat, r.sub, r.pn) for r in s.rules) for n, s in box.items()}

    if rules_of(old) == rules_of(new):
        if any(old[n].label != new[n].label for n in new):
            db.save_box(new)
        if not force:
            return
        print(green("\nA organização atual já é a melhor para o inventário."))
        box = old
    else:
        moves = pending_moves(new, rows)
        n_pieces = sum(m.pieces for src, ms in moves.items() if src is not None for m in ms)
        print(bold("\nProposta de reorganização da caixa:"))
        for n in sorted(new):
            if (old[n].label or "") != (new[n].label or ""):
                print(f"  {n:2d}: {old[n].label or dim('(livre)')}  →  {bold(new[n].label or '(livre)')}")
        print(f"  Peças já guardadas que precisariam mudar de lugar: {n_pieces}")
        if interactive and ask("Aplicar a reorganização? (s/n)", "s").lower() != "s":
            print(dim("Mantida a organização atual."))
            return
        if not interactive:
            print(dim("Para aplicar: componentselector reorganizar"))
            return
        db.save_box(new)
        box = new
    _print_pending(db, box, rows, interactive)


def _print_pending(db, box, rows, interactive: bool) -> None:
    from .organize import pending_moves
    moves = pending_moves(box, rows)
    if not moves:
        print(green("Nada a mover: tudo está no lugar."))
        return
    print(bold("\nO que fazer agora:"))
    pile = moves.pop(None, None)
    for src in sorted(moves):
        ms = moves[src]
        total_here = sum(it.quantity for it in db.items_in(src))
        leaving = sum(m.pieces for m in ms)
        if len(ms) == 1 and leaving == total_here:
            m = ms[0]
            print(f"  • Mova {bold('TUDO')} do espaço {src} para o espaço {bold(str(m.dest))} "
                  f"({m.pieces} peça(s); não precisa reler)")
            if interactive and ask("    Já moveu? (s/n)", "n").lower() == "s":
                db.move_all(src, m.dest)
        else:
            dests = ", ".join(str(m.dest) for m in ms)
            print(f"  • {bold(f'Releia o espaço {src}')}: {leaving} peça(s) vão para {dests}  →  "
                  f"componentselector reler {src}")
    if pile:
        print(f"  • Guarde a pilha de lidos ({sum(m.pieces for m in pile)} peça(s))  →  "
              "componentselector reler pilha")
    print(dim("  Se um espaço de destino ainda tem peças que vão sair, esvazie-o antes numa bandeja."))


def cmd_caixa(args) -> int:
    from .db import Database
    from .organize import pending_moves
    db = Database(Path(args.dados) / "inventario.db")
    box = _ensure_box(db)
    print(bold("\nCaixa organizadora (G = grande, p = pequeno; ocupação em TO-220 equivalentes)"))
    for n in sorted(box):
        print(_slot_line(box, db, n))
    rows = [(it.slot, it.category, it.subcategory, it.part_number, _item_vol(it), it.quantity)
            for it in db.all_items()]
    if pending_moves(box, rows):
        _print_pending(db, box, rows, interactive=False)
    db.close()
    return 0


def cmd_reorganizar(args) -> int:
    from .db import Database
    db = Database(Path(args.dados) / "inventario.db")
    reorganize(db, interactive=True, force=True)
    db.close()
    return 0


def cmd_mover(args) -> int:
    from .db import Database
    db = Database(Path(args.dados) / "inventario.db")
    n = db.move_all(args.origem, args.destino)
    print(green(f"{n} peça(s) registradas como movidas do espaço {args.origem} para o {args.destino}."))
    db.close()
    return 0


def cmd_etiquetas(args) -> int:
    import html
    import webbrowser

    from .db import Database
    from .organize import BIG_SLOTS
    data = Path(args.dados)
    db = Database(data / "inventario.db")
    box = _ensure_box(db)
    cards = []
    for n in sorted(box):
        s = box[n]
        counts: dict[str, int] = {}
        for it in db.items_in(n):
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
    out = data / "etiquetas.html"
    out.write_text(doc, encoding="utf-8")
    db.close()
    print(green(f"Etiquetas salvas em {out}"))
    try:
        webbrowser.open(out.as_uri())
    except Exception:
        pass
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

    def cam_opts(sp):
        sp.add_argument("--camera", type=int, default=0)
        sp.add_argument("--largura", type=int)
        sp.add_argument("--altura", type=int)

    sp = sub.add_parser("reler", help="relê as peças de um espaço (ou da pilha) e diz para onde vão")
    sp.add_argument("espaco", help="número do espaço (1 a 17) ou 'pilha'")
    sp.add_argument("imagens", nargs="*", help="arquivos de imagem (sem isso, usa a câmera)")
    cam_opts(sp)
    ocr_opts(sp)
    sp.set_defaults(func=cmd_reler)

    sp = sub.add_parser("caixa", help="mostra os 17 espaços, ocupação e pendências")
    sp.set_defaults(func=cmd_caixa)

    sp = sub.add_parser("reorganizar", help="recalcula a melhor divisão da caixa")
    sp.set_defaults(func=cmd_reorganizar)

    sp = sub.add_parser("mover", help="registra que tudo de um espaço foi movido para outro")
    sp.add_argument("origem", type=int)
    sp.add_argument("destino", type=int)
    sp.set_defaults(func=cmd_mover)

    sp = sub.add_parser("etiquetas", help="gera as etiquetas dos espaços para imprimir")
    sp.set_defaults(func=cmd_etiquetas)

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
