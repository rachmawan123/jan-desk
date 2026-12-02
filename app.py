"""Watch a screen region and paint riichi terms over the Japanese words."""

from __future__ import annotations

import ctypes
import queue
import sys
import threading
import tkinter as tk
from tkinter import font as tkfont

from terms import label_for

KEY = "#ff00ff"
INTERVAL_MS = 800


def _dpi() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _click_through(widget: tk.Misc) -> None:
    if sys.platform != "win32":
        return
    hwnd = ctypes.windll.user32.GetParent(widget.winfo_id())
    if not hwnd:
        hwnd = widget.winfo_id()
    style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
    ctypes.windll.user32.SetWindowLongW(hwnd, -20, style | 0x80000 | 0x20 | 0x80 | 0x08000000)


class App:
    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title("Jan Desk")
        self.root.geometry("280x168+40+40")
        self.root.configure(bg="#f3eee6")
        self.root.attributes("-topmost", True)
        self.region = None
        self.watching = False
        self.worker = None
        self.results = queue.Queue()
        self.engine = None
        self.status = tk.StringVar(value="Pick the game window first.")
        self._build_panel()
        self.overlay = self._build_overlay()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.after(200, self._drain)

    def _build_panel(self) -> None:
        title = tkfont.Font(family="Segoe UI", size=16, weight="bold")
        body = tkfont.Font(family="Segoe UI", size=10)
        tk.Label(self.root, text="Jan Desk", bg="#f3eee6", fg="#2a211c", font=title).pack(anchor="w", padx=14, pady=(12, 0))
        tk.Label(
            self.root,
            textvariable=self.status,
            bg="#f3eee6",
            fg="#7a6a5c",
            font=body,
            wraplength=250,
            justify="left",
        ).pack(anchor="w", padx=14, pady=6)
        row = tk.Frame(self.root, bg="#f3eee6")
        row.pack(fill="x", padx=14, pady=8)
        tk.Button(row, text="Pick area", command=self.pick, bg="#fffaf4", fg="#2a211c", relief="flat", padx=10, pady=6).pack(side="left")
        self.watch_btn = tk.Button(row, text="Watch", command=self.toggle, bg="#c23b3b", fg="#fffaf4", relief="flat", padx=10, pady=6)
        self.watch_btn.pack(side="left", padx=8)

    def _build_overlay(self) -> tk.Toplevel:
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=KEY)
        try:
            win.attributes("-transparentcolor", KEY)
        except tk.TclError:
            pass
        win.withdraw()
        canvas = tk.Canvas(win, bg=KEY, highlightthickness=0, bd=0)
        canvas.pack(fill="both", expand=True)
        self.canvas = canvas
        self.overlay_win = win
        return win

    def pick(self) -> None:
        self.stop()
        glass = tk.Toplevel(self.root)
        glass.attributes("-fullscreen", True)
        glass.attributes("-topmost", True)
        glass.attributes("-alpha", 0.25)
        glass.configure(bg="#2a211c")
        glass.config(cursor="crosshair")
        box = {"x": 0, "y": 0, "id": None}

        def down(event):
            box["x"], box["y"] = event.x_root, event.y_root
            if box["id"] is not None:
                glass_canvas.delete(box["id"])
            box["id"] = glass_canvas.create_rectangle(event.x, event.y, event.x, event.y, outline="#c23b3b", width=2)

        def drag(event):
            if box["id"] is None:
                return
            glass_canvas.coords(box["id"], box["x"] - glass.winfo_rootx(), box["y"] - glass.winfo_rooty(), event.x, event.y)

        def up(event):
            x1, y1 = box["x"], box["y"]
            x2, y2 = event.x_root, event.y_root
            glass.destroy()
            left, top = min(x1, x2), min(y1, y2)
            width, height = abs(x2 - x1), abs(y2 - y1)
            if width < 40 or height < 40:
                self.status.set("Area too small. Drag across the table.")
                return
            self.region = (left, top, width, height)
            self.status.set(f"Area set ({width}×{height}). Press Watch.")

        glass_canvas = tk.Canvas(glass, bg="#2a211c", highlightthickness=0)
        glass_canvas.pack(fill="both", expand=True)
        glass.bind("<ButtonPress-1>", down)
        glass.bind("<B1-Motion>", drag)
        glass.bind("<ButtonRelease-1>", up)
        glass.bind("<Escape>", lambda _e: glass.destroy())

    def toggle(self) -> None:
        if self.watching:
            self.stop()
            return
        if self.region is None:
            self.status.set("Pick the game area first.")
            return
        if sys.platform != "win32":
            self.status.set("The overlay only runs on Windows.")
            return
        self.watching = True
        self.watch_btn.configure(text="Pause")
        self.status.set("Reading the table…")
        self.worker = threading.Thread(target=self._loop, daemon=True)
        self.worker.start()

    def stop(self) -> None:
        self.watching = False
        self.watch_btn.configure(text="Watch")
        self.overlay_win.withdraw()
        if self.region:
            self.status.set("Paused.")

    def _ensure_engine(self):
        if self.engine is None:
            from rapidocr_onnxruntime import RapidOCR

            self.engine = RapidOCR()
        return self.engine

    def _loop(self) -> None:
        import mss
        import numpy as np
        from PIL import Image

        engine = self._ensure_engine()
        with mss.mss() as sct:
            while self.watching and self.region:
                left, top, width, height = self.region
                shot = sct.grab({"left": left, "top": top, "width": width, "height": height})
                image = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
                result, _elapsed = engine(np.array(image))
                paints = []
                for row in result or []:
                    box, text, _score = row[0], str(row[1]), row[2]
                    label = label_for(text.replace(" ", ""))
                    if label:
                        paints.append((box, label))
                self.results.put(paints)
                if self.watching:
                    threading.Event().wait(INTERVAL_MS / 1000)

    def _drain(self) -> None:
        latest = None
        try:
            while True:
                latest = self.results.get_nowait()
        except queue.Empty:
            pass
        if latest is not None and self.watching and self.region:
            self._paint(latest)
        self.root.after(100, self._drain)

    def _paint(self, paints) -> None:
        left, top, width, height = self.region
        self.overlay_win.geometry(f"{width}x{height}+{left}+{top}")
        self.overlay_win.deiconify()
        self.canvas.configure(width=width, height=height)
        self.canvas.delete("all")
        face = tkfont.Font(family="Segoe UI", size=11, weight="bold")
        for box, label in paints:
            xs = [point[0] for point in box]
            ys = [point[1] for point in box]
            x1, y1, x2, y2 = min(xs), min(ys), max(xs), max(ys)
            self.canvas.create_rectangle(x1, y1, x2, y2, fill="#fffaf4", outline="#c23b3b", width=1)
            self.canvas.create_text((x1 + x2) / 2, (y1 + y2) / 2, text=label, fill="#c23b3b", font=face)
        self.overlay_win.update_idletasks()
        _click_through(self.overlay_win)
        self.status.set(f"Watching · {len(paints)} word" + ("s" if len(paints) != 1 else ""))

    def close(self) -> None:
        self.watching = False
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    _dpi()
    App().run()


if __name__ == "__main__":
    main()
