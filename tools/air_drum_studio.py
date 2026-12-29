"""Live Windows UI for the ESP32-S3 air drum."""

import argparse
import csv
from dataclasses import astuple, replace
from datetime import datetime
import logging
import math
from pathlib import Path
from queue import Empty
import time
import tkinter as tk
from tkinter import filedialog, ttk

from drum_kit import BY_NOTE, DRUMS, VISIBLE_PAD
from studio_acceptance import AcceptanceCapture, B4_MODES, TEST_MODES, evaluate_directory, test_duration_ms
from studio_audio import DrumAudio
from studio_camera import Camera, DEFAULT_AREA
from studio_camera_view import CameraPanel
from studio_kit_view import DrumSurface
from studio_link import AngleStatus, Direction, Hit, Sample, Status, StudioLink, studio_devices
from studio_sticks import ROLE_NAMES, Stick, assign_ports, load_roles, save_roles


BG = "#151418"
PANEL = "#212024"
SURFACE = "#302e35"
LINE = "#484047"
TEXT = "#f7efe5"
MUTED = "#bdb2ad"
ACCENT = "#f5b77d"
SELECT_SURFACE = "#493127"
AXES = ("#8bc5ab", "#f0b16d", "#b0a8eb")
FONT = "Microsoft YaHei UI"
MONO = "Consolas"
WINDOW_MS = 4200
PRESETS = {
    "连击": (80, 35, 65, 45),
    "灵敏": (75, 35, 65, 60),
    "均衡": (95, 45, 90, 75),
    "稳健": (115, 55, 130, 100),
}
PHASES = {0: "等待挥击", 1: "等待制动", 2: "等待回程"}
SOURCE_NAMES = {"G": "挥击", "B": "BOOT", "P": "试听", "D": "演示"}
ACCEPTANCE_DIR = Path(__file__).resolve().parent.parent / "acceptance_logs"
STICK_NUMBERS = {"L": 1, "R": 2}


def label(parent, text="", *, bg=PANEL, fg=TEXT, size=10, bold=False, **kwargs):
    return tk.Label(parent, text=text, background=bg, foreground=fg,
                    font=(FONT, size, "bold" if bold else "normal"), **kwargs)


def button(parent, text, command, *, primary=False):
    return tk.Button(parent, text=text, command=command, cursor="hand2", relief="flat",
                     bd=0, font=(FONT, 10, "bold" if primary else "normal"),
                     foreground=BG if primary else TEXT, background=ACCENT if primary else SURFACE,
                     activebackground="#ffd6a3" if primary else LINE,
                     activeforeground=BG if primary else TEXT, padx=12, pady=6,
                     disabledforeground="#888489", highlightthickness=0)


class Trace(tk.Canvas):
    def __init__(self, parent, axes, unit, floor):
        super().__init__(parent, bg=PANEL, highlightthickness=0, height=125)
        self.axes = axes
        self.unit = unit
        self.floor = floor
        self.previous_scale = floor

    def render(self, samples, markers):
        self.delete("all")
        width, height = self.winfo_width(), self.winfo_height()
        x0, x1, y0, y1 = 58, width - 17, 13, height - 24
        if x1 <= x0 or y1 <= y0:
            return
        mid = (y0 + y1) / 2
        end = samples[-1].ms if samples else 0
        begin = end - WINDOW_MS
        window = [sample for sample in samples if sample.ms >= begin]
        factor = 1000 if self.unit == "g" else 1
        maximum = max((abs(getattr(sample, axis)) / factor for sample in window
                       for axis in self.axes), default=0)
        grid_step = self.floor / 2
        target = max(self.floor, math.ceil(maximum / grid_step) * grid_step)
        self.previous_scale = max(target, self.previous_scale * 0.96)
        scale = self.previous_scale

        for index in range(5):
            y = y0 + index * (y1 - y0) / 4
            self.create_line(x0, y, x1, y, fill=LINE if index == 2 else SURFACE)
            value = scale * (1 - index * 0.5)
            self.create_text(x0 - 8, y, text=f"{value:+.1f}" if self.unit == "g" else f"{value:+.0f}",
                             anchor="e", fill=MUTED, font=(MONO, 9))
        for index in range(5):
            x = x0 + index * (x1 - x0) / 4
            self.create_line(x, y0, x, y1, fill=SURFACE)
        self.create_text(x0, y1 + 13, text=f"−{WINDOW_MS / 1000:.1f} s", anchor="w",
                         fill=MUTED, font=(MONO, 9))
        self.create_text(x1, y1 + 13, text="0 s", anchor="e", fill=MUTED, font=(MONO, 9))
        if not window:
            self.create_text((x0 + x1) / 2, mid, text="等待六轴数据", fill=MUTED, font=(FONT, 10))
            return

        def abscissa(ms):
            return x0 + (ms - begin) * (x1 - x0) / WINDOW_MS

        for mark in markers:
            if begin <= mark.ms <= end and mark.source in ("G", "D"):
                x = abscissa(mark.ms)
                self.create_line(x, y0, x, y1, fill="#836745", dash=(3, 4))
        for axis, color in zip(self.axes, AXES):
            points = []
            for sample in window:
                y = mid - getattr(sample, axis) / factor / scale * (y1 - y0) / 2
                points.extend((abscissa(sample.ms), y))
            if len(points) >= 4:
                self.create_line(*points, fill=color, width=2)


