import ctypes
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import sys
import tkinter as tk
from tkinter import filedialog, ttk

import cv2
import mss
import numpy as np
import win32api
import win32con
import win32gui
import win32ui

from recorder import Session, Source

BG = "#f2f5fa"
CARD = "#ffffff"
INK = "#17243a"
MUTED = "#53657e"
ACCENT = "#145ecc"
LINE = "#d8e2ef"


def load_sources(kind, exclude):
    items = []
    if kind == "screen":
        for index, (handle, _, rect) in enumerate(win32api.EnumDisplayMonitors(), 1):
            left, top, right, bottom = rect
            device = win32api.GetMonitorInfo(handle)
            name = f"屏幕 {index} · {right-left} × {bottom-top}"
            if device["Flags"] & 1:
                name += " · 主屏幕"
            items.append(Source(kind, index, name, tuple(rect)))
        return items

    def add(hwnd, _):
        if hwnd in exclude or not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
            return
        title = win32gui.GetWindowText(hwnd).strip()
        if not title or title == "Program Manager":
            return
        if win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE) & win32con.WS_EX_TOOLWINDOW:
            return
        cloak = ctypes.c_int()
        if ctypes.windll.dwmapi.DwmGetWindowAttribute(ctypes.c_void_p(hwnd), 14, ctypes.byref(cloak), 4) == 0 and cloak.value:
            return
        left, top, right, bottom = rect = win32gui.GetWindowRect(hwnd)
        if right - left >= 100 and bottom - top >= 80:
            items.append(Source(kind, hwnd, title, rect))

    win32gui.EnumWindows(add, None)
    return sorted(items, key=lambda item: ("roblox" not in item.name.lower(), item.name.casefold()))


def capture_thumbnail(source):
    if source.kind == "screen":
        x, y, x2, y2 = source.bounds
        with mss.mss() as screen:
            return np.asarray(screen.grab(dict(left=x, top=y, width=x2-x, height=y2-y)))[:, :, 2::-1]
    x, y, x2, y2 = source.bounds
    width, height = x2-x, y2-y
    handle = win32gui.GetWindowDC(source.key)
    dc = win32ui.CreateDCFromHandle(handle)
    memory = dc.CreateCompatibleDC()
    bitmap = win32ui.CreateBitmap()
    previous = None
    try:
        bitmap.CreateCompatibleBitmap(dc, width, height)
        previous = memory.SelectObject(bitmap)
        ok = ctypes.windll.user32.PrintWindow(ctypes.c_void_p(source.key),
            ctypes.c_void_p(memory.GetSafeHdc()), 2)
        if ok:
            image = np.frombuffer(bitmap.GetBitmapBits(True), dtype=np.uint8).reshape(height, width, 4)
            if image[::32, ::32, :3].any():
                return image[:, :, 2::-1]
        return None
    finally:
        if previous is not None:
            memory.SelectObject(previous)
        memory.DeleteDC()
        if bitmap.GetHandle():
            win32gui.DeleteObject(bitmap.GetHandle())
        win32gui.ReleaseDC(source.key, handle)


def photo(parent, source, fixture):
    picture = None
    if fixture:
        color = (33, 69, 112) if source.key % 2 else (51, 99, 131)
        picture = np.full((126, 228, 3), color, dtype=np.uint8)
        picture[15:22, 16:126] = (225, 234, 246)
        picture[35:48, 16:206] = (111, 145, 177)
        picture[58:110, 16:100] = (81, 114, 146)
        picture[58:110, 110:206] = (66, 99, 136)
    else:
        try:
            picture = capture_thumbnail(source)
        except (OSError, ValueError, RuntimeError, win32gui.error):
            pass
    if picture is None:
        return None
    height, width = picture.shape[:2]
    scale = min(232 / width, 130 / height)
    picture = cv2.resize(picture, (max(1, int(width * scale)), max(1, int(height * scale))), interpolation=cv2.INTER_AREA)
    height, width = picture.shape[:2]
    return tk.PhotoImage(master=parent, data=f"P6\n{width} {height}\n255\n".encode() + picture.tobytes(), format="PPM")


