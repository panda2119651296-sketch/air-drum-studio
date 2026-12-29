"""Interactive acoustic kit and pad surfaces for the Windows studio."""

import math
from pathlib import Path
import sys
import time
import tkinter as tk

from drum_kit import BY_NOTE, DRUMS


STAGE = "#151418"
GOLD = "#ffbe80"
IVORY = "#faf2e5"
STEEL = "#aea7a0"
FONT = "Microsoft YaHei UI"
MONO = "Consolas"
STAGE_ART = Path(__file__).resolve().parent.parent / "assets" / "acoustic-stage.png"

# Scene coordinates. Cymbals are above the shells, and the snare
# sits nearest to the player at the bottom of the kit.
ACOUSTIC = {
    49: (240, 119, 120, 68),
    46: (668, 119, 116, 66),
    42: (160, 296, 107, 63),
    36: (450, 241, 149, 85),
    45: (740, 318, 116, 79),
    38: (440, 431, 136, 81),
}

# Centers and radii, in pixels of the 1536 × 1024 stage asset.
PHOTO_TARGETS = {
    49: (354, 178, 218, 118),
    46: (1154, 160, 192, 92),
    42: (257, 496, 151, 85),
    36: (750, 386, 277, 149),
    45: (1246, 515, 180, 104),
    38: (719, 747, 214, 120),
}


def mix(a, b, amount):
    channels = [round(int(a[i:i + 2], 16) * (1 - amount) + int(b[i:i + 2], 16) * amount)
                for i in (1, 3, 5)]
    return "#{:02x}{:02x}{:02x}".format(*channels)