class Studio:
    def __init__(self, root, *, demo=False, muted=False):
        self.root = root
        self.root.title("空气鼓工作室  |  Air Drum Studio")
        self.root.geometry("1280x840")
        self.root.minsize(1055, 720)
        self.root.configure(bg=BG)
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(1, weight=1)
        self.audio = DrumAudio()
        self.muted = tk.BooleanVar(value=muted)
        self.sticks = {role: Stick(role) for role in ROLE_NAMES}
        self.stick = self.sticks["L"]
        self.demo = False
        self.start_demo_at = 0.0
        self.demo_last_hit = -1000
        self.camera = None
        self.camera_panel = None
        self.camera_area = DEFAULT_AREA
        self.camera_focus = None
        self.view = "kit"
        self.last_note = tk.StringVar(value="等候击打")
        self.last_note_detail = tk.StringVar(value="MIDI 通道 10")
        self.draft = [tk.IntVar(value=value) for value in PRESETS["均衡"]]
        self.action_text = tk.StringVar(value="点击鼓件或按 1–6 演奏")
        self.link_notices = {}
        self.pose_text = tk.StringVar(value="连接开发板后，录入水平与抬高姿态。")
        self.detector_text = tk.StringVar(value="连接设备后显示判定状态")
        self.imu_text = tk.StringVar(value="六轴传感器 —")
        self.direction_text = tk.StringVar(value="方向  ·  双向")
        self.audio_text = tk.StringVar(value="正在载入鼓声音源…")
        self.capture = None
        self.acceptance_text = tk.StringVar(value="等待对时")
        self._header()
        self._body()
        label(root, bg=BG, fg=MUTED, size=10, textvariable=self.action_text,
              anchor="w").grid(row=2, column=0, sticky="ew", padx=22, pady=(3, 11))
        self.root.bind("<KeyPress>", self.keyboard)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        if demo:
            self.toggle_demo()
        self.poll_input()
        self.tick()

    def _header(self):
        bar = tk.Frame(self.root, bg=BG)
        bar.grid(row=0, column=0, sticky="ew", padx=22, pady=(14, 14))
        bar.columnconfigure(1, weight=1)
        title = tk.Frame(bar, bg=BG)
        title.grid(row=0, column=0, sticky="w")
        badge = tk.Canvas(title, width=38, height=38, bg=BG, highlightthickness=0)
        badge.pack(side="left", padx=(0, 10))
        badge.create_rectangle(2, 2, 36, 36, fill="#472d21", outline="#a46b40")
        badge.create_oval(7, 14, 31, 27, fill="#b57547", outline="#f5c288", width=2)
        badge.create_line(11, 19, 24, 6, fill="#f0be7d", width=3)
        names = tk.Frame(title, bg=BG)
        names.pack(side="left")
        label(names, "空气鼓工作室", bg=BG, size=17, bold=True).pack(anchor="w")
        label(names, "AIR DRUM STUDIO", bg=BG, fg=MUTED, size=8).pack(anchor="w")
        controls = tk.Frame(bar, bg=SURFACE, padx=2, pady=2)
        controls.grid(row=0, column=1)
        self.tabs = {}
        for view, text in (("kit", "鼓组演奏"), ("debug", "传感器调试")):
            control = button(controls, text, lambda name=view: self.show_view(name))
            control.pack(side="left")
            self.tabs[view] = control
        roles = tk.Frame(bar, bg=BG)
        roles.grid(row=0, column=2, padx=(4, 10), sticky="e")
        self.role_buttons = {}
        for role, name in ROLE_NAMES.items():
            control = button(roles, f"{name} 未连接", lambda chosen=role: self.select_stick(chosen))
            control.pack(side="left", padx=(0, 4))
            self.role_buttons[role] = control
        commands = tk.Frame(bar, bg=BG)
        commands.grid(row=0, column=3)
        self.connect_button = button(commands, "接入", self.toggle_link, primary=True)
        self.connect_button.pack(side="left", padx=(0, 4))
        self.disconnect_button = button(commands, "断开", self.disconnect)
        self.disconnect_button.pack(side="left")
        self._show_links()

    def _body(self):
        deck = tk.Frame(self.root, bg=BG)
        deck.grid(row=1, column=0, sticky="nsew", padx=22)
        deck.columnconfigure(0, weight=1)
        deck.rowconfigure(0, weight=1)
        self.kit_view = tk.Frame(deck, bg=BG)
        self.debug_view = tk.Frame(deck, bg=BG)
        self._kit_view(self.kit_view)
        self._debug_view(self.debug_view)
        self.show_view("kit")

    def show_view(self, view):
        self.view = view
        hidden, visible = ((self.debug_view, self.kit_view) if view == "kit"
                           else (self.kit_view, self.debug_view))
        hidden.grid_remove()
        visible.grid(row=0, column=0, sticky="nsew")
        for name, tab in self.tabs.items():
            tab.configure(bg=SELECT_SURFACE if name == view else SURFACE,
                          fg=ACCENT if name == view else TEXT)

    def _kit_view(self, body):
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, minsize=282)
        body.rowconfigure(0, weight=1)
        stage = tk.Frame(body, bg=PANEL, highlightthickness=1, highlightbackground=LINE)
        stage.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        stage.columnconfigure(0, weight=1)
        stage.rowconfigure(1, weight=1)
        top = tk.Frame(stage, bg=PANEL, padx=12, pady=8)
        top.grid(row=0, column=0, sticky="ew")
        self.kit_tabs = {}
        for layout, title in (("acoustic", "原声鼓组"), ("pads", "电子鼓垫")):
            control = button(top, title, lambda name=layout: self.change_kit(name))
            control.pack(side="left", padx=(0, 5))
            self.kit_tabs[layout] = control
        tk.Checkbutton(top, text="静音", variable=self.muted, background=PANEL,
                       foreground=MUTED, activebackground=PANEL, activeforeground=TEXT,
                       selectcolor=SURFACE, font=(FONT, 10), cursor="hand2").pack(side="right")
        self.demo_button = button(top, "演示模式", self.toggle_demo)
        self.demo_button.pack(side="right", padx=(4, 8))
        label(top, textvariable=self.direction_text, fg=MUTED, size=9).pack(side="right", padx=4)
        self.pads = DrumSurface(stage, self.choose)
        self.pads.grid(row=1, column=0, sticky="nsew", padx=1)
        self.change_kit("acoustic")
        key_strip = tk.Frame(stage, bg=PANEL, padx=10, pady=9)
        key_strip.grid(row=2, column=0, sticky="ew")
        self.key_buttons = {}
        for index, (note, name, _, _) in enumerate(DRUMS):
            key_strip.columnconfigure(index, weight=1, uniform="drum_key")
            key = button(key_strip, f"{index + 1}  {name}", lambda current=note: self.choose(current))
            key.configure(padx=7, font=(FONT, 10, "bold"))
            key.grid(row=0, column=index, padx=2, sticky="ew")
            self.key_buttons[note] = key

        acceptance = tk.Frame(stage, bg=PANEL, padx=10)
        acceptance.grid(row=3, column=0, sticky="ew", pady=(0, 8))
        controls = tk.Frame(acceptance, bg=PANEL)
        controls.pack(fill="x")
        label(controls, "验收", bold=True).pack(side="left", padx=(0, 8))
        self.test_mode = ttk.Combobox(controls, state="readonly", width=21, values=tuple(TEST_MODES.values()))
        self.test_mode.current(list(TEST_MODES).index("B6"))
        self.test_mode.pack(side="left", padx=(0, 5))
        self.record_button = button(controls, "开始记录", self.toggle_recording, primary=True)
        self.record_button.pack(side="left", padx=(0, 5))
        self.evaluate_button = button(controls, "评估 B2–B6", self.evaluate_tests)
        self.evaluate_button.pack(side="left")
        self.beat_label = label(acceptance, textvariable=self.acceptance_text, fg=ACCENT,
                                anchor="w", size=10, bold=True)
        self.beat_label.pack(fill="x", pady=(4, 0))

        panel = tk.Frame(body, bg=PANEL, padx=15, pady=14, highlightthickness=1, highlightbackground=LINE)
        panel.grid(row=0, column=1, sticky="nsew")
        voice_card = tk.Frame(panel, bg="#2b2527")
        voice_card.pack(fill="x", pady=(0, 8))
        tk.Frame(voice_card, width=3, bg=ACCENT).pack(side="left", fill="y")
        voice_info = tk.Frame(voice_card, bg="#2b2527", padx=12, pady=6)
        voice_info.pack(side="left", fill="x", expand=True)
        self.voice_label = label(voice_info, "左槌 · 挥击鼓件", bg="#2b2527", fg=MUTED, anchor="w", size=9)
        self.voice_label.pack(fill="x")
        self.sound_text = label(voice_info, "", bg="#2b2527", fg=TEXT, size=22, bold=True, anchor="w")
        self.sound_text.pack(fill="x", pady=(1, 0))
        self.sound_note = label(voice_info, "", bg="#2b2527", fg=ACCENT, size=9, anchor="w")
        self.sound_note.pack(fill="x")
        self._set_selection(self.stick.selected)
        self._divider(panel)
        label(panel, "选鼓方式", bold=True, anchor="w").pack(fill="x", pady=(10, 5))
        modes = tk.Frame(panel, bg=PANEL)
        modes.pack(fill="x")
        self.fixed_button = button(modes, "手动点选", lambda: self.set_pose_mode(False))
        self.fixed_button.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self.pose_button = button(modes, "角度鼓区", self.select_angle_mode)
        self.pose_button.pack(side="left", fill="x", expand=True)
        self.camera_button = button(panel, "摄像头分区", self.toggle_camera)
        self.camera_button.pack(fill="x", pady=(5, 0))
        label(panel, textvariable=self.pose_text, fg=MUTED, justify="left", anchor="nw",
              size=9, wraplength=238).pack(fill="x", pady=(8, 8))
        pose_actions = tk.Frame(panel, bg=PANEL)
        pose_actions.pack(fill="x", pady=(0, 12))
        self.capture_button = button(pose_actions, "录入水平姿态", self.capture_recognition_pose)
        self.capture_button.configure(padx=7)
        self.capture_button.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self.clear_pose_button = button(pose_actions, "重校", self.reset_recognition_pose)
        self.clear_pose_button.configure(padx=7)
        self.clear_pose_button.pack(side="right")
        self._divider(panel)
        label(panel, "最近一击", fg=MUTED, anchor="w").pack(fill="x", pady=(11, 2))
        label(panel, textvariable=self.last_note, size=16, bold=True, anchor="w").pack(fill="x")
        label(panel, textvariable=self.last_note_detail, fg=MUTED, size=9,
              anchor="w").pack(fill="x", pady=(2, 7))
        self.meter = tk.Canvas(panel, width=226, height=11, bg=PANEL, highlightthickness=0)
        self.meter.pack(fill="x")
        self.quick_tuning = tk.Frame(panel, bg=PANEL)
        self.quick_tuning.pack(fill="x", pady=(9, 0))
        for name in ("稳健", "均衡", "连击"):
            control = button(self.quick_tuning, name, lambda preset=name: self.apply_preset(preset))
            control.configure(padx=4, pady=3)
            control.pack(side="left", fill="x", expand=True, padx=2)
        self.meter_key = None
        self.last_velocity = 0
        self._sync_pose_controls()

    @staticmethod
    def _divider(parent):
        tk.Frame(parent, bg=LINE, height=1).pack(fill="x")

    def change_kit(self, layout):
        self.pads.set_layout(layout)
        for name, tab in self.kit_tabs.items():
            tab.configure(bg=SELECT_SURFACE if name == layout else SURFACE,
                          fg=ACCENT if name == layout else TEXT)

    def _debug_view(self, body):
        body.columnconfigure(0, weight=5, minsize=510)
        body.columnconfigure(1, weight=2, minsize=430)
        body.rowconfigure(0, weight=1)
        left = tk.Frame(body, bg=PANEL, padx=16, pady=11)
        right = tk.Frame(body, bg=PANEL, padx=15, pady=11)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        right.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        left.columnconfigure(0, weight=1)
        left.rowconfigure(3, weight=1)
        left.rowconfigure(5, weight=1)

        top = tk.Frame(left, bg=PANEL)
        top.grid(row=0, column=0, sticky="ew")
        label(top, "实时六轴信号", size=15, bold=True).pack(side="left")
        button(top, "导出 CSV", self.export).pack(side="right")
        self.freeze_button = button(top, "冻结曲线", self.freeze)
        self.freeze_button.pack(side="right", padx=7)
        label(left, fg=MUTED, textvariable=self.imu_text, anchor="w").grid(
            row=1, column=0, sticky="ew", pady=(3, 6))
        self.accel_value = self._trace_header(left, 2, "加速度", "g")
        self.accel = Trace(left, ("ax", "ay", "az"), "g", 1.5)
        self.accel.grid(row=3, column=0, sticky="nsew")
        self.gyro_value = self._trace_header(left, 4, "角速度", "°/s")
        self.gyro = Trace(left, ("gx", "gy", "gz"), "°/s", 300)
        self.gyro.grid(row=5, column=0, sticky="nsew")
        label(left, "击打判定", size=12, bold=True, anchor="w").grid(
            row=6, column=0, sticky="ew", pady=(5, 0))
        label(left, textvariable=self.detector_text, size=10, fg=MUTED, justify="left",
              anchor="w").grid(row=7, column=0, sticky="ew", pady=(3, 2))
        self.events = tk.Label(left, text="暂无击打", bg=SURFACE, fg=ACCENT, anchor="w",
                               font=(FONT, 10), padx=10, pady=7)
        self.events.grid(row=8, column=0, sticky="ew", pady=(5, 0))

        right.columnconfigure(0, weight=1)
        label(right, "挥击设置", size=15, bold=True, anchor="w").grid(
            row=0, column=0, sticky="ew", pady=(0, 9))
        direction = tk.Frame(right, bg=PANEL)
        direction.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        label(direction, textvariable=self.direction_text, fg=ACCENT, size=9,
              anchor="w").pack(side="left", fill="x", expand=True)
        self.learn_button = button(direction, "学习下击方向", lambda: self.direction_command("L"))
        self.learn_button.pack(side="right", padx=(5, 0))
        self.both_button = button(direction, "双向", lambda: self.direction_command("D"))
        self.both_button.pack(side="right")
        for control in (self.learn_button, self.both_button):
            control.configure(state="disabled")
        self._tuning(right)
        label(right, "电脑音源", size=14, bold=True, anchor="w").grid(
            row=3, column=0, sticky="ew", pady=(16, 2))
        label(right, textvariable=self.audio_text, fg=MUTED, anchor="w",
              justify="left", wraplength=390).grid(row=4, column=0, sticky="ew", pady=(4, 0))
    def _trace_header(self, parent, row, title, unit):
        bar = tk.Frame(parent, bg=PANEL)
        bar.grid(row=row, column=0, sticky="ew")
        label(bar, f"{title}  ·  {unit}", bold=True).pack(side="left")
        values = []
        for axis, color in zip(("X", "Y", "Z"), AXES):
            value = label(bar, f"{axis}  —", fg=color, size=10, width=10)
            value.pack(side="left", padx=(6, 0))
            values.append(value)
        return values

    def _tuning(self, parent):
        panel = tk.Frame(parent, bg=PANEL)
        panel.grid(row=2, column=0, sticky="ew", pady=(4, 0))
        panel.columnconfigure(1, weight=1)
        label(panel, "灵敏度", size=14, bold=True).grid(row=0, column=0, sticky="w")
        buttons = tk.Frame(panel, bg=PANEL)
        buttons.grid(row=0, column=1, columnspan=2, sticky="e")
        for name, preset in PRESETS.items():
            button(buttons, name, lambda values=preset: self.set_draft(values)).pack(side="left", padx=(4, 0))
        bounds = (
            ("起挥角速度", 45, 260, "°/s"), ("制动降速", 20, 160, "°/s"),
            ("制动加速度", 30, 500, "mg"), ("最短击打间隔", 40, 240, "ms"),
        )
        for index, (title, minimum, maximum, unit) in enumerate(bounds):
            row = index + 1
            label(panel, title, anchor="w", fg=MUTED).grid(row=row, column=0, sticky="w", pady=3)
            slider = tk.Scale(panel, variable=self.draft[index], from_=minimum, to=maximum,
                              resolution=5, orient="horizontal", showvalue=False, bg=PANEL,
                              troughcolor=SURFACE, foreground=MUTED, activebackground=ACCENT,
                              highlightthickness=0, borderwidth=0, sliderlength=15)
            slider.grid(row=row, column=1, sticky="ew", padx=8)
            display = tk.StringVar()
            def set_display(*_, slot=index, text_var=display, suffix=unit):
                text_var.set(f"{self.draft[slot].get()} {suffix}")
            self.draft[index].trace_add("write", set_display)
            set_display()
            label(panel, fg=TEXT, textvariable=display, width=8,
                  anchor="e").grid(row=row, column=2, sticky="e")
        self.apply_button = button(panel, "应用到开发板", self.apply_tuning, primary=True)
        self.apply_button.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        self.apply_button.configure(state="disabled")

    def _clear(self):
        self.stick.samples.clear()
        self.stick.markers.clear()
        self.stick.paused = None
        self.freeze_button.configure(text="冻结曲线")
        self.stick.hit_count = 0
        self.stick.previous_hit_ms = None
        self.stick.hit_interval_ms = None
        self.stick.filtered_count = 0
        self.stick.last_hit = "暂无击打"
        self.last_note.set("等候击打")
        self.last_note_detail.set("MIDI 通道 10")
        self.last_velocity = 0
        self.stick.last_miss = ""
        self.detector_text.set("等待六轴数据")
        for labels in (self.accel_value, self.gyro_value):
            for axis, widget in zip("XYZ", labels):
                widget.configure(text=f"{axis}  —")

    def toggle_link(self):
        try:
            devices = studio_devices()
            if not devices:
                self.action_text.set("没有找到鼓槌，请连接原生 USB 接口。")
                return
            saved = load_roles()
            ports, roles = assign_ports(devices, saved)
            if not ports:
                self.action_text.set("已连接设备与保存的左右槌不符，请检查 .board_roles.json。")
                return
            if roles != saved:
                save_roles(roles)
        except (OSError, ValueError) as exc:
            self.action_text.set(str(exc))
            return

        if self.demo:
            self.toggle_demo()
        for role, device in ports.items():
            stick = self.sticks[role]
            if stick.link is not None:
                continue
            fresh = Stick(role, link=StudioLink(device.port), connected_at=time.monotonic())
            self.sticks[role] = fresh
            if self.stick is stick:
                self.stick = fresh
        if self.stick.link is None:
            self.select_stick(next(iter(ports)))
        self._refresh_stick()
        self._show_links()

    def disconnect(self):
        for stick in self.sticks.values():
            if stick.link is not None:
                self._disconnect_stick(stick)

    def _disconnect_stick(self, stick, message=None):
        if self.capture and self.capture.stick in (None, STICK_NUMBERS[stick.role]):
            self.capture.invalidate(f"{ROLE_NAMES[stick.role]}在记录期间断开")
        if stick.link:
            stick.link.close()
            stick.link = None
        stick.status = None
        stick.aim = None
        stick.direction = None
        stick.pending_note = None
        stick.pose.enabled = False
        stick.pose.cancel_capture()
        if self.stick is stick:
            if self.camera_panel:
                self.stop_camera()
            self._refresh_stick()
        self._show_links()
        if message:
            notice = f"{ROLE_NAMES[stick.role]}：{message}"
            self.link_notices[stick.role] = notice
            self.action_text.set(notice)

    def _show_links(self):
        any_connected = False
        for role, stick in self.sticks.items():
            name = ROLE_NAMES[role]
            if stick.link:
                any_connected = True
                ready = stick.status is not None and bool(stick.status.chip)
                state = f"{stick.hit_count} 击" if ready else "待传感器" if stick.status else "连接中"
                text = f"{name} {stick.link.port} · {state}"
            else:
                text = f"{name} 未连接"
            focused = self.stick is stick
            self.role_buttons[role].configure(text=text, bg=SELECT_SURFACE if focused else SURFACE,
                                               fg=ACCENT if focused else TEXT)
        self.disconnect_button.configure(state="normal" if any_connected else "disabled")

    def select_stick(self, role):
        if self.demo:
            return
        stick = self.sticks[role]
        if stick is self.stick:
            return
        self.stick.draft = tuple(control.get() for control in self.draft)
        if self.camera_panel:
            self.stop_camera()
        self.stick = stick
        self.set_draft(stick.draft or (stick.status.tuning if stick.status else PRESETS["均衡"]))
        self._refresh_stick()
        self._show_links()

    def _refresh_stick(self):
        stick = self.stick
        self.voice_label.configure(text=f"{ROLE_NAMES[stick.role]} · 挥击鼓件")
        self.freeze_button.configure(text="继续滚动" if stick.paused else "冻结曲线")
        if not stick.samples:
            self.detector_text.set("等待六轴数据")
            for labels in (self.accel_value, self.gyro_value):
                for axis, widget in zip("XYZ", labels):
                    widget.configure(text=f"{axis}  —")
        if not stick.link or not stick.status:
            self.imu_text.set("六轴传感器 —")
            self.apply_button.configure(state="disabled")
            self.learn_button.configure(state="disabled")
            self.both_button.configure(state="disabled")
        else:
            self.imu_text.set(f"{ROLE_NAMES[stick.role]} · WHO_AM_I 0x{stick.status.chip:02X}"
                              if stick.status.chip else "开发板已连接，等待六轴传感器")
            self.apply_button.configure(state="normal")
        self.direction_text.set("方向  ·  双向")
        if stick.direction:
            self._set_direction(stick.direction)
        if stick.aim:
            self._set_aim(stick.aim)
        else:
            self.pose_text.set("连接开发板后，录入水平与抬高姿态。")
            self._set_selection(stick.selected)

    def toggle_demo(self):
        if not self.demo:
            self.disconnect()
            self.stick = Stick(self.stick.role)
            self.demo = True
            self._clear()
        else:
            self.demo = False
            self.stick = self.sticks[self.stick.role]
        self.start_demo_at = time.monotonic()
        self.demo_last_hit = 0
        self.demo_button.configure(text="退出演示" if self.demo else "演示模式")
        self._refresh_stick()
        if self.demo:
            self.imu_text.set("演示曲线  ·  点击鼓面可试听")
        self._show_links()

    def set_draft(self, values):
        for control, value in zip(self.draft, values):
            control.set(value)

    def apply_preset(self, name):
        if not self.stick.link or not self.stick.status:
            self.action_text.set("先接入并选中要调整的鼓槌。")
            return
        self.set_draft(PRESETS[name])
        self.apply_tuning()

    def apply_tuning(self):
        if not self.stick.link or self.stick.status is None:
            return
        values = [control.get() for control in self.draft]
        if values[1] > values[0]:
            self.action_text.set("制动降速需要小于等于起挥角速度。")
            return
        self.stick.link.send("C," + ",".join(map(str, values)))
        self.action_text.set("正在写入阈值，等待开发板确认。")

    def direction_command(self, command):
        if not self.stick.link or self.stick.status is None:
            return
        self.stick.link.send(command)
        if command == "L":
            self.action_text.set("请保持平时的握法，在 6 秒内示范一次下击。")

    def _set_direction(self, direction):
        self.learn_button.configure(state="normal")
        self.both_button.configure(state="normal")
        if direction.mode == 1:
            self.direction_text.set("方向  ·  学习中")
            self.action_text.set("请保持平时的握法，在 6 秒内示范一次下击。")
        elif direction.mode == 2:
            self.direction_text.set("方向  ·  只识别下击")
            self.action_text.set("下击方向已记住。保持相同握法，上扬回程不出音。")
        elif direction.mode == 3:
            self.direction_text.set("方向  ·  双向")
            self.action_text.set("没有学到完整下击。可选「灵敏」并应用，再示范一次。")
        else:
            self.direction_text.set("方向  ·  双向")

    def _set_selection(self, note):
        self.stick.selected = note
        active = self.camera_focus if self.camera_panel and self.camera_focus is not None else note
        if self.stick.aim and self.stick.aim.active:
            active = self.stick.aim.note
        tile = VISIBLE_PAD.get(active, active)
        self.pads.selected = tile
        name = BY_NOTE[active][1] if active in BY_NOTE else "鼓区外" if not active else f"音符 {active}"
        self.sound_text.configure(text=name)
        detail = "通道 10"
        if self.camera_panel:
            detail = "摄像头目标" if self.camera_focus is not None else "备用鼓件"
        if self.stick.aim and self.stick.aim.active:
            detail = "角度鼓区"
        self.sound_note.configure(text=f"MIDI {active}  ·  {detail}" if active else detail)
        for voice, key in self.key_buttons.items():
            key.configure(bg=SELECT_SURFACE if voice == tile else SURFACE,
                          fg=ACCENT if voice == tile else TEXT)
        if hasattr(self, "capture_button"):
            self._sync_pose_controls()

    def _sync_pose_controls(self):
        camera_mode = self.camera_panel is not None
        ready = not camera_mode and self.stick.link is not None and self.stick.status is not None and bool(self.stick.status.chip)
        aim_phase = self.stick.aim.phase if self.stick.aim else 0
        capturing = self.stick.pose.capturing is not None
        waiting = self.stick.pending_note is not None
        self.pads.calibrated = set(self.stick.pose.poses)
        if self.stick.aim is not None:
            capture_text = {2: "录入抬高姿态", 4: "校准正前方"}.get(aim_phase, "录入水平姿态")
            self.capture_button.configure(text=capture_text,
                                          state="normal" if ready and aim_phase in (0, 2, 4) else "disabled")
            self.clear_pose_button.configure(text="重校",
                                             state="normal" if ready and aim_phase else "disabled")
            self.pose_button.configure(text="角度鼓区", state="normal" if ready else "disabled",
                                       bg=ACCENT if aim_phase else SURFACE,
                                       fg=BG if aim_phase else TEXT)
        else:
            old_protocol = self.stick.status is not None and ready
            caption = "姿态选鼓" if old_protocol else "角度鼓区"
            self.capture_button.configure(text="录入当前鼓件姿态" if old_protocol else "录入水平姿态",
                                          state="normal" if old_protocol and not capturing and not waiting else "disabled")
            self.clear_pose_button.configure(text="删除姿态" if old_protocol else "重校",
                                             state="normal" if old_protocol and self.stick.selected in self.stick.pose.poses
                                             and not capturing and not waiting else "disabled")
            self.pose_button.configure(text=caption,
                                       state="normal" if old_protocol and len(self.stick.pose.poses) >= 2 else "disabled",
                                       bg=ACCENT if self.stick.pose.enabled else SURFACE,
                                       fg=BG if self.stick.pose.enabled else TEXT)
        if not ready or len(self.stick.pose.poses) < 2 or self.stick.aim is not None:
            self.stick.pose.enabled = False
        if hasattr(self, "learn_button") and self.stick.aim is not None:
            state = "disabled" if aim_phase or not self.stick.status or not self.stick.status.chip else "normal"
            for control in (self.learn_button, self.both_button):
                control.configure(state=state)
        fixed = not self.stick.pose.enabled and not camera_mode and not aim_phase
        self.fixed_button.configure(bg=ACCENT if fixed else SURFACE, fg=BG if fixed else TEXT)
        self.camera_button.configure(bg=ACCENT if camera_mode else SURFACE,
                                     fg=BG if camera_mode else TEXT)

    def set_pose_mode(self, enabled):
        if self.camera_panel:
            self.stop_camera()
        if self.stick.aim and self.stick.aim.phase and self.stick.link:
            self.stick.link.send("Q,0")
        self.stick.pose.cancel_capture()
        self.stick.pose.enabled = enabled
        self._sync_pose_controls()
        count = len(self.stick.pose.poses)
        if self.stick.status is None:
            self.pose_text.set("连接开发板后，录入水平与抬高姿态。")
        elif self.stick.aim is not None:
            self.pose_text.set("平举槌尖指向正前方，再录入水平姿态。")
        elif self.stick.pose.enabled:
            self.pose_text.set(f"已录入 {count} 件。换到准备角度并停稳，等鼓件高亮后下击。")
        elif count >= 2:
            self.pose_text.set(f"已录入 {count} 件，可开启姿态选鼓。")
        elif count == 1:
            self.pose_text.set("再录入一件鼓，即可开启姿态选鼓。")
        else:
            self.pose_text.set("给两个鼓件录入不同的握持角度，即可启用。")

    def select_angle_mode(self):
        if self.stick.aim is None:
            self.set_pose_mode(True)
        elif not self.stick.aim.phase:
            self.capture_recognition_pose()

    def capture_recognition_pose(self):
        if self.stick.aim is None:
            self.capture_pose()
        else:
            self.send_aim_command({0: 1, 2: 2, 4: 3}.get(self.stick.aim.phase))

    def reset_recognition_pose(self):
        if self.stick.aim is None:
            self.remove_pose()
        else:
            self.send_aim_command(1)

    def send_aim_command(self, command):
        if command is None or not self.stick.link or not self.stick.status or not self.stick.status.chip:
            return
        self.stick.pose.enabled = False
        self.stick.pose.cancel_capture()
        self.stick.link.send(f"Q,{command}")

    def _set_aim(self, aim):
        self.stick.aim = aim
        if aim.active:
            self.direction_text.set("方向  ·  按俯仰下击")
            text = (f"方位 {aim.azimuth_tenths / 10:.1f}° · 俯仰 {aim.pitch_tenths / 10:.1f}°"
                    "\n先朝向鼓区，再向下击打。")
            if aim.error:
                text = "正前方校准未完成。请平举停稳，再点「校准正前方」。"
        else:
            text = {
                0: "平举槌尖指向正前方，再录入水平姿态。",
                1: "录入水平姿态中。保持槌尖水平朝前，停稳。",
                2: "保持朝前，抬高约 60°。停稳后点「录入抬高姿态」。",
                3: "录入抬高姿态中。保持槌尖朝前，停稳。",
                5: "请平举槌尖朝正前方，停稳后自动重新对准。",
            }[aim.phase]
            if aim.error:
                text = ("抬高幅度不合适。朝前抬约 60° 后再录入。"
                        if aim.error == 2 else "录入超时。停稳后再试一次。")
            if not aim.phase and self.camera_panel:
                text = "按画面格子选鼓。找不到槌尖时用备用鼓件。"
        self.pose_text.set(text)
        self._set_selection(self.stick.selected)

    def toggle_camera(self):
        if self.camera_panel:
            self.stop_camera()
            return
        if self.camera and self.camera.thread.is_alive():
            self.action_text.set("正在释放摄像头，稍等片刻再打开。")
            return
        self.set_pose_mode(False)
        self.camera = Camera()
        self.camera_panel = CameraPanel(self.root, self.camera, self.camera_area,
                                        self.set_camera_area, self.stop_camera)
        self._sync_pose_controls()
        self.pose_text.set("按画面格子选鼓。找不到槌尖时用备用鼓件。")
        self.action_text.set("摄像头分区使用工作室的电脑音源。")
        self._set_selection(self.stick.selected)

    def set_camera_area(self, area):
        self.camera_area = area

    def stop_camera(self):
        if self.camera:
            self.camera.close()
        if self.camera_panel:
            panel = self.camera_panel
            self.camera_panel = None
            panel.close()
        self.camera_focus = None
        self._set_selection(self.stick.selected)
        self._sync_pose_controls()
        if self.stick.pose.poses:
            self.pose_text.set(f"已录入 {len(self.stick.pose.poses)} 件。")
        else:
            self.pose_text.set("给两个鼓件录入不同的握持角度，即可启用。")

    def capture_pose(self):
        if (not self.stick.link or not self.stick.status or not self.stick.status.chip or not self.stick.samples or
                time.monotonic() - self.stick.last_live_sample_at > .5 or self.stick.pending_note is not None):
            self.pose_text.set("等待开发板的实时六轴数据，再录入姿态。")
            return
        self.stick.pose.begin_capture(self.stick.selected, self.stick.samples[-1].ms)
        name = self.sound_text.cget("text")
        self.pose_text.set(f"录入{name}。把鼓槌摆到准备角度，停稳约 0.3 秒。")
        self._sync_pose_controls()

    def remove_pose(self):
        self.stick.pose.poses.pop(self.stick.selected, None)
        self.set_pose_mode(self.stick.pose.enabled)

    def _request_note(self, note):
        if self.stick.link and self.stick.status:
            if note == self.stick.pending_note or (self.stick.pending_note is None and note == self.stick.status.note):
                return
            self.stick.link.send(f"N,{note}")
            self.stick.pending_note = note
            self.stick.pending_note_deadline = time.monotonic() + 1.0
            self._sync_pose_controls()
        else:
            self._set_selection(note)

    def _update_pose(self, sample):
        result = self.stick.pose.update(sample)
        if result is None:
            return
        if result.action == "select":
            if self.stick.pending_note is None:
                self._request_note(result.note)
            return
        self._sync_pose_controls()
        name = BY_NOTE[result.note][1] if result.note in BY_NOTE else "这件鼓"
        if result.action == "saved":
            total = len(self.stick.pose.poses)
            self.pose_text.set(f"已录入{name}。共 {total} 件。"
                               + ("可以开启姿态选鼓。" if total >= 2 else "再录入另一件鼓。"))
        elif result.action == "too_close":
            self.pose_text.set(f"这个角度与{name}太接近。请改变倾角后再录入。")
        else:
            self.pose_text.set("录入超时。保持鼓槌静止，待回到等待挥击再试。")

    def choose(self, note):
        if self.stick.pose.capturing is not None or self.stick.pose.enabled:
            self.set_pose_mode(False)
        if not self.stick.aim or not self.stick.aim.phase:
            self._request_note(note)
        if self.stick.pending_note is not None:
            self.action_text.set("等待开发板确认鼓件。")
        self._hit(Hit(self.stick.samples[-1].ms if self.stick.samples else 0, note, 86, "P"))

    def keyboard(self, event):
        if isinstance(event.widget, (tk.Entry, tk.Scale, ttk.Entry, ttk.Combobox)):
            return
        if event.char in ("1", "2", "3", "4", "5", "6"):
            self.choose(DRUMS[int(event.char) - 1][0])

    def _hit(self, event, stick=None):
        stick = self.stick if stick is None else stick
        source = SOURCE_NAMES[event.source]
        if event.source == "G" and self.camera_panel and self.stick is stick:
            captured = event.received_at if event.received_at is not None else time.perf_counter()
            target = self.camera.target_at(captured, self.camera_area)
            if target is None:
                source = "未定位，备用"
            else:
                event = replace(event, note=target)
                source = "摄像头鼓区"
        self.pads.flash(VISIBLE_PAD.get(event.note, event.note), event.velocity)
        if event.source != "P":
            stick.markers.append(event)
        if event.source in ("G", "B"):
            source = f"{ROLE_NAMES[stick.role]} · {source}"
        if event.source == "G":
            stick.hit_count += 1
            if stick.previous_hit_ms is not None:
                stick.hit_interval_ms = event.ms - stick.previous_hit_ms
            stick.previous_hit_ms = event.ms
            stick.last_miss = ""
            self._show_links()
        name = BY_NOTE[event.note][1] if event.note in BY_NOTE else f"音符 {event.note}"
        if self.capture and event.source == "G":
            self.capture.record(STICK_NUMBERS[stick.role], event.aligned_ns, event.velocity, name)
        stick.last_hit = f"{source}  ·  {name}  ·  MIDI {event.note}  ·  力度 {event.velocity}"
        self.last_note.set(name)
        self.last_note_detail.set(f"{source}  ·  MIDI {event.note}  ·  力度 {event.velocity}")
        self.last_velocity = event.velocity
        if not self.muted.get() and event.source != "D":
            try:
                self.audio.play(event.note, event.velocity)
            except (RuntimeError, OSError) as exc:
                self.muted.set(True)
                self.action_text.set(f"低延迟音源不可用：{exc}")

    def _store_sample(self, stick, sample):
        if stick.samples and stick.status:
            previous = stick.samples[-1]
            last_hit = stick.markers[-1] if stick.markers else None
            hit_in_frame = (last_hit and last_hit.source == "G" and previous.ms <= last_hit.ms <= sample.ms)
            if previous.phase == 1 and sample.phase in (0, 2) and not hit_in_frame:
                if previous.brake < stick.status.brake:
                    stick.last_miss = f"上次未触发  制动峰值 {previous.brake} / {stick.status.brake} mg"
                elif previous.peak - previous.speed < stick.status.drop:
                    stick.last_miss = (f"上次未触发  降速 {previous.peak - previous.speed}"
                                       f" / {stick.status.drop} °/s")
                else:
                    stick.last_miss = "上次未触发  挥击窗口内未同时满足判定条件"
        stick.samples.append(sample)

    def _process_events(self):
        for stick in self.sticks.values():
            if stick.link is None:
                continue
            for _ in range(100):
                try:
                    event = stick.link.events.get_nowait()
                except Empty:
                    break
                self._process_stick_event(stick, event)
                if stick.link is None:
                    break
            if stick.link and not stick.status and time.monotonic() - stick.connected_at > 3:
                self._disconnect_stick(stick, "调试串口没有响应，请确认固件已启动。")

    def _process_stick_event(self, stick, event):
        focused = self.stick is stick
        if isinstance(event, Sample):
            stick.last_live_sample_at = time.monotonic()
            self._store_sample(stick, event)
            if focused and stick.status and stick.status.chip:
                self._update_pose(event)
        elif isinstance(event, Hit):
            self._hit(event, stick)
        elif isinstance(event, Direction):
            stick.direction = event
            if focused:
                self._set_direction(event)
        elif isinstance(event, AngleStatus):
            stick.aim = event
            if focused:
                self._set_aim(event)
        elif isinstance(event, Status):
            if event.protocol != 1:
                self._disconnect_stick(stick, "固件协议版本与工作室不兼容。")
                return
            old_tuning = stick.status.tuning if stick.status else None
            stick.status = event
            if old_tuning is not None and old_tuning != event.tuning:
                preset = next((name for name, values in PRESETS.items() if values == event.tuning), "自定义")
                self.action_text.set(f"{ROLE_NAMES[stick.role]}已应用「{preset}」")
            stick.selected = event.note
            if old_tuning != event.tuning:
                stick.draft = event.tuning
                if focused:
                    self.set_draft(stick.draft)
            if stick.pending_note == event.note:
                stick.pending_note = None
                if focused:
                    self.action_text.set(f"{ROLE_NAMES[stick.role]}鼓件已同步")
            if event.chip:
                notice = self.link_notices.pop(stick.role, None)
                if self.action_text.get() == notice:
                    remaining = next(reversed(self.link_notices.values()), None)
                    self.action_text.set(remaining or f"{ROLE_NAMES[stick.role]}已重新连接（{stick.link.port}）")
            else:
                stick.pose.cancel_capture()
            if focused:
                self._refresh_stick()
            self._show_links()
        elif event[0] == "disconnected":
            logging.getLogger(__name__).warning("%s %s: %s", ROLE_NAMES[stick.role], stick.link.port, event[1])
            self._disconnect_stick(stick, "串口连接异常。检查 USB 连接及串口占用后点「接入」。")
        elif event[0] == "board_error":
            stick.pending_note = None
            if focused:
                self._sync_pose_controls()
            self.action_text.set(f"{ROLE_NAMES[stick.role]}：{event[1]}")
        elif event[0] == "filtered":
            stick.filtered_count += 1

    def _demo_sample(self):
        elapsed = time.monotonic() - self.start_demo_at
        ms = int(elapsed * 1000)
        phase = elapsed % 1.65
        envelope = math.exp(-((phase - 0.64) / 0.15) ** 2)
        brake = math.exp(-((phase - 0.80) / 0.07) ** 2)
        scale = 0.75 + 0.25 * math.sin(elapsed / 3)
        gx = int(200 * envelope * scale)
        gy = int(-100 * envelope * math.sin(phase * 2))
        gz = int(64 * envelope)
        self.stick.samples.append(Sample(ms, int(670 * envelope), int(450 * brake),
                                   int(970 - 600 * envelope + 530 * brake), gx, gy, gz,
                                   int(math.hypot(gx, gy, gz)), int(520 * brake),
                                   int(230 * scale) if phase > .5 else 0,
                                   int(520 * brake), 1 if .48 < phase < .78 else 2 if .78 < phase < .91 else 0))
        beat = int(elapsed / 1.65)
        if phase > .78 and beat > self.demo_last_hit:
            self._hit(Hit(ms, self.stick.selected, 80, "D"))
            self.demo_last_hit = beat

    def freeze(self):
        if self.stick.paused is not None:
            self.stick.paused = None
            self.freeze_button.configure(text="冻结曲线")
        elif self.stick.samples:
            self.stick.paused = (tuple(self.stick.samples), tuple(self.stick.markers))
            self.freeze_button.configure(text="继续滚动")

    def export(self):
        if not self.stick.samples:
            self.action_text.set("连接设备并收到数据后即可导出。")
            return
        samples, markers = self.stick.paused or (tuple(self.stick.samples), tuple(self.stick.markers))
        filename = filedialog.asksaveasfilename(defaultextension=".csv",
                                                initialfile=f"air-drum-{self.stick.role}-capture.csv",
                                                filetypes=[("CSV", "*.csv")])
        if not filename:
            return
        try:
            with open(filename, "w", newline="", encoding="utf-8-sig") as file:
                writer = csv.writer(file)
                writer.writerow(("type", "time_ms", "ax_mg", "ay_mg", "az_mg", "gx_deg_s",
                                 "gy_deg_s", "gz_deg_s", "speed_deg_s", "dynamic_mg", "peak_deg_s",
                                 "brake_mg", "phase", "midi_note", "velocity", "source"))
                rows = [("sample", *astuple(sample), "", "", "") for sample in samples]
                rows.extend(("hit", event.ms, *([""] * 11), event.note, event.velocity, event.source)
                            for event in markers if samples[0].ms <= event.ms <= samples[-1].ms)
                writer.writerows(sorted(rows, key=lambda row: row[1]))
        except OSError as exc:
            self.action_text.set(f"CSV 写入失败：{exc}")
            return
        self.action_text.set(f"已导出 {len(samples)} 帧及其时间范围内的击打。")

    def _sync_state(self, now_ns):
        states = {}
        for role, stick in self.sticks.items():
            if not stick.link or not stick.status:
                states[role] = "未连接"
            elif not stick.status.chip:
                states[role] = "等待传感器"
            else:
                clock = stick.link.clock_estimate
                if clock is None or clock.expired(now_ns):
                    states[role] = "对时中" if stick.link.clock_supported else "等待固件对时响应"
                else:
                    states[role] = None
        return states

    def _update_acceptance(self):
        now_ns = time.perf_counter_ns()
        states = self._sync_state(now_ns)
        status = "  ·  ".join(f"{ROLE_NAMES[role]} {state or '已对时'}" for role, state in states.items())
        capture = self.capture
        pulse = False
        if not capture:
            mode = tuple(TEST_MODES)[self.test_mode.current()]
            if mode.startswith(("B2_", "B4_")) or mode == "B5":
                status = f"被测：{ROLE_NAMES[self.stick.role]} · 顶栏切换鼓槌  |  {status}"
        if capture:
            if any(state for role, state in states.items() if capture.stick in (None, STICK_NUMBERS[role])):
                capture.invalidate("记录期间被测鼓槌对时中断")
            elapsed_ms = (now_ns - capture.start_ns) // 1_000_000
            target = {1: "左槌", 2: "右槌", None: "双槌"}[capture.stick]
            count = (f"左 {capture.counts[1]} · 右 {capture.counts[2]}" if capture.stick is None
                     else f"{target}已录 {capture.counts[capture.stick]} 击")
            if capture.error:
                status = f"本轮作废：{capture.error}"
            elif elapsed_ms < 0:
                status = f"{target}准备 · {(-elapsed_ms + 999) // 1000} 秒后开始 · 等待提示再动"
            elif capture.mode.startswith("B2_") or capture.mode in B4_MODES or capture.mode == "B6":
                beat = min(capture.duration_ms // 1000, (elapsed_ms + 500) // 1000)
                pulse = beat > 0 and 0 <= elapsed_ms - (beat * 1000 - 500) < 300
                action = "合击" if capture.mode == "B6" else "下击"
                cue = action if pulse else "等拍"
                status = f"{cue} · {beat}/{capture.duration_ms // 1000} 拍  |  {count}"
                if capture.mode in B4_MODES and capture.rows:
                    status += f" · 最近力度 {capture.rows[-1].velocity}"
            elif capture.mode == "B3":
                seconds_left = max(0, (capture.duration_ms + 999 - elapsed_ms) // 1000)
                status = f"无敲击动作 · 剩余 {seconds_left} 秒 · {count}"
            elif capture.mode == "B5":
                status = f"{count} · 连续快敲后停止保存"
                if not capture.rows and capture.other_hits:
                    status = f"正在敲另一根槌！本轮只记录{target}，请换手或取消重选。"
                elif len(capture.rows) >= 2:
                    span = capture.rows[-1].time_ms - capture.rows[0].time_ms
                    if span > 0:
                        status = f"{count} · {(len(capture.rows)-1)*1000/span:.2f} 击/秒 · 目标 ≥ 4"
            else:
                status = f"记录中 · 左 {capture.counts[1]} 击 · 右 {capture.counts[2]} 击"
            # Leave time for the last USB event to reach the queue, then drain it before saving.
            if capture.end_ns is not None and now_ns >= capture.end_ns + 100_000_000:
                self._stop_recording()
        if self.acceptance_text.get() != status:
            self.acceptance_text.set(status)
            self.beat_label.configure(bg=ACCENT if pulse else PANEL, fg=BG if pulse else ACCENT)

    def toggle_recording(self):
        if self.capture:
            self._stop_recording()
            return
        mode = tuple(TEST_MODES)[self.test_mode.current()]
        single = mode.startswith(("B2_", "B4_")) or mode == "B5"
        now_ns = time.perf_counter_ns()
        states = self._sync_state(now_ns)
        if any(state for role, state in states.items() if not single or role == self.stick.role):
            self.action_text.set("等待被测鼓槌显示已对时，再开始记录。")
            return
        timed = test_duration_ms(mode) is not None
        start_ns = now_ns + 3_000_000_000 if timed else now_ns
        self.capture = AcceptanceCapture(start_ns, mode, STICK_NUMBERS[self.stick.role] if single else None)
        self.record_button.configure(text="取消本轮" if timed else "停止并保存")
        self.test_mode.configure(state="disabled")
        self.evaluate_button.configure(state="disabled")
        for control in self.quick_tuning.winfo_children():
            control.configure(state="disabled")
        if timed and mode != "B3":
            instruction = "每次亮起时敲一次，末拍后自动保存。"
        elif mode == "B3":
            instruction = "挥手、走动或放下鼓槌，持续 60 秒。"
        else:
            instruction = "完成后点「停止并保存」。"
        self.action_text.set(f"{TEST_MODES[mode]} · {instruction}")

    def _stop_recording(self):
        capture = self.capture
        if not capture:
            return
        self._process_events()
        now_ns = time.perf_counter_ns()
        if capture.end_ns is not None and now_ns < capture.end_ns:
            capture.invalidate("定时测试提前结束")
        if any(state for role, state in self._sync_state(now_ns).items()
               if capture.stick in (None, STICK_NUMBERS[role])):
            capture.invalidate("停止记录时被测鼓槌对时未就绪")
        self.capture = None
        self.record_button.configure(text="开始记录")
        self.test_mode.configure(state="readonly")
        self.evaluate_button.configure(state="normal")
        for control in self.quick_tuning.winfo_children():
            control.configure(state="normal")
        if capture.error:
            self.action_text.set(f"本轮作废，未生成验收日志。{capture.error}")
            return
        if capture.mode == "B5" and len(capture.rows) < 2:
            self.action_text.set(f"滚奏只收到 {len(capture.rows)} 击。请在顶栏选对鼓槌后重测，本轮未保存。")
            return
        path = ACCEPTANCE_DIR / f"HIT_{datetime.now():%Y%m%d_%H%M%S_%f}.log"
        try:
            capture.save(path)
        except (OSError, ValueError) as exc:
            self.action_text.set(f"保存验收日志失败：{exc}")
            return
        self.action_text.set(f"已保存 {len(capture.rows)} 条击打  ·  {path.parent.name}/{path.name}")
        if capture.mode in B4_MODES:
            if len(capture.rows) != 10:
                self.action_text.set(f"本档实录 {len(capture.rows)} 击，已保存。请按十拍重新录制本档。")
            elif capture.mode != B4_MODES[-1]:
                next_mode = B4_MODES[B4_MODES.index(capture.mode) + 1]
                self.test_mode.current(tuple(TEST_MODES).index(next_mode))
                self.action_text.set(f"已保存本档 10 击。保持同一根槌，点「开始记录」继续{TEST_MODES[next_mode]}。")

    def evaluate_tests(self):
        if self.capture:
            return
        try:
            report = "\n".join(evaluate_directory(ACCEPTANCE_DIR))
            ACCEPTANCE_DIR.mkdir(parents=True, exist_ok=True)
            path = ACCEPTANCE_DIR / f"B2-B6_{datetime.now():%Y%m%d_%H%M%S_%f}.txt"
            path.write_text(report + "\n", encoding="utf-8")
        except (OSError, ValueError) as exc:
            self.action_text.set(f"无法评估 B2–B6：{exc}")
            return
        window = tk.Toplevel(self.root)
        window.title("B2–B6 验收结果")
        window.transient(self.root)
        window.configure(bg=PANEL)
        label(window, report, anchor="w", justify="left", wraplength=690).pack(fill="both", expand=True, padx=18, pady=14)
        label(window, f"已保存到 {path.parent.name}/{path.name}", fg=MUTED, anchor="w", size=9).pack(fill="x", padx=18, pady=(0, 12))

    def poll_input(self):
        self._process_events()
        self.root.after(4, self.poll_input)

    def tick(self):
        now = time.monotonic()
        self._update_acceptance()
        if self.stick.pending_note is not None and now > self.stick.pending_note_deadline:
            self.stick.pending_note = None
            self._sync_pose_controls()
            self.action_text.set("未收到鼓件确认。请检查 USB 连接后重试。")
        if self.stick.pose.capturing is not None and now - self.stick.last_live_sample_at > 1.0:
            self.stick.pose.cancel_capture()
            self._sync_pose_controls()
            self.pose_text.set("六轴数据中断。重新连接后再录入。")
        if self.demo:
            self._demo_sample()
        if self.camera_panel:
            target = self.camera.latest_target(self.camera_area)
            if target != self.camera_focus:
                self.camera_focus = target
                self._set_selection(self.stick.selected)
        samples, markers = self.stick.paused or (tuple(self.stick.samples), tuple(self.stick.markers))
        if self.view == "kit":
            self.pads.render()
            width, height = self.meter.winfo_width(), self.meter.winfo_height()
            meter_key = (width, height, self.last_velocity)
            if self.meter_key != meter_key and width > 40:
                self.meter_key = meter_key
                self.meter.delete("all")
                segments = 18
                step = width / segments
                active = round(segments * self.last_velocity / 127)
                for i in range(segments):
                    color = SURFACE if i >= active else "#f5b77d" if i >= 13 else "#bb794e"
                    self.meter.create_rectangle(i * step, 2, (i + 1) * step - 3, height - 2,
                                                fill=color, outline="")
        else:
            self.accel.render(samples, markers)
            self.gyro.render(samples, markers)
            if self.audio.error:
                self.audio_text.set(self.audio.error)
            elif self.audio.handle:
                delay = f"{self.audio.last_mix_wait_ms:.1f} ms" if self.audio.rendered_hits else "—"
                status = (f"  ·  断流 {self.audio.underruns} 次"
                          if self.audio.backend == "WASAPI" else "")
                self.audio_text.set(f"{self.audio.backend}  ·  已混音 {self.audio.rendered_hits} 个鼓点"
                                    f"{status}\n最近一次等待混音  {delay}")
        if samples and self.view == "debug":
            s = samples[-1]
            for axis, widget, value in zip("XYZ", self.accel_value, (s.ax, s.ay, s.az)):
                widget.configure(text=f"{axis}  {value / 1000:+.2f}")
            for axis, widget, value in zip("XYZ", self.gyro_value, (s.gx, s.gy, s.gz)):
                widget.configure(text=f"{axis}  {value:+d}")
            line = (f"峰值 {s.peak} °/s  ·  制动峰值 {s.brake} mg"
                    if s.phase or not self.stick.last_miss else self.stick.last_miss)
            interval = f"{self.stick.hit_interval_ms} ms" if self.stick.hit_interval_ms is not None else "—"
            self.detector_text.set(f"{PHASES.get(s.phase, '—')}  ·  转速 {s.speed} °/s"
                                   f"  ·  动态加速度 {s.dynamic} mg\n{line}"
                                   f"\n最近两击间隔  {interval}")
        counts = f"击打 {self.stick.hit_count}"
        if self.stick.filtered_count:
            counts += f" · 回程过滤 {self.stick.filtered_count}"
        self.events.configure(text=f"{self.stick.last_hit}  |  {counts}")
        self.root.after(40, self.tick)

    def close(self):
        self._stop_recording()
        self.disconnect()
        self.audio.close()
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true", help="show simulated sensor data")
    parser.add_argument("--mute", action="store_true", help="start muted")
    parser.add_argument("--connect", action="store_true", help="connect to the board on startup")
    args = parser.parse_args()
    root = tk.Tk()
    studio = Studio(root, demo=args.demo, muted=args.mute)
    if args.connect and not args.demo:
        root.after(150, studio.toggle_link)
    root.mainloop()


if __name__ == "__main__":
    main()