class Picker:
    def __init__(self, app):
        self.app = app
        self.source = app.source
        self.kind = app.source.kind if app.source else "window"
        self.dialog = tk.Toplevel(app.root, bg=CARD)
        self.dialog.title("选择录制来源")
        self.dialog.geometry("560x550")
        self.dialog.minsize(550, 365)
        self.dialog.transient(app.root)
        self.dialog.grab_set()
        self.dialog.protocol("WM_DELETE_WINDOW", self.close)
        self.dialog.bind("<Escape>", lambda event: self.close())
        self.cards = {}
        self.photos = []
        self.generation = 0
        nav = tk.Frame(self.dialog, bg=CARD)
        nav.pack(fill="x", padx=18, pady=(10, 5))
        self.tabs = {}
        for kind, title in (("window", "程序"), ("screen", "屏幕")):
            tab = ttk.Button(nav, text=title, command=lambda kind=kind: self.show(kind), width=8)
            tab.pack(side="left", padx=(0, 8))
            self.tabs[kind] = tab
        ttk.Button(nav, text="刷新", command=lambda: self.show(self.kind)).pack(side="right")
        footer = tk.Frame(self.dialog, bg=CARD)
        footer.pack(side="bottom", fill="x", padx=18, pady=12)
        ttk.Button(footer, text="取消", command=self.close).pack(side="right")
        self.confirm = ttk.Button(footer, text="确认来源", style="Accent.TButton", command=self.choose)
        self.confirm.pack(side="right", padx=(0, 8))
        self.canvas = tk.Canvas(self.dialog, bg=CARD, highlightthickness=0)
        scroll = ttk.Scrollbar(self.dialog, orient="vertical", command=self.canvas.yview)
        scroll.pack(side="right", fill="y", padx=(0, 6))
        self.canvas.pack(fill="both", expand=True, padx=(12, 3), pady=4)
        self.canvas.configure(yscrollcommand=scroll.set)
        self.items = tk.Frame(self.canvas, bg=CARD)
        self.region = self.canvas.create_window(0, 0, anchor="nw", window=self.items)
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.region, width=e.width))
        self.items.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.dialog.bind("<MouseWheel>", lambda e: self.canvas.yview_scroll(-int(e.delta / 120), "units"))
        self.show(self.kind)
        self.dialog.after_idle(lambda: self.dialog.focus_force())

    def close(self):
        self.generation += 1
        self.dialog.destroy()

    def show(self, kind):
        self.kind = kind
        self.generation += 1
        if self.source and self.source.kind != kind:
            self.source = None
        for child in self.items.winfo_children():
            child.destroy()
        self.cards.clear()
        self.photos.clear()
        for key, tab in self.tabs.items():
            tab.configure(style="Accent.TButton" if key == kind else "TButton")
        self.items.columnconfigure((0, 1), weight=1, uniform="tile")
        if self.app.fixture:
            entries = (
                [Source("window", 1, "Roblox", (0, 0, 1280, 720)), Source("window", 2, "示例应用", (0, 0, 1600, 900))]
                if kind == "window" else
                [Source("screen", 1, "屏幕 1 · 2560 × 1440 · 主屏幕", (0, 0, 2560, 1440))]
            )
        else:
            entries = load_sources(kind, {self.app.root_hwnd})
        if self.source not in entries:
            self.source = None
        if not entries:
            tk.Label(self.items, text="没有可选来源。打开窗口后点刷新。", bg=CARD, fg=MUTED).grid(padx=12, pady=24)
        for index, item in enumerate(entries):
            tile = tk.Frame(self.items, bg=BG, highlightthickness=2, highlightbackground=LINE)
            tile.grid(row=index // 2, column=index % 2, sticky="ew", padx=7, pady=7)
            thumb = tk.Frame(tile, width=234, height=132, bg="#e3eaf4", cursor="hand2")
            thumb.pack(fill="x")
            thumb.pack_propagate(False)
            image = tk.Label(thumb, text="正在读取预览…", bg="#e3eaf4", fg=MUTED, cursor="hand2")
            image.pack(fill="both", expand=True)
            title = tk.Label(tile, text=item.name, bg=BG, fg=INK, wraplength=220, pady=8, cursor="hand2")
            title.pack(fill="x")
            for control in (tile, thumb, image, title):
                control.bind("<Button-1>", lambda _, item=item: self.select(item))
                control.bind("<Double-Button-1>", lambda _, item=item: (self.select(item), self.choose()))
            self.cards[item] = (tile, image)
        self.update_selection()
        self.canvas.yview_moveto(0)
        self.load_next(iter(entries), self.generation)

    def load_next(self, entries, generation):
        if generation != self.generation or not self.dialog.winfo_exists():
            return
        entry = next(entries, None)
        if entry is None:
            return
        image = photo(self.dialog, entry, self.app.fixture)
        label = self.cards[entry][1]
        if image is None:
            label.configure(text="预览不可用")
        else:
            self.photos.append(image)
            label.configure(image=image, text="")
        self.dialog.after(12, self.load_next, entries, generation)

    def select(self, source):
        self.source = source
        self.update_selection()

    def update_selection(self):
        for item, (tile, _) in self.cards.items():
            tile.configure(highlightbackground=ACCENT if item == self.source else LINE)
        self.confirm.configure(state="normal" if self.source is not None else "disabled")

    def choose(self):
        if self.source is not None:
            self.app.source = self.source
            self.app.source_label.configure(text=self.source.name)
            self.app.buttons()
            self.close()


class App:
    def __init__(self, root, fixture=False):
        self.root = root
        self.fixture = fixture
        self.picker = None
        self.source = None
        self.session = None
        self.closing = False
        self.failed = False
        self.events = SimpleQueue()
        self.root.title("RainRec")
        self.root.geometry("618x480")
        self.root.minsize(550, 460)
        self.root.configure(bg=BG)
        self.root.option_add("*Font", ("Microsoft YaHei UI", 10))
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.update_idletasks()
        self.root_hwnd = win32gui.GetAncestor(self.root.winfo_id(), 2)
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("TButton", padding=(12, 7), background="#e8edf6", foreground=INK, borderwidth=0)
        style.configure("Accent.TButton", background=ACCENT, foreground="#ffffff")
        style.map("TButton", foreground=[("disabled", "#8491a5")], background=[("active", "#dce6f7")])
        style.map("Accent.TButton", background=[("disabled", "#9bb4dc"), ("active", "#124ba2")])
        base = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
        self.folder = base / "Recordings"
        shell = tk.Frame(root, bg=BG, padx=24, pady=17)
        shell.pack(fill="both", expand=True)
        tk.Label(shell, text="RainRec", bg=BG, fg=INK, font=("Segoe UI", 22, "bold"), anchor="w").pack(fill="x")
        region = self.card(shell, "录制来源")
        self.source_label = tk.Label(region, text="请选择程序窗口或屏幕", bg=CARD, fg=MUTED, anchor="w", wraplength=320, justify="left")
        self.source_label.pack(side="left", fill="x", expand=True, pady=5)
        self.pick_button = ttk.Button(region, text="选择录制来源", command=self.pick)
        self.pick_button.pack(side="right")
        options = self.card(shell, "视频设置")
        self.controls = []
        self.resolution = self.option(options, 0, "分辨率", ("720p", "1080p", "1440p", "原始分辨率"), 1)
        self.fps = self.option(options, 1, "帧率", ("30 FPS", "60 FPS", "120 FPS"), 1)
        self.bitrate = self.option(options, 2, "视频比特率", tuple(f"{n} Mbps" for n in (8, 12, 20, 30, 50, 80)), 2)
        self.duration = self.option(options, 3, "回放时长", ("15 秒", "30 秒", "60 秒", "120 秒"), 1)
        actions = tk.Frame(shell, bg=BG)
        actions.pack(fill="x", pady=(0, 9))
        self.record = ttk.Button(actions, text="开始录制", style="Accent.TButton", command=lambda: self.toggle(False))
        self.record.pack(side="left")
        self.replay = ttk.Button(actions, text="开启即时回放", command=lambda: self.toggle(True))
        self.replay.pack(side="left", padx=8)
        self.save = ttk.Button(actions, text="保存回放", command=self.save_clip)
        self.save.pack(side="left")
        self.status = tk.Label(shell, text="MP4 · 画面录制", bg=BG, fg=MUTED, anchor="w", justify="left", wraplength=540)
        self.status.pack(fill="x", pady=(0, 6))
        folders = tk.Frame(shell, bg=BG)
        folders.pack(fill="x")
        ttk.Button(folders, text="更改保存位置", command=self.choose_folder).pack(side="left")
        ttk.Button(folders, text="打开录像文件夹", command=self.open_folder).pack(side="left", padx=8)
        self.buttons()
        self.root.after(60, self.poll)

    def card(self, parent, title):
        card = tk.Frame(parent, bg=CARD, highlightthickness=1, highlightbackground=LINE, padx=14, pady=9)
        card.pack(fill="x", pady=(9, 4))
        tk.Label(card, text=title, fg=INK, bg=CARD, font=("Microsoft YaHei UI", 10, "bold"), anchor="w").pack(fill="x")
        body = tk.Frame(card, bg=CARD)
        body.pack(fill="x", pady=(5, 0))
        return body

    def option(self, parent, row, title, values, default):
        parent.columnconfigure(0, weight=1)
        tk.Label(parent, text=title, fg=INK, bg=CARD, anchor="w").grid(row=row, column=0, sticky="ew", pady=2)
        combo = ttk.Combobox(parent, values=values, state="readonly", width=19)
        combo.current(default)
        combo.grid(row=row, column=1, sticky="ew", pady=2)
        self.controls.append(combo)
        return combo

    def pick(self):
        self.picker = Picker(self)
        return self.picker

    def buttons(self):
        active = self.session is not None
        replay = active and self.session.replay
        can_start = self.source is not None and not active
        self.pick_button.configure(state="disabled" if active else "normal")
        for control in self.controls:
            control.configure(state="disabled" if active else "readonly")
        self.record.configure(text="停止录制" if active and not replay else "开始录制",
                              state="normal" if can_start or (active and not replay) else "disabled")
        self.replay.configure(text="关闭即时回放" if replay else "开启即时回放",
                              state="normal" if can_start or replay else "disabled")
        self.save.configure(state="normal" if replay else "disabled")

    def toggle(self, replay):
        if self.session is not None:
            self.status.configure(text="正在结束录制…")
            self.session.stop()
            return
        if self.source is None or self.fixture:
            return
        self.failed = False
        height = int(self.resolution.get().removesuffix("p")) if self.resolution.current() < 3 else 0
        fps, bitrate, duration = (int(control.get().split()[0]) for control in (self.fps, self.bitrate, self.duration))
        self.session = Session(self.source, height, fps, bitrate, duration, self.folder, replay,
                               lambda kind, value: self.events.put((kind, value)))
        self.session.start()
        self.status.configure(text="正在连接录制来源…")
        self.buttons()

    def save_clip(self):
        if self.session and self.session.replay:
            self.session.request_replay()

    def poll(self):
        try:
            while True:
                key, value = self.events.get_nowait()
                if key == "ready":
                    self.status.configure(text="即时回放缓存中" if self.session.replay else "正在录制")
                elif key == "saved":
                    self.status.configure(text=f"已保存 {value.name}" if not self.failed else
                                          f"{self.status.cget('text')} 已保留 {value.name}")
                elif key == "error":
                    self.failed = True
                    self.status.configure(text=f"录制中断 · {value}")
                elif key == "closed":
                    self.session = None
                    self.buttons()
                    if self.closing:
                        self.root.destroy()
                        return
                    if not self.failed and self.status.cget("text") in ("正在结束录制…", "正在录制", "即时回放缓存中"):
                        self.status.configure(text="录制已停止")
        except Empty:
            pass
        self.root.after(60, self.poll)

    def choose_folder(self):
        if self.session is not None:
            return
        choice = filedialog.askdirectory(parent=self.root, initialdir=str(self.folder.parent))
        if choice:
            self.folder = Path(choice)
            self.status.configure(text=f"保存位置 · {self.folder}")

    def open_folder(self):
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            os.startfile(self.folder)
        except OSError as error:
            self.status.configure(text=f"无法打开录像文件夹 · {error}")

    def close(self):
        if self.session:
            self.closing = True
            self.session.stop()
            self.status.configure(text="正在保存录像…")
        else:
            self.root.destroy()


def run():
    if not ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
        ctypes.windll.user32.SetProcessDPIAware()
    if len(sys.argv) == 3 and sys.argv[1] == "--worker":
        from worker import run_worker
        run_worker(Path(sys.argv[2]))
        return
    root = tk.Tk()
    app = App(root)
    root.mainloop()


if __name__ == "__main__":
    run()
