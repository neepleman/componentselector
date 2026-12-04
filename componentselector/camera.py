"""Captura do microscópio USB (aparece como webcam comum / UVC)."""

from __future__ import annotations

import sys

import cv2
import numpy as np

from .ocr import center_crop, sharpness

WINDOW = "componentselector"
KEY_ESC, KEY_ENTER, KEY_SPACE = 27, 13, 32


def _api() -> int:
    # No Windows o DirectShow abre a câmera bem mais rápido que o backend padrão.
    return cv2.CAP_DSHOW if sys.platform.startswith("win") else cv2.CAP_ANY


def list_cameras(max_index: int = 6) -> list[tuple[int, int, int]]:
    found = []
    for i in range(max_index):
        cap = cv2.VideoCapture(i, _api())
        if cap.isOpened():
            ok, frame = cap.read()
            if ok and frame is not None:
                found.append((i, frame.shape[1], frame.shape[0]))
        cap.release()
    return found


class Camera:
    def __init__(self, index: int = 0, width: int | None = None, height: int | None = None,
                 crop: float = 1.0):
        self.cap = cv2.VideoCapture(index, _api())
        if not self.cap.isOpened():
            raise RuntimeError(f"Não consegui abrir a câmera {index}. Rode 'componentselector cameras'.")
        if width:
            self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        if height:
            self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        self.crop = crop
        cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL)

    def read(self) -> np.ndarray:
        ok, frame = self.cap.read()
        if not ok or frame is None:
            raise RuntimeError("A câmera parou de enviar imagens.")
        return frame

    def capture(self) -> np.ndarray | None:
        """Mostra a imagem ao vivo até ESPAÇO/ENTER (devolve o quadro) ou Q/ESC (devolve None)."""
        while True:
            frame = self.read()
            view = frame.copy()
            h, w = view.shape[:2]
            if self.crop < 1.0:
                ch, cw = int(h * self.crop), int(w * self.crop)
                y, x = (h - ch) // 2, (w - cw) // 2
                cv2.rectangle(view, (x, y), (x + cw, y + ch), (0, 255, 255), 1)
            roi = center_crop(frame, self.crop)
            _label(view, f"nitidez {sharpness(roi):.0f}   ESPACO/ENTER: capturar   Q/ESC: sair", 0)
            cv2.imshow(WINDOW, view)
            key = cv2.waitKey(15) & 0xFF
            if key in (KEY_SPACE, KEY_ENTER):
                return roi
            if key in (KEY_ESC, ord("q"), ord("Q")):
                return None
            if cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                return None

    def show_still(self, img: np.ndarray, text: str) -> None:
        """Congela a foto capturada na janela enquanto a confirmação acontece no terminal."""
        view = img.copy()
        _label(view, text, 0)
        cv2.imshow(WINDOW, view)
        cv2.waitKey(1)

    def pump(self) -> None:
        """Processa eventos da janela (chamado enquanto o terminal espera uma resposta)."""
        cv2.waitKey(1)

    def close(self) -> None:
        self.cap.release()
        cv2.destroyAllWindows()


def _label(img: np.ndarray, text: str, line: int) -> None:
    font, scale = cv2.FONT_HERSHEY_SIMPLEX, 0.6
    (tw, th), base = cv2.getTextSize(text, font, scale, 1)
    y = 10 + (th + base + 10) * line
    cv2.rectangle(img, (0, y), (tw + 20, y + th + base + 10), (0, 0, 0), -1)   # faixa preta
    cv2.putText(img, text, (10, y + th + 5), font, scale, (0, 255, 0), 1, cv2.LINE_AA)
