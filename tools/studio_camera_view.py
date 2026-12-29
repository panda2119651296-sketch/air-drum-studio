"""Camera preview, marker colour control, and editable playing area."""

import tkinter as tk
from tkinter import ttk

from drum_kit import BY_NOTE
from studio_camera import MARKER_COLOURS, PREVIEW_SIZE, ZONE_NOTES, zone_note


class CameraPanel:
    def __init__(self, parent, camera, area, changed, close):
        self.camera = camera
        self.area = area
        self.changed = changed
        self.drag_start = None
        self.photo = None
        self.last_preview = None
        self.window = tk.Toplevel(parent)
        self.window.title("摄像头鼓区")
        self.window.resizable(False, False)
        self.window.configure(bg="#222428")
        self.window.protocol("WM_DELETE_WINDOW", close)
        bar = tk.Frame(self.window, bg="#222428", padx=11, pady=8)
        bar.pack(fill="x")
        tk.Label(bar, text="槌尖标记颜色", bg="#222428", fg="#f5eee5",
                 font=("Microsoft YaHei UI", 10)).pack(side="left")
        self.colour = tk.StringVar(value=camera.colour)
        selector = ttk.Combobox(bar, textvariable=self.colour, values=list(MARKER_COLOURS),
                                state="readonly", width=9, exportselection=False)
        selector.pack(side="left", padx=8)
        selector.bind("<<ComboboxSelected>>", lambda _: self.camera.set_colour(self.colour.get()))
        tk.Button(bar, text="关闭摄像头", command=close, bg="#32353b", fg="#f5eee5",
                  relief="flat").pack(side="right")
        width, height = PREVIEW_SIZE
        self.canvas = tk.Canvas(self.window, width=width, height=height, bg="#151619",
                                highlightthickness=0, cursor="crosshair")
        self.canvas.pack()
        self.image = self.canvas.create_image(0, 0, anchor="nw")
        self.canvas.bind("<ButtonPress-1>", self.start_drag)
        self.canvas.bind("<B1-Motion>", self.move_drag)
        self.canvas.bind("<ButtonRelease-1>", self.end_drag)
        self.status = tk.Label(self.window, text="正在打开摄像头…", bg="#222428", fg="#f0b16d",
                               wraplength=500, justify="left", font=("Microsoft YaHei UI", 10))
        self.status.pack(fill="x", padx=11, pady=(8, 2), anchor="w")
        tk.Label(self.window, text="拖框调整整个鼓区。将彩色标记移到格子内，再下击。",
                 bg="#222428", fg="#b8b4b2", font=("Microsoft YaHei UI", 9)).pack(pady=(0, 9))
        self.token = self.window.after(65, self.refresh)

    def start_drag(self, event):
        self.drag_start = self.normalized(event)
        self.canvas.delete("selection")

    def move_drag(self, event):
        if self.drag_start is None:
            return
        x, y = self.drag_start
        end_x, end_y = self.normalized(event)
        w, h = PREVIEW_SIZE
        self.canvas.delete("selection")
        self.canvas.create_rectangle(x * w, y * h, end_x * w, end_y * h, outline="#ffffff",
                                     dash=(3, 3), width=2, tags="selection")

    def end_drag(self, event):
        self.canvas.delete("selection")
        if self.drag_start is None:
            return
        x, y = self.drag_start
        self.drag_start = None
        end_x, end_y = self.normalized(event)
        if abs(end_x - x) < .28 or abs(end_y - y) < .23:
            return
        self.area = min(x, end_x), min(y, end_y), max(x, end_x), max(y, end_y)
        self.changed(self.area)
        self.draw_grid(self.camera.preview.marker if self.camera.preview else None)

    @staticmethod
    def normalized(event):
        return (max(0, min(1, event.x / PREVIEW_SIZE[0])),
                max(0, min(1, event.y / PREVIEW_SIZE[1])))

    def draw_grid(self, marker):
        self.canvas.delete("grid")
        w, h = PREVIEW_SIZE
        x0, y0, x1, y1 = (self.area[0] * w, self.area[1] * h, self.area[2] * w, self.area[3] * h)
        width, height = (x1 - x0) / 3, (y1 - y0) / 2
        current = zone_note(marker, self.area)
        for i, note in enumerate(ZONE_NOTES):
            left, top = x0 + width * (i % 3), y0 + height * (i // 3)
            right, bottom = left + width, top + height
            color = "#f0b16d" if current == note else "#ededed"
            self.canvas.create_rectangle(left, top, right, bottom, outline=color,
                                         width=3 if current == note else 1, tags="grid")
            cx = left + width / 2
            self.canvas.create_rectangle(cx - 38, top + 5, cx + 38, top + 23,
                                         fill="#17191d", outline="", tags="grid")
            self.canvas.create_text(cx, top + 14, text=BY_NOTE[note][1], fill=color,
                                    font=("Microsoft YaHei UI", 9, "bold"), tags="grid")
        if marker is not None:
            x, y = marker[0] * w, marker[1] * h
            self.canvas.create_oval(x - 7, y - 7, x + 7, y + 7, outline="#76faab", width=3, tags="grid")
        self.canvas.tag_raise("selection")

    def refresh(self):
        self.token = None
        preview = self.camera.preview
        if self.camera.error:
            self.status.configure(text=self.camera.error)
        elif preview is not None and preview is not self.last_preview:
            self.photo = tk.PhotoImage(data=preview.image, format="PPM")
            self.canvas.itemconfigure(self.image, image=self.photo)
            self.draw_grid(preview.marker)
            note = zone_note(preview.marker, self.area)
            text = (f"当前鼓区  {BY_NOTE[note][1]}" if note is not None
                    else "槌尖在鼓区外" if preview.marker is not None else "未检测到标记")
            self.status.configure(text=f"{text}    摄像头 {preview.fps:.0f} 帧/秒")
            self.last_preview = preview
        self.token = self.window.after(65, self.refresh)

    def close(self):
        if self.token is not None:
            self.window.after_cancel(self.token)
        self.window.destroy()
