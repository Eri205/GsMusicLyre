"""
gui/floating_overlay.py
Obsidian Liquid Glass & Neon Cyan In-Game Floating HUD for Genshin Impact and Sky COTL.
Matches the main GsMusicLyre Pro Studio design system (#0A0E16 obsidian glass, #00F2FE neon cyan,
Windows 11 DWM hardware-rounded corners, custom anti-aliased Canvas pill controls, vector icons,
and fluid neon cyan scrubber — zero legacy pink theme, zero Win95 boxy controls).
"""

import ctypes
import tkinter as tk
from typing import Optional, Callable, List, Tuple

# ====================================================================
# OBSIDIAN LIQUID GLASS & NEON CYAN PALETTE (MATCHES STUDIO UI)
# ====================================================================
COLOR_OVERLAY_BG = "#0A0E16"      # Deep Obsidian Glass
COLOR_HEADER_BG = "#0F1522"       # Frosted Top Chrome
COLOR_SURFACE = "#141D2E"         # Glass Pill Idle Fill
COLOR_SURFACE_HOVER = "#1C2940"   # Glass Pill Hover Fill
COLOR_BORDER = "#22324A"          # Subtle Specular Border
COLOR_BORDER_HOVER = "#345278"

COLOR_CYAN = "#00F2FE"            # Signature Neon Cyan
COLOR_CYAN_BRIGHT = "#6FF9FF"
COLOR_CYAN_DIM = "#0E2A38"        # Tinted Cyan Glass Pill
COLOR_CYAN_BORDER = "#1A5268"
COLOR_CYAN_DARK_TEXT = "#002429"  # High-contrast dark text on Neon Cyan Hero Button

COLOR_STOP_BG = "#26131D"         # Ruby Glass Stop Pill
COLOR_STOP_HOVER = "#381A29"
COLOR_STOP_BORDER = "#54233A"
COLOR_STOP_FG = "#FDA4AF"

COLOR_HUMAN_ACTIVE_BG = "#29200D" # Warm Amber Gold Pill
COLOR_HUMAN_ACTIVE_HOVER = "#382C12"
COLOR_HUMAN_ACTIVE_BORDER = "#634B18"
COLOR_HUMAN_ACTIVE_FG = "#FBBF24"

COLOR_TEXT_MAIN = "#E8F2FA"
COLOR_TEXT_SUB = "#9BCBFF"
COLOR_TEXT_MUTED = "#7D91A8"

FONT_TITLE = ("Segoe UI Semibold", 9)
FONT_SONG = ("Segoe UI Semibold", 10)
FONT_BTN = ("Segoe UI Semibold", 9)
FONT_SMALL = ("Segoe UI Semibold", 8)
FONT_TIME = ("Consolas", 9, "bold")

EXPANDED_WIDTH = 398
EXPANDED_HEIGHT = 164
COMPACT_WIDTH = 376
COMPACT_HEIGHT = 50
POPUP_WIDTH = 398
POPUP_HEIGHT = 232