class DrumSurface(tk.Canvas):
    def __init__(self, parent, choose):
        super().__init__(parent, bg=STAGE, highlightthickness=0, takefocus=True,
                         width=720, height=470)
        self.choose = choose
        self.layout = "acoustic"
        self.selected = 38
        self.calibrated = set()
        self.hover = None
        self.flares = {}
        self.targets = {}
        self.scene_key = None
        self.overlay_key = None
        self.art_checked = False
        self.stage_art = None
        self.stage_photo = None
        self.using_photo = False
        self.bind("<Button-1>", self.clicked)
        self.bind("<Motion>", self.moved)
        self.bind("<Leave>", self.left)
        self.bind("<Configure>", lambda _: self.render())

    def set_layout(self, layout):
        self.layout = layout
        self.hover = None
        self.configure(cursor="")
        self.render()

    def note_at(self, x, y):
        for note, (cx, cy, rx, ry) in reversed(self.targets.items()):
            dx, dy = (x - cx) / rx, (y - cy) / ry
            if (dx * dx + dy * dy <= 1.06 if self.layout == "acoustic"
                    else abs(dx) <= 1 and abs(dy) <= 1):
                return note
        return None

    def clicked(self, event):
        note = self.note_at(event.x, event.y)
        if note is not None:
            self.focus_set()
            self.choose(note)

    def moved(self, event):
        note = self.note_at(event.x, event.y)
        if note != self.hover:
            self.hover = note
            self.configure(cursor="hand2" if note is not None else "")
            self.render()

    def left(self, _):
        self.hover = None
        self.configure(cursor="")
        self.render()

    def flash(self, note, velocity):
        self.flares[note] = (time.monotonic(), velocity)

    def render(self):
        width, height = self.winfo_width(), self.winfo_height()
        if width < 100 or height < 100:
            return
        key = width, height, self.layout
        if key != self.scene_key:
            self.scene_key = key
            self.overlay_key = None
            self.delete("all")
            if self.layout == "acoustic":
                self.draw_acoustic(width, height)
            else:
                self.draw_pads(width, height)

        now = time.monotonic()
        self.flares = {note: entry for note, entry in self.flares.items() if now - entry[0] < .38}
        key = self.selected, self.hover, tuple(sorted(self.calibrated))
        if self.flares or key != self.overlay_key:
            self.overlay_key = None if self.flares else key
            self.delete("feedback")
            self.draw_feedback(now)

    def draw_acoustic(self, width, height):
        self.using_photo = self.draw_photo_stage(width, height)
        if self.using_photo:
            return
        scale = min(width / 910, (height - 10) / 535)
        dx, dy = (width - 910 * scale) / 2, (height - 535 * scale) / 2
        self.targets = {note: (dx + x * scale, dy + y * scale, rx * scale, ry * scale)
                        for note, (x, y, rx, ry) in ACOUSTIC.items()}

        # A softly lit stage and restrained floorboards under the kit.
        for band in range(30):
            y0, y1 = height * band / 30, height * (band + 1) / 30 + 1
            colour = mix("#1a1a20", "#30251f", (band / 30) ** 1.6)
            self.create_rectangle(0, y0, width, y1, fill=colour, outline="")
        for step in range(1, 7):
            y = height * (0.37 + step * 0.086)
            self.create_line(0, y, width, y, fill="#3a2e27")
        for x in range(-3, 5):
            self.create_line(width / 2 + 19 * x, height * .32,
                             width / 2 + width * .25 * x, height,
                             fill="#362a24")
        self.create_oval(dx + 71 * scale, dy + 235 * scale, dx + 855 * scale, dy + 531 * scale,
                         fill="#231d1c", outline="#392b25", width=max(1, int(2 * scale)))
        for note, coords in self.targets.items():
            if note in (42, 46, 49, 45):
                self._stand(*coords, scale)
        for note, coords in self.targets.items():
            if note in (42, 46, 49):
                self._cymbal(note, *coords, scale)
            else:
                self._shell(note, *coords, scale)
            if note == 36:
                x, y, _, ry = coords
                self.create_polygon(x - 12 * scale, y + ry + 24 * scale,
                                    x + 13 * scale, y + ry + 24 * scale,
                                    x + 19 * scale, y + ry + 52 * scale,
                                    x - 19 * scale, y + ry + 52 * scale,
                                    fill="#3f4247", outline="#77746d")

    def draw_photo_stage(self, width, height):
        if not self.art_checked:
            self.art_checked = True
            # Pillow is only needed for the image-backed stage. The built-in
            # drawing remains usable if this workspace is copied without it.
            local = Path(__file__).with_name("_ui_deps")
            if local.is_dir() and str(local) not in sys.path:
                sys.path.insert(0, str(local))
            try:
                from PIL import Image, ImageTk

                with Image.open(STAGE_ART) as image:
                    self.stage_art = image.convert("RGB")
                self._resample = Image.Resampling.LANCZOS
                self._photo_image = ImageTk.PhotoImage
            except (ImportError, OSError):
                return False
        if self.stage_art is None:
            return False

        src_w, src_h = self.stage_art.size
        scale = min(width / src_w, height / src_h)
        stage_w, stage_h = round(src_w * scale), round(src_h * scale)
        dx, dy = (width - stage_w) / 2, (height - stage_h) / 2
        self.stage_photo = self._photo_image(
            self.stage_art.resize((stage_w, stage_h), self._resample), master=self)
        self.create_image(dx, dy, image=self.stage_photo, anchor="nw")
        sx, sy = stage_w / 1536, stage_h / 1024
        self.targets = {note: (dx + x * sx, dy + y * sy, rx * sx, ry * sy)
                        for note, (x, y, rx, ry) in PHOTO_TARGETS.items()}
        return True

    def _stand(self, x, y, rx, ry, scale):
        base_y = y + ry + 61 * scale
        self.create_oval(x - .57 * rx, base_y - 9 * scale, x + .57 * rx, base_y + 12 * scale,
                         fill="#181719", outline="")
        for dx, dy in ((-.56, .16), (.57, .12), (.08, .24)):
            tip = x + dx * rx, base_y + dy * ry
            self.create_line(x, base_y - 10 * scale, *tip, fill="#7b7978", width=3 * scale)
            self.create_line(tip[0] - 5 * scale, tip[1], tip[0] + 5 * scale, tip[1],
                             fill="#1a191b", width=5 * scale)
        self.create_line(x + 2 * scale, y + 4 * scale, x + 2 * scale, base_y,
                         fill="#141414", width=6 * scale)
        self.create_line(x, y, x, base_y, fill=STEEL, width=3 * scale)

    def _cymbal(self, note, x, y, rx, ry, scale):
        depth = (8 if note == 42 else 4) * scale
        palette = ("#90602d", "#ceb47a", "#c29a57", "#d6aa67", "#aa773a")
        self.create_oval(x - rx, y - ry + depth, x + rx, y + ry + depth,
                         fill="#755129", outline="#4f341c", width=2 * scale)
        self.create_oval(x - rx, y - ry, x + rx, y + ry, fill=palette[2],
                         outline=palette[0], width=3 * scale)
        for fraction in (.96, .87, .79, .70, .60, .50, .40, .30):
            colour = palette[1] if round(fraction * 10) % 2 else palette[3]
            self.create_oval(x - rx * fraction, y - ry * fraction,
                             x + rx * fraction, y + ry * fraction, outline=colour,
                             width=max(1, scale))
        # Very shallow radial marks catch the light on the brass.
        for index in range(36):
            angle = index * math.tau / 36
            cx, cy = math.cos(angle) * rx, math.sin(angle) * ry
            colour = "#dbb881" if 5 < index < 22 else "#b48949"
            self.create_line(x + cx * .78, y + cy * .78, x + cx * .93, y + cy * .93,
                             fill=colour)
        self.create_oval(x - rx * .245, y - ry * .25, x + rx * .245, y + ry * .25,
                         fill=palette[3], outline=palette[4], width=2 * scale)
        self.create_oval(x - 6 * scale, y - 4 * scale, x + 6 * scale, y + 4 * scale,
                         fill="#5e543f", outline="#ede0b4", width=scale)
        self._inscription(note, x, y + ry * .44, "#372515", scale)

    def _shell(self, note, x, y, rx, ry, scale):
        depth = {36: 47, 45: 42, 38: 27}[note] * scale
        shell = {36: "#553233", 45: "#69352d", 38: "#665c52"}[note]
        self.create_oval(x - rx * .98, y - ry * .65 + depth, x + rx, y + ry + depth + 7 * scale,
                         fill="#1a1416", outline="")
        self.create_oval(x - rx, y - ry + depth, x + rx, y + ry + depth,
                         fill=shell, outline="#261d1d", width=2 * scale)
        self.create_rectangle(x - rx, y - depth * .04, x + rx, y + depth,
                              fill=shell, outline="")
        for index in range(-3, 4):
            ratio = index * .26
            lx = x + rx * ratio
            front = y + ry * math.sqrt(1 - ratio * ratio)
            self.create_line(lx, front - 3 * scale, lx, front + depth - 6 * scale,
                             fill="#c2b7a6", width=max(1, 3 * scale))
            self.create_line(lx - 3 * scale, front + depth - 7 * scale,
                             lx + 3 * scale, front + depth - 7 * scale,
                             fill="#3c3938", width=max(1, 4 * scale))
        self.create_oval(x - rx, y - ry, x + rx, y + ry, fill="#85817c",
                         outline="#302b29", width=2 * scale)
        self.create_oval(x - rx * .958, y - ry * .943, x + rx * .958, y + ry * .943,
                         fill="#c3b9a7", outline="#eee2c8", width=2 * scale)
        for fraction, skin in ((.906, "#dfd0b5"), (.83, "#e6d8bc"),
                               (.68, "#e9dcc1"), (.49, "#ece0c7")):
            self.create_oval(x - rx * fraction, y - ry * fraction,
                             x + rx * fraction, y + ry * fraction, fill=skin, outline="")
        self.create_oval(x - rx * .86, y - ry * .86, x + rx * .86, y + ry * .86,
                         outline="#c7b89b", width=scale)
        self._inscription(note, x, y + 1 * scale, "#3a3128", scale)

    def _inscription(self, note, x, y, dark, scale):
        _, name, english, _ = BY_NOTE[note]
        self.create_text(x, y - 6 * scale, text=name, fill=dark,
                         font=(FONT, max(9, int(14 * scale)), "bold"))
        self.create_text(x, y + 14 * scale, text=english, fill=dark,
                         font=(MONO, max(7, int(9 * scale))))

    def draw_pads(self, width, height):
        gap = 15
        cell_w = (width - gap * 4) / 3
        cell_h = (height - gap * 3) / 2
        self.targets = {}
        for index, (note, name, english, color) in enumerate(DRUMS):
            x = gap + (index % 3) * (cell_w + gap)
            y = gap + (index // 3) * (cell_h + gap)
            self.targets[note] = (x + cell_w / 2, y + cell_h / 2, cell_w / 2, cell_h / 2)
            self.create_rectangle(x + 2, y + 4, x + cell_w + 2, y + cell_h + 4,
                                  fill="#0d0c11", outline="")
            self.create_rectangle(x, y, x + cell_w, y + cell_h,
                                  fill="#202126", outline="#4a454b")
            for strip in range(22):
                t = strip / 21
                top = y + 3 + strip * (cell_h - 8) / 22
                self.create_rectangle(x + 3, top, x + cell_w - 3,
                                      top + (cell_h - 8) / 22 + 1,
                                      fill=mix("#35343a", "#1d1d23", t), outline="")
            self.create_line(x + 4, y + 3, x + cell_w - 4, y + 3, fill="#5b555d")
            for gy in range(int(y + 47), int(y + cell_h - 65), 12):
                for gx in range(int(x + 24), int(x + cell_w - 24), 12):
                    self.create_line(gx, gy, gx + 1, gy, fill="#46434a")
            self.create_rectangle(x + 18, y + 18, x + 45, y + 22,
                                  outline="", fill=color)
            self.create_text(x + 18, y + cell_h - 38, text=name, fill=IVORY, anchor="w",
                             font=(FONT, 15, "bold"))
            self.create_text(x + 18, y + cell_h - 15, text=english, fill="#b8b6b6", anchor="w",
                             font=(MONO, 9))
            self.create_text(x + cell_w - 18, y + 20, text=f"{index + 1}", fill="#908f96",
                             font=(MONO, 13), anchor="e")

    def draw_feedback(self, now):
        oval = self.layout == "acoustic"
        ring = self.create_oval if oval else self.create_rectangle
        for note, (x, y, rx, ry) in self.targets.items():
            selected = note == self.selected
            hovered = note == self.hover
            bounds = x - rx + 2, y - ry + 2, x + rx - 2, y + ry - 2
            if selected:
                ring(x - rx - 3, y - ry - 3, x + rx + 3, y + ry + 3,
                     outline="#885639", width=2, tags="feedback")
            if selected or hovered:
                ring(*bounds, outline=GOLD if selected else IVORY, width=2, tags="feedback")
            if note in self.calibrated:
                bx, by = (x + rx * .70, y - ry * .67) if oval else (x + rx - 17, y + ry - 15)
                self.create_oval(bx - 4, by - 4, bx + 4, by + 4, fill="#95d7a4",
                                 outline="#283a2b", tags="feedback")
            if note in self.flares:
                started, velocity = self.flares[note]
                phase = min(1, (now - started) / .38)
                growth = (4 + phase * 20) if oval else (-3 - phase * 8)
                ring(x - rx - growth, y - ry - growth, x + rx + growth, y + ry + growth,
                     outline=mix(GOLD, STAGE, phase * .86), width=2 + int(4 * velocity / 127 * (1 - phase)),
                     tags="feedback")
                inset = 9 + phase * 9
                ring(x - rx + inset, y - ry + inset, x + rx - inset, y + ry - inset,
                     outline=mix(IVORY, STAGE, min(.9, .25 + phase)), width=2, tags="feedback")
            if oval and self.using_photo:
                self.draw_drum_label(note, x, y + ry * .56, selected or hovered)

    def draw_drum_label(self, note, x, y, active):
        _, name, _, _ = BY_NOTE[note]
        key_number = next(i for i, drum in enumerate(DRUMS, start=1) if drum[0] == note)
        width = 38 + len(name) * 13
        depth = 11
        left, right = x - width / 2, x + width / 2
        tone = "#33251f" if active else "#242025"
        outline = "#cd945f" if active else "#6d6158"
        self.create_rectangle(left, y - depth, right, y + depth, fill=tone, outline=outline,
                              tags="feedback")
        self.create_text(left + 12, y, text=f"{key_number}", fill=GOLD if active else "#bab0a5",
                         font=(MONO, 10, "bold"), tags="feedback")
        self.create_line(left + 23, y - 6, left + 23, y + 6, fill=outline, tags="feedback")
        self.create_text(left + 30, y, text=name, anchor="w",
                         fill=IVORY, font=(FONT, 10, "bold"), tags="feedback")
