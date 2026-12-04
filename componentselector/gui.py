"""Interface gráfica (Tkinter): câmera ao vivo, candidatos, destino na caixa e mapa dos 17 espaços.

Não usa as janelas do OpenCV (só a captura), então funciona também com o opencv-python-headless
que o EasyOCR instala.
"""

from __future__ import annotations

import json
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

import cv2
import numpy as np
from PIL import Image, ImageTk

from .catalog import Candidate, Part, clean, describe_attrs
from .organize import ALL_SLOTS, BIG_SLOTS, DIVERSOS
from .service import Inventory

PREVIEW_W, PREVIEW_H = 560, 420
PACKAGES = ["TO-220", "TO-92", "TO-126", "TO-247", "TO-3", "TO-263", "TO-252", "SOT-23", "SOT-223",
            "SOP-8", "DIP-8", "DIP-14", "DIP-16", "DIP-18", "DIP-28", "DIP-40", "DO-41", "DO-35", "DO-201"]
HIGHLIGHT = "#1565c0"
SOURCE_COLOR = "#ef6c00"


def ll_text(value) -> str:
    return {True: "★ LOGIC LEVEL", "parcial": "◐ parcial (5 V)", False: "não LL"}.get(value, "")


def fill_color(frac: float) -> str:
    if frac <= 0:
        return "#f5f5f5"
    if frac <= 0.85:
        return "#c8e6c9"
    if frac <= 1.0:
        return "#fff59d"
    return "#ef9a9a"


# ---------------------------------------------------------------------- OCR em segundo plano
class OcrWorker(threading.Thread):
    """Carrega o OCR (EasyOCR demora) e identifica fotos sem travar a janela."""

    def __init__(self, engine: str, catalog, rotations, out: queue.Queue):
        super().__init__(daemon=True)
        self.engine, self.catalog, self.rotations, self.out = engine, catalog, rotations, out
        self.inbox: queue.Queue = queue.Queue()

    def run(self):
        from .identify import identify
        from .ocr import make_backend
        try:
            backend = make_backend(self.engine)
        except Exception as e:   # noqa: BLE001 - mostrado ao usuário
            self.out.put(("error", str(e)))
            return
        self.out.put(("ready", getattr(backend, "name", self.engine)))
        while True:
            img = self.inbox.get()
            if img is None:
                return
            try:
                self.out.put(("result", identify(img, backend, self.catalog, self.rotations), img))
            except Exception as e:  # noqa: BLE001
                self.out.put(("error", f"Erro no OCR: {e}"))


def open_camera(index: int):
    api = cv2.CAP_DSHOW if sys.platform.startswith("win") else cv2.CAP_ANY
    cap = cv2.VideoCapture(index, api)
    if not cap.isOpened():
        cap.release()
        return None
    return cap