def _draw_rounded_rect(canvas: tk.Canvas, x1: float, y1: float, x2: float, y2: float, r: float, **kwargs) -> int:
    """Draw a smooth rounded rectangle polygon on a Tkinter Canvas."""
    r = max(1.0, min(r, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    pts = [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, splinesteps=16, **kwargs)


class _GlassPillBtn(tk.Canvas):
    """
    Modern rounded glass capsule button with crisp vector geometric icons,
    1px specular border, smooth hover state, and .configure()/.cget() compatibility.
    """
    def __init__(
        self,
        parent,
        text: str = "",
        command: Optional[Callable[[], None]] = None,
        width: int = 34,
        height: int = 28,
        radius: int = 8,
        bg: str = COLOR_SURFACE,
        hover_bg: str = COLOR_SURFACE_HOVER,
        fg: str = COLOR_TEXT_MAIN,
        border: str = COLOR_BORDER,
        hover_border: str = COLOR_BORDER_HOVER,
        parent_bg: str = COLOR_OVERLAY_BG,
        font=FONT_BTN,
        icon: Optional[str] = None,
        expand_x: bool = False,
    ):
        super().__init__(
            parent,
            width=width,
            height=height,
            bg=parent_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._text = text
        self._command = command
        self._px_w = width
        self._px_h = height
        self._radius = radius
        self._bg = bg
        self._hover_bg = hover_bg
        self._fg = fg
        self._border = border
        self._hover_border = hover_border
        self._font = font
        self._icon = icon
        self._expand_x = expand_x
        self._hovered = False
        self._pressed = False

        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Configure>", self._on_resize)
        self._redraw()

    def _on_resize(self, event):
        if event.width > 4 and (event.width != self._px_w or event.height != self._px_h):
            self._px_w = event.width
            self._px_h = event.height
            self._redraw()

    def _on_enter(self, _e):
        if not self._hovered:
            self._hovered = True
            self._redraw()

    def _on_leave(self, _e):
        if self._hovered or self._pressed:
            self._hovered = False
            self._pressed = False
            self._redraw()

    def _on_press(self, _e):
        self._pressed = True
        self._redraw()

    def _on_release(self, e):
        was_pressed = self._pressed
        self._pressed = False
        self._redraw()
        if was_pressed and self._command and 0 <= e.x <= self._px_w and 0 <= e.y <= self._px_h:
            self._command()

    def cget(self, key: str):
        if key == "text":
            return self._text
        if key == "bg":
            return self._bg
        if key == "fg":
            return self._fg
        return super().cget(key)

    def configure(self, cnf=None, **kw):
        if isinstance(cnf, dict):
            kw.update(cnf)
        dirty = False
        for attr_key, attr_name in (
            ("text", "_text"),
            ("bg", "_bg"),
            ("hover_bg", "_hover_bg"),
            ("fg", "_fg"),
            ("border", "_border"),
            ("hover_border", "_hover_border"),
            ("icon", "_icon"),
        ):
            if attr_key in kw:
                new_val = kw.pop(attr_key)
                if getattr(self, attr_name) != new_val:
                    setattr(self, attr_name, new_val)
                    dirty = True
        if "parent_bg" in kw:
            super().configure(bg=kw.pop("parent_bg"))
        if kw:
            super().configure(**kw)
        if dirty:
            self._redraw()

    config = configure

    def _draw_vector_icon(self, cx: float, cy: float, color: str):
        ic = self._icon
        if ic == "play":
            self.create_polygon(
                cx - 3.5, cy - 4.8,
                cx - 3.5, cy + 4.8,
                cx + 5.0, cy,
                fill=color, outline=color
            )
        elif ic == "pause":
            self.create_rectangle(cx - 4.2, cy - 4.5, cx - 1.4, cy + 4.5, fill=color, outline="")
            self.create_rectangle(cx + 1.4, cy - 4.5, cx + 4.2, cy + 4.5, fill=color, outline="")
        elif ic == "stop":
            self.create_rectangle(cx - 4.0, cy - 4.0, cx + 4.0, cy + 4.0, fill=color, outline="")
        elif ic == "prev":
            self.create_rectangle(cx - 5.0, cy - 4.5, cx - 3.3, cy + 4.5, fill=color, outline="")
            self.create_polygon(cx + 4.5, cy - 4.5, cx + 4.5, cy + 4.5, cx - 2.5, cy, fill=color, outline=color)
        elif ic == "next":
            self.create_polygon(cx - 4.5, cy - 4.5, cx - 4.5, cy + 4.5, cx + 2.5, cy, fill=color, outline=color)
            self.create_rectangle(cx + 3.3, cy - 4.5, cx + 5.0, cy + 4.5, fill=color, outline="")
        elif ic == "playlist":
            for dy in (-3.4, 0.0, 3.4):
                self.create_oval(cx - 5.8, cy + dy - 0.9, cx - 4.1, cy + dy + 0.9, fill=color, outline="")
                self.create_line(cx - 2.2, cy + dy, cx + 5.8, cy + dy, fill=color, width=1.6)
        elif ic == "pin":
            # Crisp pushpin silhouette
            self.create_line(cx - 3.2, cy - 4.5, cx + 3.2, cy - 4.5, fill=color, width=1.7)
            self.create_polygon(
                cx - 2.2, cy - 4.0,
                cx + 2.2, cy - 4.0,
                cx + 3.6, cy + 0.6,
                cx - 3.6, cy + 0.6,
                fill=color, outline=""
            )
            self.create_line(cx, cy + 0.8, cx, cy + 5.0, fill=color, width=1.6)
        elif ic == "min":
            self.create_line(cx - 4.5, cy, cx + 4.5, cy, fill=color, width=1.8)
        elif ic == "expand":
            self.create_rectangle(cx - 4.2, cy - 3.6, cx + 4.2, cy + 3.6, outline=color, width=1.5)
        elif ic == "close":
            self.create_line(cx - 3.8, cy - 3.8, cx + 3.8, cy + 3.8, fill=color, width=1.7)
            self.create_line(cx + 3.8, cy - 3.8, cx - 3.8, cy + 3.8, fill=color, width=1.7)

    def _redraw(self):
        self.delete("all")
        w, h = max(12, self._px_w), max(12, self._px_h)
        fill = self._hover_bg if self._hovered else self._bg
        rim = self._hover_border if self._hovered else self._border
        pad = 1.5 if self._pressed else 1.0

        _draw_rounded_rect(self, pad, pad, w - pad, h - pad, self._radius, fill=fill, outline=rim, width=1)

        cx, cy = w / 2.0, h / 2.0
        if self._icon and self._text:
            # Strip leading emoji/symbol prefix from text if vector icon is active so layout is super clean
            display_txt = self._text
            for pref in ("▶ ", "⏸ ", "⏹ "):
                if display_txt.startswith(pref):
                    display_txt = display_txt[len(pref):]
                    break
            txt_id = self.create_text(0, cy, text=display_txt, fill=self._fg, font=self._font, anchor="w")
            bbox = self.bbox(txt_id)
            actual_text_w = (bbox[2] - bbox[0]) if bbox else (len(display_txt) * 6.0)
            icon_w = 11.0
            gap = 5.5
            total_w = icon_w + gap + actual_text_w
            start_x = cx - total_w / 2.0
            self._draw_vector_icon(start_x + icon_w / 2.0, cy, self._fg)
            self.coords(txt_id, start_x + icon_w + gap, cy)
        elif self._icon:
            self._draw_vector_icon(cx, cy, self._fg)
        elif self._text:
            self.create_text(cx, cy, text=self._text, fill=self._fg, font=self._font, anchor="center")


class _NeonScrubber(tk.Canvas):
    """
    Fluid Neon Cyan glass scrubber replacing legacy Win95 tk.Scale.
    Provides drop-in .get(), .set(val), and .configure(to=...) API.
    """
    def __init__(self, parent, command: Optional[Callable[[float], None]] = None, parent_bg: str = COLOR_OVERLAY_BG):
        super().__init__(
            parent,
            height=18,
            bg=parent_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._min_val = 0.0
        self._max_val = 100.0
        self._val = 0.0
        self._command = command
        self._hovered = False
        self._dragging = False
        self._px_w = 240
        self._px_h = 18
        self._last_drawn_x: float = -999.0
        self._last_drawn_hover: bool = False
        self._last_drawn_drag: bool = False
        self._has_canvas_items: bool = False

        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<ButtonPress-1>", self._on_click_or_drag)
        self.bind("<B1-Motion>", self._on_click_or_drag)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Configure>", self._on_resize)
        self._redraw()

    def delete(self, *args):
        if "all" in args:
            self._has_canvas_items = False
        return super().delete(*args)

    def _calc_fill_x(self, val: Optional[float] = None) -> float:
        v = self._val if val is None else val
        w = max(24, self._px_w)
        pad = 7.0
        span = max(0.1, self._max_val - self._min_val)
        ratio = max(0.0, min(1.0, (v - self._min_val) / span))
        return pad + ratio * (w - pad * 2.0)

    def _set_hover(self, state: bool):
        new_state = bool(state)
        if self._hovered == new_state:
            return
        self._hovered = new_state
        self._redraw()

    def _on_resize(self, event):
        if event.width > 10 and (event.width != self._px_w or event.height != self._px_h):
            self._px_w = event.width
            self._px_h = event.height
            self._redraw()

    def _x_to_val(self, x: float) -> float:
        pad = 7.0
        usable = max(1.0, self._px_w - pad * 2.0)
        ratio = max(0.0, min(1.0, (x - pad) / usable))
        return self._min_val + ratio * (self._max_val - self._min_val)

    def _on_click_or_drag(self, event):
        self._dragging = True
        self._val = self._x_to_val(event.x)
        self._redraw()
        if self._command:
            self._command(self._val)

    def _on_release(self, _event):
        if self._dragging:
            self._dragging = False
            self._redraw()

    def get(self) -> float:
        return self._val

    def set(self, val: float):
        if self._dragging:
            return
        clamped = max(self._min_val, min(self._max_val, float(val or 0.0)))
        self._val = clamped
        new_fill_x = self._calc_fill_x(clamped)
        state_changed = (
            self._hovered != self._last_drawn_hover
            or self._dragging != self._last_drawn_drag
        )
        if (
            self._has_canvas_items
            and not state_changed
            and self._last_drawn_x >= 0.0
            and abs(new_fill_x - self._last_drawn_x) < 0.45
        ):
            return
        self._last_drawn_x = new_fill_x
        self._last_drawn_hover = self._hovered
        self._last_drawn_drag = self._dragging
        self._has_canvas_items = True
        self._redraw()

    def configure(self, cnf=None, **kw):
        if isinstance(cnf, dict):
            kw.update(cnf)
        if "to" in kw:
            new_max = max(0.1, float(kw.pop("to")))
            if abs(new_max - self._max_val) > 1e-6:
                self._max_val = new_max
                self._val = min(self._val, self._max_val)
                self._redraw()
        if kw:
            super().configure(**kw)

    config = configure

    def _redraw(self):
        self.delete("all")
        w, h = max(24, self._px_w), max(12, self._px_h)
        cy = h / 2.0
        pad = 7.0
        track_h = 6.0
        y1, y2 = cy - track_h / 2.0, cy + track_h / 2.0

        # Outer dark glass track capsule
        _draw_rounded_rect(self, pad, y1, w - pad, y2, 3.0, fill="#141F31", outline="#23344E", width=1)

        fill_x = self._calc_fill_x(self._val)
        self._last_drawn_x = fill_x
        self._last_drawn_hover = self._hovered
        self._last_drawn_drag = self._dragging

        # Glowing Neon Cyan progress bar
        if fill_x > pad + 2.0:
            _draw_rounded_rect(self, pad, y1, fill_x, y2, 3.0, fill=COLOR_CYAN, outline="")
            self.create_line(pad + 2, cy - 1, max(pad + 3, fill_x - 2), cy - 1, fill="#B8FDFF", width=1)

        # Glowing circular scrubber thumb
        active = self._hovered or self._dragging
        r = 5.5 if active else 4.2
        if active:
            self.create_oval(fill_x - r - 2.5, cy - r - 2.5, fill_x + r + 2.5, cy + r + 2.5, fill="#0D3C47", outline="")
        self.create_oval(fill_x - r, cy - r, fill_x + r, cy + r, fill="#FFFFFF", outline=COLOR_CYAN, width=2.0)
        self._has_canvas_items = True


class FloatingOverlay(tk.Toplevel):
    def __init__(
        self,
        master,
        player_worker,
        on_next_song: Optional[Callable[[], None]] = None,
        on_prev_song: Optional[Callable[[], None]] = None,
        on_speed_change: Optional[Callable[[float], None]] = None,
        on_select_song: Optional[Callable[[str], None]] = None,
        on_toggle_humanize: Optional[Callable[[bool], None]] = None,
        on_state_persist: Optional[Callable[[dict], None]] = None,
        initial_state: Optional[dict] = None,
    ):
        super().__init__(master)

        self.player_worker = player_worker
        self.on_next_song = on_next_song
        self.on_prev_song = on_prev_song
        self.on_speed_change = on_speed_change
        self.on_select_song = on_select_song
        self.on_toggle_humanize = on_toggle_humanize
        self.on_state_persist = on_state_persist

        state = initial_state if isinstance(initial_state, dict) else {}
        sw = max(160, self.winfo_screenwidth())
        sh = max(80, self.winfo_screenheight())

        try:
            init_x = int(state.get("x", 100)) if state.get("x") is not None else 100
        except (TypeError, ValueError):
            init_x = 100
        try:
            init_y = int(state.get("y", 100)) if state.get("y") is not None else 100
        except (TypeError, ValueError):
            init_y = 100
        init_x = max(0, min(init_x, max(0, sw - 140)))
        init_y = max(0, min(init_y, max(0, sh - 60)))

        try:
            init_opacity = float(state.get("opacity", 0.94)) if state.get("opacity") is not None else 0.94
        except (TypeError, ValueError):
            init_opacity = 0.94
        self.current_opacity = max(0.40, min(1.0, init_opacity))

        init_compact = bool(state.get("compact", False))
        default_humanize = getattr(player_worker, "humanize_enabled", False)
        self.humanize_enabled: bool = (
            bool(state.get("humanize")) if "humanize" in state else bool(default_humanize)
        )

        # Window setup: Obsidian Glass with outer specular border & Win11 DWM rounded corners
        self.title("GsMusicLyre Studio HUD")
        init_w, init_h = (
            (COMPACT_WIDTH, COMPACT_HEIGHT) if init_compact else (EXPANDED_WIDTH, EXPANDED_HEIGHT)
        )
        self.geometry(f"{init_w}x{init_h}+{init_x}+{init_y}")
        self.resizable(False, False)
        self.attributes("-topmost", True)
        self.configure(bg="#193347")  # 1px outer icy-cyan glass border fallback for Win10
        self.overrideredirect(True)

        self._inner_shell = tk.Frame(self, bg=COLOR_OVERLAY_BG, bd=0, highlightthickness=0)
        self._inner_shell.pack(fill="both", expand=True, padx=1, pady=1)

        # Top 2px Neon Cyan Chromatic Specular Line (signature Studio look)
        self._glow_bar = tk.Canvas(self._inner_shell, height=2, bg=COLOR_HEADER_BG, highlightthickness=0, bd=0)
        self._glow_bar.pack(fill="x", side="top")
        self._glow_bar.bind("<Configure>", self._draw_top_glow_line)

        self._apply_win32_glass_chrome(self)

        # State tracking & memoization
        self._drag_data = {"x": 0, "y": 0}
        self.is_compact = False
        self.is_topmost = True
        self.attributes("-alpha", self.current_opacity)
        self.current_speed = 1.0
        self.speed_presets = (0.5, 0.75, 1.0, 1.25, 1.5, 2.0)

        self._songs_list: List[Tuple[str, str]] = []
        self._current_song_raw_title: str = ""
        self._current_song_id: Optional[str] = None
        self._song_popup: Optional[tk.Toplevel] = None
        self._song_listbox: Optional[tk.Listbox] = None

        self._last_time_text = ""
        self._last_time_pair: Tuple[int, int] = (-1, -1)
        self._last_state_str = ""
        self._last_speed_text = ""
        self._last_humanize: Optional[bool] = None
        self._updating_slider = False

        # Build UI panes
        self._build_header()
        self._build_compact_frame()
        self._build_body()

        if init_compact:
            self._apply_compact_layout(True, persist=False)

        self.update_humanize(self.humanize_enabled)
        self.bind("<Escape>", self._on_escape_popup)

        # Dragging bindings
        for w in (self.header_frame, self.title_label, self._status_dot, self.compact_frame, self.lbl_compact_title):
            self._bind_drag(w)

    def _draw_top_glow_line(self, event=None):
        w = event.width if event else EXPANDED_WIDTH
        self._glow_bar.delete("all")
        self._glow_bar.create_line(0, 0, w, 0, fill="#112233", width=2)
        self._glow_bar.create_line(int(w * 0.08), 0, int(w * 0.92), 0, fill="#088EA0", width=2)
        self._glow_bar.create_line(int(w * 0.22), 0, int(w * 0.78), 0, fill=COLOR_CYAN, width=2)

    def _apply_win32_glass_chrome(self, window: tk.Toplevel):
        """Apply WS_EX_NOACTIVATE (never steals Genshin focus) + Windows 11 DWM rounded corners & glass border."""
        try:
            window.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(window.winfo_id()) or window.winfo_id()
            style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)  # GWL_EXSTYLE
            ctypes.windll.user32.SetWindowLongW(hwnd, -20, style | 0x08000000)  # WS_EX_NOACTIVATE

            # Windows 11 DWM Rounded Corners (DWMWA_WINDOW_CORNER_PREFERENCE = 33, DWMWCP_ROUND = 2)
            dwmapi = ctypes.windll.dwmapi
            corner_pref = ctypes.c_int(2)
            dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(corner_pref), ctypes.sizeof(corner_pref))

            # Subtle icy-cyan glass border color (DWMWA_BORDER_COLOR = 34, COLORREF 0x00BBGGRR -> #1E3A4C)
            border_color = ctypes.c_int(0x004C3A1E)
            dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(border_color), ctypes.sizeof(border_color))
        except Exception:
            pass

    def _restore_game_focus(self):
        try:
            from core.player_worker import restore_game_focus
            restore_game_focus()
        except Exception:
            pass

    def _persist_state(self):
        if not self.on_state_persist:
            return
        try:
            self.on_state_persist({
                "x": self.winfo_x(),
                "y": self.winfo_y(),
                "opacity": self.current_opacity,
                "compact": self.is_compact,
            })
        except Exception:
            pass

    def _bind_drag(self, widget):
        widget.bind("<Button-1>", self._start_drag)
        widget.bind("<B1-Motion>", self._do_drag)
        widget.bind("<ButtonRelease-1>", self._end_drag)

    def _start_drag(self, event):
        self._drag_data["x"] = event.x_root - self.winfo_x()
        self._drag_data["y"] = event.y_root - self.winfo_y()

    def _do_drag(self, event):
        new_x = event.x_root - self._drag_data["x"]
        new_y = event.y_root - self._drag_data["y"]
        self.geometry(f"+{new_x}+{new_y}")
        if self._is_song_popup_visible():
            self._position_song_popup()

    def _end_drag(self, _event):
        self._persist_state()
        if self._is_song_popup_visible():
            self._position_song_popup()

    def _build_header(self):
        """Sleek 30px Obsidian Glass Titlebar matching Studio header."""
        self.header_frame = tk.Frame(self._inner_shell, bg=COLOR_HEADER_BG, height=30)
        self.header_frame.pack(fill="x", side="top")
        self.header_frame.pack_propagate(False)

        left_box = tk.Frame(self.header_frame, bg=COLOR_HEADER_BG)
        left_box.pack(side="left", padx=(10, 4))
        self._bind_drag(left_box)

        self._status_dot = tk.Canvas(left_box, width=10, height=10, bg=COLOR_HEADER_BG, highlightthickness=0, bd=0)
        self._status_dot.create_oval(1, 1, 9, 9, fill=COLOR_CYAN, outline="#084C54")
        self._status_dot.pack(side="left", padx=(0, 6))

        self.title_label = tk.Label(
            left_box,
            text="GsMusicLyre Studio",
            font=FONT_TITLE,
            fg=COLOR_TEXT_MAIN,
            bg=COLOR_HEADER_BG,
        )
        self.title_label.pack(side="left")

        hud_tag = tk.Label(
            left_box,
            text="HUD",
            font=("Consolas", 8, "bold"),
            fg=COLOR_CYAN,
            bg="#0D2836",
            padx=4,
            pady=0,
        )
        hud_tag.pack(side="left", padx=(5, 0))
        self._bind_drag(hud_tag)

        actions_box = tk.Frame(self.header_frame, bg=COLOR_HEADER_BG)
        actions_box.pack(side="right", padx=(4, 6))

        self.btn_pin = _GlassPillBtn(
            actions_box, icon="pin", command=self._toggle_pin,
            width=24, height=22, radius=6,
            bg=COLOR_CYAN_DIM, hover_bg="#143A4E", fg=COLOR_CYAN,
            border=COLOR_CYAN_BORDER, hover_border=COLOR_CYAN, parent_bg=COLOR_HEADER_BG
        )
        self.btn_pin.pack(side="left", padx=2)

        self.btn_trans = _GlassPillBtn(
            actions_box, text=f"{int(round(self.current_opacity * 100))}%", command=self._cycle_opacity,
            width=38, height=22, radius=6, font=FONT_SMALL,
            bg=COLOR_SURFACE, hover_bg=COLOR_SURFACE_HOVER, fg=COLOR_TEXT_SUB,
            border=COLOR_BORDER, hover_border=COLOR_CYAN_BORDER, parent_bg=COLOR_HEADER_BG
        )
        self.btn_trans.pack(side="left", padx=2)

        self.btn_compact = _GlassPillBtn(
            actions_box, icon="min", command=self.toggle_compact,
            width=24, height=22, radius=6,
            bg=COLOR_SURFACE, hover_bg=COLOR_SURFACE_HOVER, fg=COLOR_TEXT_MUTED,
            border=COLOR_BORDER, hover_border=COLOR_BORDER_HOVER, parent_bg=COLOR_HEADER_BG
        )
        self.btn_compact.pack(side="left", padx=2)

        btn_close = _GlassPillBtn(
            actions_box, icon="close", command=self.hide_overlay,
            width=24, height=22, radius=6,
            bg=COLOR_STOP_BG, hover_bg=COLOR_STOP_HOVER, fg=COLOR_STOP_FG,
            border=COLOR_STOP_BORDER, hover_border="#FB7185", parent_bg=COLOR_HEADER_BG
        )
        btn_close.pack(side="left", padx=(2, 0))

        # Subtle 1px divider under header
        self._hdr_divider = tk.Frame(self._inner_shell, bg="#182436", height=1)
        self._hdr_divider.pack(fill="x", side="top")

    def _build_compact_frame(self):
        """Compact Pill layout: 376x46 sleek mini floating capsule."""
        self.compact_frame = tk.Frame(self._inner_shell, bg=COLOR_OVERLAY_BG, height=COMPACT_HEIGHT - 4)

        self.btn_compact_play = _GlassPillBtn(
            self.compact_frame, icon="play", command=self._on_play,
            width=32, height=30, radius=9,
            bg=COLOR_CYAN, hover_bg=COLOR_CYAN_BRIGHT, fg=COLOR_CYAN_DARK_TEXT,
            border="#A5FCFF", hover_border="#FFFFFF", parent_bg=COLOR_OVERLAY_BG
        )
        self.btn_compact_play.pack(side="left", padx=(8, 7), pady=6)

        right_box = tk.Frame(self.compact_frame, bg=COLOR_OVERLAY_BG)
        right_box.pack(side="right", padx=(4, 7))

        self.btn_compact_humanize = _GlassPillBtn(
            right_box, text="🎭", command=self._on_toggle_humanize_click,
            width=26, height=26, radius=7, font=FONT_SMALL,
            bg=COLOR_SURFACE, hover_bg=COLOR_SURFACE_HOVER, fg=COLOR_TEXT_MUTED,
            border=COLOR_BORDER, hover_border=COLOR_BORDER_HOVER, parent_bg=COLOR_OVERLAY_BG
        )
        self.btn_compact_humanize.pack(side="left", padx=2)

        self.btn_compact_songs = _GlassPillBtn(
            right_box, icon="playlist", command=self._toggle_song_popup,
            width=28, height=26, radius=7,
            bg=COLOR_CYAN_DIM, hover_bg="#143A4E", fg=COLOR_CYAN,
            border=COLOR_CYAN_BORDER, hover_border=COLOR_CYAN, parent_bg=COLOR_OVERLAY_BG
        )
        self.btn_compact_songs.pack(side="left", padx=2)

        self.btn_compact_next = _GlassPillBtn(
            right_box, icon="next", command=self._on_next,
            width=26, height=26, radius=7,
            bg=COLOR_SURFACE, hover_bg=COLOR_SURFACE_HOVER, fg=COLOR_TEXT_MAIN,
            border=COLOR_BORDER, hover_border=COLOR_CYAN_BORDER, parent_bg=COLOR_OVERLAY_BG
        )
        self.btn_compact_next.pack(side="left", padx=2)

        self.btn_compact_expand = _GlassPillBtn(
            right_box, icon="expand", command=self.toggle_compact,
            width=26, height=26, radius=7,
            bg=COLOR_SURFACE, hover_bg=COLOR_SURFACE_HOVER, fg=COLOR_TEXT_SUB,
            border=COLOR_BORDER, hover_border=COLOR_CYAN_BORDER, parent_bg=COLOR_OVERLAY_BG
        )
        self.btn_compact_expand.pack(side="left", padx=2)

        self.btn_compact_close = _GlassPillBtn(
            right_box, icon="close", command=self.hide_overlay,
            width=24, height=26, radius=7,
            bg=COLOR_STOP_BG, hover_bg=COLOR_STOP_HOVER, fg=COLOR_STOP_FG,
            border=COLOR_STOP_BORDER, hover_border="#FB7185", parent_bg=COLOR_OVERLAY_BG
        )
        self.btn_compact_close.pack(side="left", padx=(2, 0))

        center_box = tk.Frame(self.compact_frame, bg=COLOR_OVERLAY_BG)
        center_box.pack(side="left", fill="both", expand=True, pady=4)
        self._bind_drag(center_box)

        self.lbl_compact_title = tk.Label(
            center_box,
            text="🎵 Chưa chọn bài",
            font=FONT_BTN,
            fg=COLOR_TEXT_MAIN,
            bg=COLOR_OVERLAY_BG,
            anchor="w",
        )
        self.lbl_compact_title.pack(fill="x")

        self.lbl_compact_time = tk.Label(
            center_box,
            text="00:00 / 00:00",
            font=("Consolas", 8),
            fg=COLOR_CYAN,
            bg=COLOR_OVERLAY_BG,
            anchor="w",
        )
        self.lbl_compact_time.pack(fill="x")
        self._bind_drag(self.lbl_compact_time)

    def _build_body(self):
        """Expanded Obsidian Studio Dock with Neon Cyan scrubber, rounded pills, and zero dead space."""
        self.body_frame = tk.Frame(self._inner_shell, bg=COLOR_OVERLAY_BG)
        self.body_frame.pack(fill="both", expand=True, padx=11, pady=(7, 7))

        # 1. Song Title + Playlist Picker Pill
        song_row = tk.Frame(self.body_frame, bg=COLOR_OVERLAY_BG)
        song_row.pack(fill="x", pady=(0, 4))

        self.btn_song_picker = _GlassPillBtn(
            song_row, text="Đổi bài", icon="playlist", command=self._toggle_song_popup,
            width=76, height=24, radius=7, font=FONT_SMALL,
            bg=COLOR_CYAN_DIM, hover_bg="#143A4E", fg=COLOR_CYAN,
            border=COLOR_CYAN_BORDER, hover_border=COLOR_CYAN, parent_bg=COLOR_OVERLAY_BG
        )
        self.btn_song_picker.pack(side="right", padx=(6, 0))

        self.lbl_song_title = tk.Label(
            song_row,
            text="🎵 No Song Loaded",
            font=FONT_SONG,
            fg=COLOR_TEXT_MAIN,
            bg=COLOR_OVERLAY_BG,
            anchor="w",
        )
        self.lbl_song_title.pack(side="left", fill="x", expand=True)

        # 2. Fluid Neon Cyan Scrubber + Monospace Timer
        time_box = tk.Frame(self.body_frame, bg=COLOR_OVERLAY_BG)
        time_box.pack(fill="x", pady=(1, 6))

        self.lbl_time = tk.Label(
            time_box,
            text="00:00 / 00:00",
            font=FONT_TIME,
            fg=COLOR_TEXT_SUB,
            bg=COLOR_OVERLAY_BG,
        )
        self.lbl_time.pack(side="right", padx=(8, 0))

        self.slider = _NeonScrubber(time_box, command=self._on_seek, parent_bg=COLOR_OVERLAY_BG)
        self.slider.pack(side="left", fill="x", expand=True)

        # 3. Rounded Glass Transport Pills (Prev | Hero Neon Cyan Play | Ruby Stop | Next)
        ctrl_row = tk.Frame(self.body_frame, bg=COLOR_OVERLAY_BG)
        ctrl_row.pack(fill="x", pady=(0, 7))

        self.btn_prev = _GlassPillBtn(
            ctrl_row, icon="prev", command=self._on_prev,
            width=36, height=30, radius=8,
            bg=COLOR_SURFACE, hover_bg=COLOR_SURFACE_HOVER, fg=COLOR_TEXT_MAIN,
            border=COLOR_BORDER, hover_border=COLOR_CYAN_BORDER, parent_bg=COLOR_OVERLAY_BG
        )
        self.btn_prev.pack(side="left", padx=(0, 6))

        self.btn_play = _GlassPillBtn(
            ctrl_row, text="▶ Phát nhạc", icon="play", command=self._on_play,
            width=180, height=30, radius=9,
            bg=COLOR_CYAN, hover_bg=COLOR_CYAN_BRIGHT, fg=COLOR_CYAN_DARK_TEXT,
            border="#A5FCFF", hover_border="#FFFFFF", parent_bg=COLOR_OVERLAY_BG,
            expand_x=True
        )
        self.btn_play.pack(side="left", fill="x", expand=True, padx=(0, 6))

        self.btn_stop = _GlassPillBtn(
            ctrl_row, text="⏹ Dừng", icon="stop", command=self._on_stop,
            width=74, height=30, radius=8,
            bg=COLOR_STOP_BG, hover_bg=COLOR_STOP_HOVER, fg=COLOR_STOP_FG,
            border=COLOR_STOP_BORDER, hover_border="#FB7185", parent_bg=COLOR_OVERLAY_BG
        )
        self.btn_stop.pack(side="left", padx=(0, 6))

        self.btn_next = _GlassPillBtn(
            ctrl_row, icon="next", command=self._on_next,
            width=36, height=30, radius=8,
            bg=COLOR_SURFACE, hover_bg=COLOR_SURFACE_HOVER, fg=COLOR_TEXT_MAIN,
            border=COLOR_BORDER, hover_border=COLOR_CYAN_BORDER, parent_bg=COLOR_OVERLAY_BG
        )
        self.btn_next.pack(side="left")

        # 4. Bottom Status & Quick Action Badges
        badge_row = tk.Frame(self.body_frame, bg=COLOR_OVERLAY_BG)
        badge_row.pack(fill="x")

        self.btn_speed_badge = _GlassPillBtn(
            badge_row, text="1.00x", command=self._cycle_speed,
            width=50, height=22, radius=6, font=("Consolas", 8, "bold"),
            bg=COLOR_CYAN_DIM, hover_bg="#143A4E", fg=COLOR_CYAN,
            border=COLOR_CYAN_BORDER, hover_border=COLOR_CYAN, parent_bg=COLOR_OVERLAY_BG
        )
        self.btn_speed_badge.pack(side="right")

        self.btn_humanize_badge = _GlassPillBtn(
            badge_row, text="🎭 Human: Tắt", command=self._on_toggle_humanize_click,
            width=96, height=22, radius=6, font=FONT_SMALL,
            bg=COLOR_SURFACE, hover_bg=COLOR_SURFACE_HOVER, fg=COLOR_TEXT_MUTED,
            border=COLOR_BORDER, hover_border=COLOR_BORDER_HOVER, parent_bg=COLOR_OVERLAY_BG
        )
        self.btn_humanize_badge.pack(side="right", padx=(6, 5))

        play_k = getattr(self.player_worker, "hotkey_play", "1")
        stop_k = getattr(self.player_worker, "hotkey_stop", "2")
        self.lbl_hotkeys = tk.Label(
            badge_row,
            text=f"[{play_k}] Phát · [{stop_k}] Dừng · [ / ] Tốc độ",
            font=("Consolas", 8),
            fg=COLOR_TEXT_MUTED,
            bg=COLOR_OVERLAY_BG,
            anchor="w",
        )
        self.lbl_hotkeys.pack(side="left", fill="x", expand=True)

    def sync_full_state(
        self,
        song_title: str,
        duration_sec: float,
        current_sec: float,
        state_str: str,
        speed_val: float,
        hotkey_play: str = "1",
        hotkey_stop: str = "2",
        humanize_enabled: Optional[bool] = None,
        songs: Optional[list] = None,
    ):
        self.update_song_info(song_title, duration_sec, speed_val)
        self.update_progress(current_sec, duration_sec)
        self.update_state(state_str)
        self.update_hotkey_label(hotkey_play, hotkey_stop)
        if humanize_enabled is not None:
            self.update_humanize(bool(humanize_enabled))
        if songs is not None:
            self.update_song_list(songs)

    def update_song_list(self, songs: list):
        normalized = []
        for item in (songs or []):
            if isinstance(item, dict):
                song_id = str(item.get("id", ""))
                title = str(item.get("title", song_id))
            elif isinstance(item, (tuple, list)) and len(item) >= 2:
                song_id = str(item[0])
                title = str(item[1])
            elif isinstance(item, (tuple, list)) and len(item) == 1:
                song_id = str(item[0])
                title = song_id
            else:
                song_id = str(item)
                title = str(item)
            normalized.append((song_id, title))
        self._songs_list = normalized
        if self._song_listbox is not None and self._song_listbox.winfo_exists():
            self._populate_song_listbox()

    def update_humanize(self, enabled: bool):
        enabled_bool = bool(enabled)
        self.humanize_enabled = enabled_bool
        if self._last_humanize is enabled_bool:
            return
        self._last_humanize = enabled_bool
        if enabled_bool:
            self.btn_humanize_badge.configure(
                text="🎭 Human: Bật",
                bg=COLOR_HUMAN_ACTIVE_BG,
                hover_bg=COLOR_HUMAN_ACTIVE_HOVER,
                fg=COLOR_HUMAN_ACTIVE_FG,
                border=COLOR_HUMAN_ACTIVE_BORDER,
                hover_border=COLOR_HUMAN_ACTIVE_FG,
            )
            self.btn_compact_humanize.configure(
                bg=COLOR_HUMAN_ACTIVE_BG,
                hover_bg=COLOR_HUMAN_ACTIVE_HOVER,
                fg=COLOR_HUMAN_ACTIVE_FG,
                border=COLOR_HUMAN_ACTIVE_BORDER,
                hover_border=COLOR_HUMAN_ACTIVE_FG,
            )
        else:
            self.btn_humanize_badge.configure(
                text="🎭 Human: Tắt",
                bg=COLOR_SURFACE,
                hover_bg=COLOR_SURFACE_HOVER,
                fg=COLOR_TEXT_MUTED,
                border=COLOR_BORDER,
                hover_border=COLOR_BORDER_HOVER,
            )
            self.btn_compact_humanize.configure(
                bg=COLOR_SURFACE,
                hover_bg=COLOR_SURFACE_HOVER,
                fg=COLOR_TEXT_MUTED,
                border=COLOR_BORDER,
                hover_border=COLOR_BORDER_HOVER,
            )

    def _on_toggle_humanize_click(self):
        new_val = not self.humanize_enabled
        self.update_humanize(new_val)
        if self.on_toggle_humanize:
            try:
                self.on_toggle_humanize(new_val)
            except Exception:
                pass
        self._restore_game_focus()

    def _ensure_song_popup(self):
        if self._song_popup is not None and self._song_popup.winfo_exists():
            return
        popup = tk.Toplevel(self)
        popup.overrideredirect(True)
        popup.attributes("-topmost", self.is_topmost)
        popup.attributes("-alpha", self.current_opacity)
        popup.configure(bg="#1E3A4C")
        self._apply_win32_glass_chrome(popup)

        container = tk.Frame(popup, bg=COLOR_OVERLAY_BG, bd=0)
        container.pack(fill="both", expand=True, padx=1, pady=1)

        hdr = tk.Frame(container, bg=COLOR_HEADER_BG, height=26)
        hdr.pack(fill="x", side="top")
        hdr.pack_propagate(False)
        tk.Label(
            hdr,
            text="DANH SÁCH BÀI HÁT (BẤM ĐỂ PHÁT NGAY)",
            font=("Segoe UI Semibold", 8),
            fg=COLOR_CYAN,
            bg=COLOR_HEADER_BG,
        ).pack(side="left", padx=10)

        btn_popup_close = _GlassPillBtn(
            hdr, icon="close", command=self._on_escape_popup,
            width=20, height=18, radius=5,
            bg=COLOR_SURFACE, hover_bg=COLOR_STOP_HOVER, fg=COLOR_TEXT_MUTED,
            border=COLOR_BORDER, hover_border="#FB7185", parent_bg=COLOR_HEADER_BG
        )
        btn_popup_close.pack(side="right", padx=(4, 6))

        list_wrap = tk.Frame(container, bg=COLOR_OVERLAY_BG)
        list_wrap.pack(fill="both", expand=True, padx=2, pady=2)

        scrollbar = tk.Scrollbar(
            list_wrap,
            orient="vertical",
            bg=COLOR_HEADER_BG,
            troughcolor=COLOR_OVERLAY_BG,
            activebackground=COLOR_CYAN,
            highlightthickness=0,
            bd=0,
            width=10,
        )
        scrollbar.pack(side="right", fill="y")

        listbox = tk.Listbox(
            list_wrap,
            bg=COLOR_OVERLAY_BG,
            fg=COLOR_TEXT_MAIN,
            selectbackground=COLOR_CYAN_DIM,
            selectforeground=COLOR_CYAN,
            font=FONT_BTN,
            bd=0,
            relief="flat",
            highlightthickness=0,
            activestyle="none",
            exportselection=False,
            yscrollcommand=scrollbar.set,
        )
        listbox.pack(side="left", fill="both", expand=True, padx=6, pady=4)
        scrollbar.configure(command=listbox.yview)

        def _on_hover_motion(evt):
            if not self._songs_list:
                return
            idx = listbox.nearest(evt.y)
            if 0 <= idx < len(self._songs_list):
                if listbox.curselection() != (idx,):
                    listbox.selection_clear(0, tk.END)
                    listbox.selection_set(idx)

        listbox.bind("<Motion>", _on_hover_motion)
        listbox.bind("<Leave>", lambda _e: listbox.selection_clear(0, tk.END))
        listbox.bind("<ButtonRelease-1>", self._on_song_listbox_click)
        listbox.bind("<MouseWheel>", self._on_song_mousewheel)
        popup.bind("<MouseWheel>", self._on_song_mousewheel)
        listbox.bind("<Escape>", self._on_escape_popup)
        popup.bind("<Escape>", self._on_escape_popup)

        self._song_popup = popup
        self._song_listbox = listbox
        self._populate_song_listbox()

    def _on_song_mousewheel(self, event):
        if self._song_listbox is None or not self._song_listbox.winfo_exists():
            return "break"
        delta = getattr(event, "delta", 0)
        if delta:
            steps = -int(delta / 120) if abs(delta) >= 120 else (-1 if delta > 0 else 1)
            self._song_listbox.yview_scroll(steps, "units")
        elif getattr(event, "num", None) == 4:
            self._song_listbox.yview_scroll(-1, "units")
        elif getattr(event, "num", None) == 5:
            self._song_listbox.yview_scroll(1, "units")
        return "break"

    def _on_escape_popup(self, _event=None):
        if self._is_song_popup_visible():
            self._hide_song_popup()
            self._restore_game_focus()
            return "break"

    def _find_active_song_index(self) -> Optional[int]:
        if not self._songs_list:
            return None
        active_raw = (self._current_song_raw_title or "").strip()
        if self._current_song_id:
            for idx, (sid, stitle) in enumerate(self._songs_list):
                if sid == self._current_song_id:
                    if not active_raw or stitle.strip().casefold() == active_raw.casefold():
                        return idx
        if not active_raw:
            return None
        for idx, (_, stitle) in enumerate(self._songs_list):
            if stitle.strip() == active_raw:
                return idx
        active_cf = active_raw.casefold()
        for idx, (_, stitle) in enumerate(self._songs_list):
            if stitle.strip().casefold() == active_cf:
                return idx
        return None

    def _populate_song_listbox(self):
        listbox = self._song_listbox
        if listbox is None or not listbox.winfo_exists():
            return
        listbox.delete(0, tk.END)
        active_idx = self._find_active_song_index()
        for idx, (_, title) in enumerate(self._songs_list):
            num = idx + 1
            if idx == active_idx:
                listbox.insert(tk.END, f"▶ {num:02d}.  {title}")
                listbox.itemconfig(idx, fg=COLOR_CYAN, selectforeground="#FFFFFF")
            else:
                listbox.insert(tk.END, f"  {num:02d}.  {title}")
        if active_idx is not None:
            listbox.see(active_idx)

    def _is_song_popup_visible(self) -> bool:
        if self._song_popup is None or not self._song_popup.winfo_exists():
            return False
        try:
            return self._song_popup.state() != "withdrawn"
        except Exception:
            return False

    def _position_song_popup(self):
        if self._song_popup is None or not self._song_popup.winfo_exists():
            return
        self.update_idletasks()
        ox = self.winfo_x()
        oy = self.winfo_y()
        oh = self.winfo_height()
        if oh <= 1:
            oh = COMPACT_HEIGHT if self.is_compact else EXPANDED_HEIGHT
        sw = max(POPUP_WIDTH, self.winfo_screenwidth())
        sh = max(POPUP_HEIGHT, self.winfo_screenheight())

        px = max(0, min(ox, max(0, sw - POPUP_WIDTH)))
        py = oy + oh + 6
        if py + POPUP_HEIGHT > sh:
            py = max(0, oy - POPUP_HEIGHT - 6)
        self._song_popup.geometry(f"{POPUP_WIDTH}x{POPUP_HEIGHT}+{px}+{py}")

    def _show_song_popup(self):
        self._ensure_song_popup()
        self._populate_song_listbox()
        self._position_song_popup()
        if self._song_popup is not None and self._song_popup.winfo_exists():
            self._song_popup.deiconify()
            self._apply_win32_glass_chrome(self._song_popup)
            self._song_popup.lift()
            self._song_popup.attributes("-topmost", self.is_topmost)
            self._song_popup.attributes("-alpha", self.current_opacity)

    def _hide_song_popup(self):
        if self._song_popup is not None:
            try:
                if self._song_popup.winfo_exists():
                    self._song_popup.withdraw()
            except Exception:
                pass

    def _destroy_song_popup(self):
        popup = self._song_popup
        self._song_popup = None
        self._song_listbox = None
        if popup is not None:
            try:
                if popup.winfo_exists():
                    popup.destroy()
            except Exception:
                pass

    def _toggle_song_popup(self):
        if self._is_song_popup_visible():
            self._hide_song_popup()
            self._restore_game_focus()
        else:
            self._show_song_popup()
            self._restore_game_focus()

    def _on_song_listbox_click(self, event):
        if not self._songs_list or self._song_listbox is None:
            return
        idx = self._song_listbox.nearest(event.y)
        if idx < 0 or idx >= len(self._songs_list):
            return
        bbox = self._song_listbox.bbox(idx)
        if bbox is None or not (bbox[1] <= event.y <= bbox[1] + bbox[3]):
            return
        song_id, song_title = self._songs_list[idx]
        self._current_song_id = song_id
        self._current_song_raw_title = song_title.strip()
        self._hide_song_popup()
        if self.on_select_song:
            try:
                self.on_select_song(song_id)
            except Exception:
                pass
        self._restore_game_focus()

    def update_song_info(self, title: str, duration_sec: float, speed_val: float):
        t_str = str(title or "")
        raw = t_str[1:].strip() if t_str.startswith("🎵") else t_str.strip()
        new_raw = "" if raw in ("No Song Loaded", "Chưa chọn bài") else raw
        raw_changed = new_raw != self._current_song_raw_title
        self._current_song_raw_title = new_raw
        if self._current_song_id is not None:
            matched_id = any(
                sid == self._current_song_id and stitle.strip().casefold() == new_raw.casefold()
                for sid, stitle in self._songs_list
            )
            if not matched_id:
                self._current_song_id = None

        disp = raw if len(raw) <= 36 else (raw[:34] + "…")
        clean_title = f"🎵 {disp}"
        self.lbl_song_title.configure(text=clean_title)
        compact_disp = raw if len(raw) <= 22 else (raw[:20] + "…")
        self.lbl_compact_title.configure(text=f"🎵 {compact_disp}")
        self.slider.configure(to=max(1.0, duration_sec))
        self.update_speed(speed_val)
        if raw_changed and self._song_listbox is not None and self._song_listbox.winfo_exists():
            self._populate_song_listbox()

    def update_speed(self, speed_val: float):
        self.current_speed = speed_val
        spd_text = f"{speed_val:.2f}x"
        if spd_text != self._last_speed_text:
            self._last_speed_text = spd_text
            self.btn_speed_badge.configure(text=spd_text)

    def update_progress(self, current_sec: float, total_sec: float):
        cur_i = max(0, int(current_sec))
        tot_i = max(0, int(total_sec))
        if (cur_i, tot_i) != self._last_time_pair:
            self._last_time_pair = (cur_i, tot_i)
            cur_m, cur_s = divmod(cur_i, 60)
            tot_m, tot_s = divmod(tot_i, 60)
            time_text = f"{cur_m:02d}:{cur_s:02d} / {tot_m:02d}:{tot_s:02d}"
            self._last_time_text = time_text
            self.lbl_time.configure(text=time_text)
            self.lbl_compact_time.configure(text=time_text)
        self._updating_slider = True
        try:
            self.slider.set(current_sec)
        finally:
            self._updating_slider = False

    def update_state(self, state_str: str):
        if state_str == self._last_state_str:
            return
        self._last_state_str = state_str
        if state_str == "PLAYING":
            self.btn_play.configure(
                text="⏸ Tạm dừng", icon="pause",
                bg="#152A3B", hover_bg="#1D384F", fg=COLOR_CYAN,
                border=COLOR_CYAN, hover_border="#99FCFF"
            )
            self.btn_compact_play.configure(
                icon="pause",
                bg="#152A3B", hover_bg="#1D384F", fg=COLOR_CYAN,
                border=COLOR_CYAN, hover_border="#99FCFF"
            )
        elif state_str == "PAUSED":
            self.btn_play.configure(
                text="▶ Tiếp tục", icon="play",
                bg=COLOR_CYAN, hover_bg=COLOR_CYAN_BRIGHT, fg=COLOR_CYAN_DARK_TEXT,
                border="#A5FCFF", hover_border="#FFFFFF"
            )
            self.btn_compact_play.configure(
                icon="play",
                bg=COLOR_CYAN, hover_bg=COLOR_CYAN_BRIGHT, fg=COLOR_CYAN_DARK_TEXT,
                border="#A5FCFF", hover_border="#FFFFFF"
            )
        else:
            self.btn_play.configure(
                text="▶ Phát nhạc", icon="play",
                bg=COLOR_CYAN, hover_bg=COLOR_CYAN_BRIGHT, fg=COLOR_CYAN_DARK_TEXT,
                border="#A5FCFF", hover_border="#FFFFFF"
            )
            self.btn_compact_play.configure(
                icon="play",
                bg=COLOR_CYAN, hover_bg=COLOR_CYAN_BRIGHT, fg=COLOR_CYAN_DARK_TEXT,
                border="#A5FCFF", hover_border="#FFFFFF"
            )

    def _apply_compact_layout(self, compact: bool, persist: bool = True):
        if compact:
            self.header_frame.pack_forget()
            self._hdr_divider.pack_forget()
            self.body_frame.pack_forget()
            self.compact_frame.pack(fill="both", expand=True)
            self.geometry(f"{COMPACT_WIDTH}x{COMPACT_HEIGHT}")
            self.is_compact = True
        else:
            self.compact_frame.pack_forget()
            self.header_frame.pack(fill="x", side="top")
            self._hdr_divider.pack(fill="x", side="top")
            self.body_frame.pack(fill="both", expand=True, padx=11, pady=(7, 7))
            self.geometry(f"{EXPANDED_WIDTH}x{EXPANDED_HEIGHT}")
            self.is_compact = False
        if self._is_song_popup_visible():
            self._position_song_popup()
        if persist:
            self._persist_state()

    def toggle_compact(self):
        self._apply_compact_layout(not self.is_compact, persist=True)

    def _toggle_pin(self):
        self.is_topmost = not self.is_topmost
        self.attributes("-topmost", self.is_topmost)
        if self._song_popup is not None and self._song_popup.winfo_exists():
            self._song_popup.attributes("-topmost", self.is_topmost)
        if self.is_topmost:
            self.btn_pin.configure(
                bg=COLOR_CYAN_DIM, hover_bg="#143A4E", fg=COLOR_CYAN,
                border=COLOR_CYAN_BORDER, hover_border=COLOR_CYAN
            )
        else:
            self.btn_pin.configure(
                bg=COLOR_SURFACE, hover_bg=COLOR_SURFACE_HOVER, fg=COLOR_TEXT_MUTED,
                border=COLOR_BORDER, hover_border=COLOR_BORDER_HOVER
            )

    def _cycle_opacity(self):
        steps = (0.94, 0.78, 0.55)
        cur_idx = 0
        for i, val in enumerate(steps):
            if abs(self.current_opacity - val) < 0.06:
                cur_idx = i
                break
        next_idx = (cur_idx + 1) % len(steps)
        self.current_opacity = steps[next_idx]
        self.attributes("-alpha", self.current_opacity)
        if self._song_popup is not None and self._song_popup.winfo_exists():
            self._song_popup.attributes("-alpha", self.current_opacity)
        self.btn_trans.configure(text=f"{int(round(self.current_opacity * 100))}%")
        self._persist_state()

    def _cycle_speed(self):
        cur_idx = 2
        for i, spd in enumerate(self.speed_presets):
            if abs(self.current_speed - spd) < 0.05:
                cur_idx = i
                break
        next_idx = (cur_idx + 1) % len(self.speed_presets)
        new_speed = self.speed_presets[next_idx]
        self.update_speed(new_speed)
        if self.on_speed_change:
            self.on_speed_change(new_speed)
        self._restore_game_focus()

    def _on_play(self):
        from core.player_worker import PlayerState, restore_game_focus
        if self.player_worker.state == PlayerState.PLAYING:
            self.player_worker.pause()
        elif self.player_worker.state == PlayerState.PAUSED:
            self.player_worker.resume()
            restore_game_focus()
        else:
            self.player_worker.play(start_time=float(self.slider.get()))
            restore_game_focus()

    def _on_stop(self):
        self.player_worker.stop()
        self._updating_slider = True
        try:
            self.slider.set(0.0)
        finally:
            self._updating_slider = False

    def _on_seek(self, val):
        if self._updating_slider:
            return
        self.player_worker.seek(float(val))

    def _on_next(self):
        if self.on_next_song:
            self.on_next_song()

    def _on_prev(self):
        if self.on_prev_song:
            self.on_prev_song()

    def show_overlay(self):
        self.deiconify()
        self._apply_win32_glass_chrome(self)
        self.lift()
        self.attributes("-topmost", self.is_topmost)

    def hide_overlay(self):
        self._destroy_song_popup()
        self.withdraw()

    def destroy(self):
        self._destroy_song_popup()
        try:
            super().destroy()
        except Exception:
            pass

    def update_hotkey_label(self, play_key: str, stop_key: str):
        if hasattr(self, "lbl_hotkeys"):
            self.lbl_hotkeys.configure(text=f"[{play_key}] Phát · [{stop_key}] Dừng · [ / ] Tốc độ")