# ---------------------------------------------------------------------- janela principal
class App(tk.Tk):
    def __init__(self, data_dir: Path, camera: int | None, engine: str, rotations, crop: float):
        super().__init__()
        self.title("componentselector")
        self.inv = Inventory(data_dir)
        self.config_path = Path(data_dir) / "config.json"
        self.settings = self._load_settings()
        self.crop = crop
        self.cap = None
        self.frame = None            # último quadro ao vivo
        self.frozen = None           # foto capturada em análise/confirmação
        self.result = None
        self.state = "loading"       # loading | live | reading | confirm
        self.last_dest: int | None = None
        self.added = 0
        self.tiles: dict[int, tuple] = {}
        self._photo = None

        self._build_ui()
        self._bind_keys()

        cam = camera if camera is not None else self.settings.get("camera", 0)
        self.camera_var.set(str(cam))
        self._open_camera(cam)

        self.ocr_out: queue.Queue = queue.Queue()
        self.worker = OcrWorker(engine, self.inv.catalog, rotations, self.ocr_out)
        self.worker.start()
        self.status("Carregando o OCR... (na primeira vez o EasyOCR baixa ~100 MB de modelos)")

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(30, self._tick)
        self.after(100, self._poll_ocr)
        self.refresh_box()
        if self.inv.pile_count():
            self.status(f"Há {self.inv.pile_count()} peça(s) lidas sem espaço (a pilha): "
                        "use o modo Reler → pilha para guardá-las.")

    # ------------------------------------------------------------ montagem
    def _build_ui(self):
        self.minsize(1100, 720)
        style = ttk.Style(self)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        style.configure("Big.TButton", font=("Segoe UI", 11, "bold"), padding=6)

        top = ttk.Frame(self, padding=(8, 6))
        top.pack(fill="x")
        self.mode_var = tk.StringVar(value="scan")
        ttk.Radiobutton(top, text="Escanear peças novas", value="scan", variable=self.mode_var,
                        command=self.on_mode).pack(side="left")
        ttk.Radiobutton(top, text="Reler:", value="reler", variable=self.mode_var,
                        command=self.on_mode).pack(side="left", padx=(12, 2))
        self.source_var = tk.StringVar(value="pilha")
        self.source_cb = ttk.Combobox(top, textvariable=self.source_var, width=10, state="readonly",
                                      values=["pilha"] + [f"espaço {n}" for n in ALL_SLOTS])
        self.source_cb.pack(side="left")
        self.source_cb.bind("<<ComboboxSelected>>", lambda e: self.on_mode())
        self.finish_btn = ttk.Button(top, text="Terminar releitura", command=self.finish_reread)
        self.finish_btn.pack(side="left", padx=6)

        ttk.Button(top, text="Etiquetas", command=self.labels).pack(side="right")
        ttk.Button(top, text="Reorganizar caixa", command=self.reorganize).pack(side="right", padx=4)
        ttk.Button(top, text="Buscar", command=self.search).pack(side="right")
        self.camera_var = tk.StringVar()
        cb = ttk.Combobox(top, textvariable=self.camera_var, width=3, state="readonly",
                          values=[str(i) for i in range(6)])
        cb.pack(side="right", padx=(2, 16))
        cb.bind("<<ComboboxSelected>>", lambda e: self._open_camera(int(self.camera_var.get())))
        ttk.Label(top, text="Câmera:").pack(side="right")

        mid = ttk.Frame(self, padding=(8, 0))
        mid.pack(fill="both", expand=True)

        # esquerda: câmera
        left = ttk.Frame(mid)
        left.pack(side="left", fill="y")
        self.preview = tk.Label(left, bg="black", width=PREVIEW_W, height=PREVIEW_H)
        self.preview.pack()
        row = ttk.Frame(left)
        row.pack(fill="x", pady=4)
        self.capture_btn = ttk.Button(row, text="Capturar  [Espaço]", style="Big.TButton",
                                      command=self.capture)
        self.capture_btn.pack(side="left")
        self.sharp_var = tk.StringVar()
        ttk.Label(row, textvariable=self.sharp_var, foreground="#555").pack(side="left", padx=10)

        # direita: leitura e confirmação
        right = ttk.Frame(mid, padding=(12, 0, 0, 0))
        right.pack(side="left", fill="both", expand=True)
        self.read_var = tk.StringVar(value="Coloque o componente sob o microscópio e aperte Espaço.")
        ttk.Label(right, textvariable=self.read_var, wraplength=520, foreground="#333").pack(anchor="w")

        cols = ("conf", "pn", "grupo", "info")
        self.tree = ttk.Treeview(right, columns=cols, show="headings", height=6, selectmode="browse")
        for c, w, t in (("conf", 50, "%"), ("pn", 110, "Part number"), ("grupo", 230, "Grupo"),
                        ("info", 170, "Detalhes")):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w")
        self.tree.tag_configure("ll", foreground="#1b5e20")
        self.tree.tag_configure("rule", foreground="#8d6e63")
        self.tree.pack(fill="x", pady=(4, 6))
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        self.tree.bind("<Double-1>", lambda e: self.confirm())

        form = ttk.Frame(right)
        form.pack(fill="x")
        ttk.Label(form, text="Part number:").grid(row=0, column=0, sticky="w")
        self.pn_var = tk.StringVar()
        self.pn_entry = ttk.Entry(form, textvariable=self.pn_var, width=20, font=("Segoe UI", 12))
        self.pn_entry.grid(row=0, column=1, sticky="w", padx=4)
        ttk.Label(form, text="Quantidade:").grid(row=0, column=2, sticky="w", padx=(12, 0))
        self.qty_var = tk.StringVar(value="1")
        ttk.Spinbox(form, from_=1, to=9999, textvariable=self.qty_var, width=6,
                    font=("Segoe UI", 12)).grid(row=0, column=3, sticky="w", padx=4)

        btns = ttk.Frame(right)
        btns.pack(fill="x", pady=6)
        self.confirm_btn = ttk.Button(btns, text="Confirmar  [Enter]", style="Big.TButton",
                                      command=self.confirm)
        self.confirm_btn.pack(side="left")
        ttk.Button(btns, text="Pular  [Esc]", command=self.skip).pack(side="left", padx=6)
        self.undo_btn = ttk.Button(btns, text="Desfazer último", command=self.undo)
        self.undo_btn.pack(side="left")

        dest = tk.Frame(right, bd=1, relief="solid", bg="white")
        dest.pack(fill="x", pady=(6, 0))
        self.dest_num = tk.Label(dest, text="", font=("Segoe UI", 44, "bold"), fg=HIGHLIGHT, bg="white",
                                 width=4)
        self.dest_num.pack(side="left", padx=8)
        info = tk.Frame(dest, bg="white")
        info.pack(side="left", fill="both", expand=True, pady=6)
        self.dest_label = tk.Label(info, text="", font=("Segoe UI", 13, "bold"), bg="white",
                                   anchor="w", justify="left", wraplength=400)
        self.dest_label.pack(fill="x")
        self.dest_detail = tk.Label(info, text="", font=("Segoe UI", 10), bg="white", anchor="w",
                                    justify="left", wraplength=400, fg="#444")
        self.dest_detail.pack(fill="x")

        # mapa da caixa
        boxf = ttk.LabelFrame(self, text="Caixa organizadora  (clique num espaço para ver o conteúdo)",
                              padding=4)
        boxf.pack(fill="x", padx=8, pady=6)
        self.canvas = tk.Canvas(boxf, height=190, bg="white", highlightthickness=0)
        self.canvas.pack(fill="x")
        self.canvas.bind("<Configure>", lambda e: self.refresh_box())
        self.canvas.bind("<Button-1>", self.on_tile_click)

        self.status_var = tk.StringVar()
        ttk.Label(self, textvariable=self.status_var, relief="sunken", anchor="w",
                  padding=(6, 2)).pack(fill="x", side="bottom")
        self.on_mode()

    def _bind_keys(self):
        self.bind("<space>", lambda e: None if self._typing() else self.capture())
        self.bind("<Return>", lambda e: self.confirm())
        self.bind("<Escape>", lambda e: self.skip())
        for i in range(1, 7):
            self.bind(str(i), lambda e, i=i: None if self._typing() else self.select_candidate(i - 1))

    def _typing(self) -> bool:
        w = self.focus_get()
        return isinstance(w, (tk.Entry, ttk.Entry, ttk.Spinbox, ttk.Combobox))

    # ------------------------------------------------------------ utilidades
    def status(self, text: str):
        self.status_var.set(text)

    def _load_settings(self) -> dict:
        try:
            return json.loads(self.config_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_settings(self):
        try:
            self.config_path.write_text(json.dumps(self.settings), encoding="utf-8")
        except OSError:
            pass

    def _open_camera(self, index: int):
        if self.cap is not None:
            self.cap.release()
        self.cap = open_camera(index)
        if self.cap is None:
            self.status(f"Não consegui abrir a câmera {index}. Escolha outro número em 'Câmera'.")
        else:
            self.settings["camera"] = index
            self._save_settings()

    def source_slot(self) -> int | None:
        v = self.source_var.get()
        return None if v == "pilha" else int(v.split()[-1])

    def rereading(self) -> bool:
        return self.mode_var.get() == "reler"

    # ------------------------------------------------------------ câmera
    def _show(self, img: np.ndarray):
        h, w = img.shape[:2]
        s = min(PREVIEW_W / w, PREVIEW_H / h)
        rgb = cv2.cvtColor(cv2.resize(img, (int(w * s), int(h * s))), cv2.COLOR_BGR2RGB)
        self._photo = ImageTk.PhotoImage(Image.fromarray(rgb))
        self.preview.configure(image=self._photo, width=PREVIEW_W, height=PREVIEW_H)

    def _tick(self):
        if self.state in ("live", "loading") and self.cap is not None:
            ok, frame = self.cap.read()
            if ok and frame is not None:
                self.frame = frame
                from .ocr import center_crop, sharpness
                view = frame.copy()
                if self.crop < 1.0:
                    h, w = view.shape[:2]
                    ch, cw = int(h * self.crop), int(w * self.crop)
                    cv2.rectangle(view, ((w - cw) // 2, (h - ch) // 2), ((w + cw) // 2, (h + ch) // 2),
                                  (0, 255, 255), 2)
                self._show(view)
                self.sharp_var.set(f"nitidez: {sharpness(center_crop(frame, self.crop)):.0f}  "
                                   "(foque até o número ficar o maior possível)")
        self.after(30, self._tick)

    def capture(self):
        if self.state == "loading":
            self.status("O OCR ainda está carregando, aguarde...")
            return
        if self.state != "live":
            return
        if self.frame is None:
            self.status("Sem imagem da câmera.")
            return
        from .ocr import center_crop
        self.frozen = center_crop(self.frame, self.crop).copy()
        self._show(self.frozen)
        self.state = "reading"
        self.read_var.set("Lendo...")
        self.tree.delete(*self.tree.get_children())
        self.worker.inbox.put(self.frozen)

    def _poll_ocr(self):
        try:
            while True:
                msg = self.ocr_out.get_nowait()
                if msg[0] == "ready":
                    self.state = "live"
                    self.status(f"Pronto (OCR: {msg[1]}). Espaço = capturar, Enter = confirmar, "
                                "1–6 = escolher candidato, Esc = pular.")
                elif msg[0] == "error":
                    messagebox.showerror("componentselector", msg[1])
                    if self.state == "reading":
                        self.state = "live"
                elif msg[0] == "result":
                    self.show_result(msg[1])
        except queue.Empty:
            pass
        self.after(100, self._poll_ocr)

    # ------------------------------------------------------------ resultado e confirmação
    def show_result(self, res):
        self.result = res
        self.state = "confirm"
        self.read_var.set(f"Texto lido: {res.raw_text() or '(nada)'}   ({res.elapsed:.1f}s)")
        self.tree.delete(*self.tree.get_children())
        for i, c in enumerate(res.candidates):
            p = c.part
            group = f"{p.category} › {p.subcategory}"
            info = " ".join(x for x in (p.package, describe_attrs(p), ll_text(p.logic_level)) if x)
            if c.source == "regra":
                info = "palpite por prefixo"
            tags = ("ll",) if p.logic_level is True else ("rule",) if c.source == "regra" else ()
            self.tree.insert("", "end", iid=str(i), values=(f"{c.score:.0f}", c.pn, group, info), tags=tags)
        if res.candidates:
            self.select_candidate(0)
        else:
            self.pn_var.set("")
            self.status("Nenhum candidato: digite o part number e confirme.")
            self.pn_entry.focus_set()

    def select_candidate(self, i: int):
        if self.result is None or i >= len(self.result.candidates):
            return
        self.tree.selection_set(str(i))
        self.tree.focus(str(i))

    def on_select(self, _event=None):
        sel = self.tree.selection()
        if not sel or self.result is None:
            return
        c = self.result.candidates[int(sel[0])]
        self.pn_var.set(c.pn)
        if self.rereading():
            self.qty_var.set(str(self.inv.default_qty(c.part, self.source_slot())))
        self.focus_set()   # tira o foco do campo de texto para os atalhos funcionarem

    def _chosen_candidate(self) -> Candidate | None:
        sel = self.tree.selection()
        if not sel or self.result is None:
            return None
        c = self.result.candidates[int(sel[0])]
        return c if clean(self.pn_var.get()) == clean(c.pn) else None

    def confirm(self):
        if self.state != "confirm":
            return
        text = clean(self.pn_var.get())
        if not text:
            self.status("Escolha um candidato ou digite o part number.")
            return
        cand = self._chosen_candidate()
        if cand is not None and cand.source == "catalogo":
            part, source = cand.part, "catalogo"
        elif cand is not None:
            part, source = RegisterDialog.ask(self, cand.pn, cand.part), "regra"
        else:
            part = self.inv.catalog.lookup(text)
            source = "manual"
            if part is None:
                rule = self.inv.catalog.apply_rules(text)
                part = RegisterDialog.ask(self, text, rule.part if rule else None)
        if part is None:
            return
        try:
            qty = max(1, int(self.qty_var.get()))
        except ValueError:
            qty = 1
        raw = self.result.raw_text() if self.result else ""
        if self.rereading():
            src = self.source_slot()
            dest, stays, extra = self.inv.reread(part, qty, src, source, raw)
            detail = "fica onde está" if stays else f"sai {'da pilha' if src is None else f'do espaço {src}'}"
            if extra:
                detail += f" · {extra} peça(s) não constavam lá e foram registradas"
        else:
            _, dest, opened = self.inv.add_new(part, qty, source, raw, self.frozen)
            self.added += qty
            detail = "espaço novo aberto para esta categoria" if opened else ""
        self.show_destination(part, qty, dest, detail)
        self._back_to_live()
        if self.rereading():
            self.on_mode()      # atualiza quantas peças ainda constam na origem

    def show_destination(self, part: Part, qty: int, dest: int, detail: str = ""):
        self.last_dest = dest
        fill = self.inv.fill(dest) / self.inv.capacity(dest)
        self.dest_num.configure(text=f"→{dest}")
        self.dest_label.configure(text=f"{part.pn} ×{qty}  →  espaço {dest}: {self.inv.box[dest].label}")
        lines = [f"{part.category} › {part.subcategory}  {ll_text(part.logic_level)}",
                 f"ocupação do espaço: {fill:.0%}"]
        if fill > 1:
            lines.append("⚠ passou da capacidade: use 'Reorganizar caixa' ao terminar")
        if detail:
            lines.append(detail)
        self.dest_detail.configure(text="\n".join(lines))
        self.refresh_box()

    def _back_to_live(self):
        self.state = "live"
        self.result = None
        self.tree.delete(*self.tree.get_children())
        self.pn_var.set("")
        self.qty_var.set("1")
        self.read_var.set("Próxima peça: aperte Espaço.")
        self.focus_set()

    def skip(self):
        if self.state == "confirm":
            self._back_to_live()
            self.status("Peça pulada.")

    def undo(self):
        if self.rereading():
            return
        last = self.inv.db.last_item()
        if last and messagebox.askyesno("Desfazer", f"Apagar o último registro: {last.part_number} ×{last.quantity}"
                                                    f" (espaço {last.slot})?"):
            self.inv.undo_last()
            self.added = max(0, self.added - last.quantity)
            self.refresh_box()
            self.status(f"Registro #{last.id} apagado.")

    # ------------------------------------------------------------ modos
    def on_mode(self):
        rer = self.rereading()
        self.source_cb.configure(state="readonly" if rer else "disabled")
        self.finish_btn.configure(state="normal" if rer else "disabled")
        if hasattr(self, "undo_btn"):
            self.undo_btn.configure(state="disabled" if rer else "normal")
        if rer:
            src = self.source_slot()
            n = sum(i.quantity for i in self.inv.slot_items(src))
            name = "a pilha" if src is None else f"o espaço {src}"
            self.status(f"Relendo {name}: {n} peça(s) registradas. Para um lote igual, leia uma peça e "
                        "confirme a quantidade total.")
        self.refresh_box()

    def finish_reread(self):
        src = self.source_slot()
        left = self.inv.leftovers(src)
        name = "a pilha" if src is None else f"o espaço {src}"
        if not left:
            messagebox.showinfo("Releitura", f"{name.capitalize()} está em ordem.")
        else:
            lines = "\n".join(f"  #{i.id}  {i.part_number} ×{i.quantity}" for i in left)
            if messagebox.askyesno(
                    "Releitura",
                    f"Ainda constam em {name} peças que deveriam sair:\n\n{lines}\n\n"
                    "Se elas NÃO estão mais lá (o registro estava errado), apagar esses registros?"):
                for i in left:
                    self.inv.db.delete_item(i.id)
        self.mode_var.set("scan")
        self.on_mode()

    # ------------------------------------------------------------ mapa da caixa
    def refresh_box(self):
        c = self.canvas
        c.delete("all")
        self.tiles.clear()
        W = max(c.winfo_width(), 900)
        pad = 4
        src = self.source_slot() if self.rereading() else -1
        rows = [list(BIG_SLOTS), [n for n in ALL_SLOTS if n not in BIG_SLOTS][:6],
                [n for n in ALL_SLOTS if n not in BIG_SLOTS][6:]]
        heights = [74, 54, 54]
        y = 2
        for row, h in zip(rows, heights):
            w = (W - pad * (len(row) + 1)) / len(row)
            for i, n in enumerate(row):
                x0 = pad + i * (w + pad)
                fill = self.inv.fill(n) / self.inv.capacity(n)
                outline, width = "#999", 1
                if n == self.last_dest:
                    outline, width = HIGHLIGHT, 4
                elif n == src:
                    outline, width = SOURCE_COLOR, 4
                c.create_rectangle(x0, y, x0 + w, y + h, fill=fill_color(fill), outline=outline, width=width)
                c.create_text(x0 + 8, y + 4, text=str(n), anchor="nw", font=("Segoe UI", 16, "bold"))
                label = self.inv.box[n].label or "livre"
                c.create_text(x0 + 38, y + 6, text=label, anchor="nw", width=w - 44,
                              font=("Segoe UI", 9, "bold" if self.inv.box[n].label else "normal"),
                              fill="#222" if self.inv.box[n].label else "#999")
                c.create_text(x0 + w - 6, y + h - 4, text=f"{fill:.0%}", anchor="se", font=("Segoe UI", 9))
                self.tiles[n] = (x0, y, x0 + w, y + h)
            y += h + pad
        c.configure(height=y)

    def on_tile_click(self, event):
        for n, (x0, y0, x1, y1) in self.tiles.items():
            if x0 <= event.x <= x1 and y0 <= event.y <= y1:
                SlotDialog(self, n)
                return

    # ------------------------------------------------------------ ações
    def reorganize(self, closing: bool = False):
        prop = self.inv.proposal()
        if prop is None:
            if not closing:
                InstructionsDialog(self, "A organização atual já é a melhor para o inventário.")
            return
        changes = "\n".join(f"  {n:2d}:  {old or '(livre)'}  →  {new or '(livre)'}" for n, old, new in prop.changes)
        if messagebox.askyesno(
                "Reorganizar caixa",
                f"Proposta de nova divisão da caixa:\n\n{changes}\n\n"
                f"Peças já guardadas que precisariam mudar de lugar: {prop.pieces_to_move}\n\nAplicar?"):
            self.inv.apply(prop.box)
            self.refresh_box()
            InstructionsDialog(self, "Caixa reorganizada.")

    def labels(self):
        import webbrowser
        path = self.inv.write_labels()
        webbrowser.open(path.as_uri())
        self.status(f"Etiquetas salvas em {path}")

    def search(self):
        SearchDialog(self)

    def on_close(self):
        if self.added and not self.rereading():
            self.added = 0
            if self.inv.proposal() is not None and messagebox.askyesno(
                    "Antes de sair", "Com as peças desta sessão a caixa pode ficar melhor organizada. "
                                     "Ver a proposta de reorganização?"):
                self.reorganize()
                return
        self.worker.inbox.put(None)
        if self.cap is not None:
            self.cap.release()
        self.inv.close()
        self.destroy()


# ---------------------------------------------------------------------- diálogos
class RegisterDialog(tk.Toplevel):
    """Cadastro de peça desconhecida (vai para o catálogo do usuário)."""

    def __init__(self, app: App, pn: str, suggestion: Part | None):
        super().__init__(app)
        self.app, self.pn, self.result = app, pn, None
        self.title(f"Cadastrar {pn}")
        self.transient(app)
        self.resizable(False, False)
        cats = app.inv.catalog.categories
        f = ttk.Frame(self, padding=12)
        f.pack()
        ttk.Label(f, text=f"'{pn}' não está no catálogo. Os dados ficam salvos para as próximas leituras.",
                  wraplength=380).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        self.cat = tk.StringVar(value=suggestion.category if suggestion else "")
        self.sub = tk.StringVar(value=suggestion.subcategory if suggestion else "")
        self.pkg = tk.StringVar(value=suggestion.package if suggestion else "")
        self.desc = tk.StringVar(value=suggestion.description if suggestion else "")
        self.ll = tk.StringVar(value="?")
        ttk.Label(f, text="Categoria:").grid(row=1, column=0, sticky="w")
        cat_cb = ttk.Combobox(f, textvariable=self.cat, values=list(cats), width=34)
        cat_cb.grid(row=1, column=1, pady=2)
        ttk.Label(f, text="Subcategoria:").grid(row=2, column=0, sticky="w")
        self.sub_cb = ttk.Combobox(f, textvariable=self.sub, width=34)
        self.sub_cb.grid(row=2, column=1, pady=2)
        ttk.Label(f, text="Encapsulamento:").grid(row=3, column=0, sticky="w")
        ttk.Combobox(f, textvariable=self.pkg, values=PACKAGES, width=34).grid(row=3, column=1, pady=2)
        ttk.Label(f, text="Descrição:").grid(row=4, column=0, sticky="w")
        ttk.Entry(f, textvariable=self.desc, width=37).grid(row=4, column=1, pady=2)
        ttk.Label(f, text="Logic level (MOSFET):").grid(row=5, column=0, sticky="w")
        llf = ttk.Frame(f)
        llf.grid(row=5, column=1, sticky="w")
        for v, t in (("s", "Sim"), ("n", "Não"), ("p", "Parcial"), ("?", "Não sei / não se aplica")):
            ttk.Radiobutton(llf, text=t, value=v, variable=self.ll).pack(side="left")
        b = ttk.Frame(f)
        b.grid(row=6, column=0, columnspan=2, pady=(10, 0))
        ttk.Button(b, text="Salvar", command=self.ok).pack(side="left", padx=4)
        ttk.Button(b, text="Cancelar", command=self.destroy).pack(side="left")

        def upd_subs(_e=None):
            self.sub_cb.configure(values=cats.get(self.cat.get(), []))
        cat_cb.bind("<<ComboboxSelected>>", upd_subs)
        upd_subs()
        self.bind("<Return>", lambda e: self.ok())
        self.bind("<Escape>", lambda e: self.destroy())
        cat_cb.focus_set()
        self.grab_set()

    def ok(self):
        cat, sub = self.cat.get().strip(), self.sub.get().strip()
        if not cat or not sub:
            messagebox.showwarning("Cadastro", "Preencha categoria e subcategoria.", parent=self)
            return
        attrs = {}
        ll = {"s": True, "n": False, "p": "parcial"}.get(self.ll.get())
        if ll is not None:
            attrs["logic_level"] = ll
        self.result = Part(pn=self.pn, category=cat, subcategory=sub, package=self.pkg.get().strip(),
                           description=self.desc.get().strip(), attrs=attrs)
        self.app.inv.catalog.add_user_part(self.result)
        self.destroy()

    @classmethod
    def ask(cls, app: App, pn: str, suggestion: Part | None) -> Part | None:
        d = cls(app, pn, suggestion)
        app.wait_window(d)
        return d.result


class InstructionsDialog(tk.Toplevel):
    """O que fazer depois de reorganizar: espaços a reler e conteúdos a mover."""

    def __init__(self, app: App, header: str):
        super().__init__(app)
        self.app = app
        self.title("O que fazer agora")
        self.transient(app)
        self.frame = ttk.Frame(self, padding=12)
        self.frame.pack(fill="both", expand=True)
        self.header = header
        self.render()

    def render(self):
        for w in self.frame.winfo_children():
            w.destroy()
        ttk.Label(self.frame, text=self.header, font=("Segoe UI", 11, "bold")).pack(anchor="w")
        steps = self.app.inv.instructions()
        if not steps:
            ttk.Label(self.frame, text="Nada a mover: tudo está no lugar.").pack(anchor="w", pady=6)
        for st in steps:
            row = ttk.Frame(self.frame)
            row.pack(fill="x", pady=3)
            ttk.Label(row, text="• " + st.text(), wraplength=520).pack(side="left")
            if st.kind == "mover":
                ttk.Button(row, text="Já movi", command=lambda st=st: self.moved(st)).pack(side="right")
            else:
                src = "pilha" if st.source is None else f"espaço {st.source}"
                ttk.Button(row, text="Reler agora", command=lambda s=src: self.reread(s)).pack(side="right")
        if steps:
            ttk.Label(self.frame, text="Se um espaço de destino ainda tem peças que vão sair, esvazie-o "
                                       "antes numa bandeja.", foreground="#666").pack(anchor="w", pady=(8, 0))
        ttk.Button(self.frame, text="Fechar", command=self.destroy).pack(pady=(10, 0))

    def moved(self, st):
        self.app.inv.move_all(st.source, st.dests[0])
        self.app.refresh_box()
        self.render()

    def reread(self, src: str):
        self.app.mode_var.set("reler")
        self.app.source_var.set(src)
        self.app.on_mode()
        self.destroy()


class SlotDialog(tk.Toplevel):
    def __init__(self, app: App, n: int):
        super().__init__(app)
        inv = app.inv
        self.title(f"Espaço {n}")
        self.transient(app)
        f = ttk.Frame(self, padding=10)
        f.pack(fill="both", expand=True)
        size = "grande" if inv.is_big(n) else "pequeno"
        fill = inv.fill(n) / inv.capacity(n)
        extra = "  (recebe o que não tem espaço próprio)" if n == DIVERSOS else ""
        ttk.Label(f, text=f"Espaço {n} ({size}): {inv.box[n].label or 'livre'}{extra}",
                  font=("Segoe UI", 11, "bold")).pack(anchor="w")
        ttk.Label(f, text=f"Ocupação: {fill:.0%} de ~{inv.capacity(n):.0f} TO-220").pack(anchor="w", pady=(0, 6))
        _items_tree(f, inv.slot_items(n))
        ttk.Button(f, text="Fechar", command=self.destroy).pack(pady=(8, 0))


class SearchDialog(tk.Toplevel):
    def __init__(self, app: App):
        super().__init__(app)
        self.app = app
        self.title("Buscar no inventário")
        self.transient(app)
        f = ttk.Frame(self, padding=10)
        f.pack(fill="both", expand=True)
        top = ttk.Frame(f)
        top.pack(fill="x")
        self.q = tk.StringVar()
        e = ttk.Entry(top, textvariable=self.q, width=30)
        e.pack(side="left")
        self.ll = tk.BooleanVar()
        ttk.Checkbutton(top, text="só MOSFET logic level", variable=self.ll, command=self.run).pack(side="left", padx=8)
        ttk.Button(top, text="Buscar", command=self.run).pack(side="left")
        self.body = ttk.Frame(f)
        self.body.pack(fill="both", expand=True, pady=6)
        e.bind("<Return>", lambda ev: self.run())
        e.focus_set()
        self.run()

    def run(self):
        for w in self.body.winfo_children():
            w.destroy()
        items = self.app.inv.db.search(self.q.get().strip(), logic_level=self.ll.get())
        _items_tree(self.body, items, show_slot=True)
        ttk.Label(self.body, text=f"{sum(i.quantity for i in items)} peça(s) em {len(items)} registro(s)").pack(anchor="w")


def _items_tree(parent, items, show_slot: bool = False):
    cols = ("pn", "qtd", "grupo", "pkg", "ll") + (("slot",) if show_slot else ())
    tree = ttk.Treeview(parent, columns=cols, show="headings", height=min(14, max(4, len(items))))
    for c, w, t in (("pn", 110, "Part number"), ("qtd", 50, "Qtd"), ("grupo", 260, "Grupo"),
                    ("pkg", 80, "Encaps."), ("ll", 110, "Logic level"), ("slot", 70, "Espaço")):
        if c in cols:
            tree.heading(c, text=t)
            tree.column(c, width=w, anchor="w")
    agg: dict[tuple, list] = {}
    for it in items:
        key = (it.part_number, it.slot)
        if key in agg:
            agg[key][1] += it.quantity
        else:
            agg[key] = [it, it.quantity]
    for (pn, slot), (it, q) in sorted(agg.items(), key=lambda kv: (kv[1][0].category, kv[0][0])):
        vals = [pn, q, f"{it.category} › {it.subcategory}", it.package, ll_text(it.logic_level)]
        if show_slot:
            vals.append("pilha" if slot is None else slot)
        tree.insert("", "end", values=vals)
    tree.pack(fill="both", expand=True)
    return tree


def main(args) -> int:
    rotations = tuple(int(r) for r in args.rotacoes.split(","))
    app = App(Path(args.dados), args.camera, args.ocr, rotations, args.recorte)
    app.mainloop()
    return 0
