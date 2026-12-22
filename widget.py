"""Плавающий компактный виджет для Windows 11: цифровые часы + монитор системы + трей."""

from __future__ import annotations

import ctypes
import datetime
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
from ctypes import wintypes
from typing import Any

from system_monitor import RAM_FALLBACK_PREFIX, SystemMonitor, SystemStats
from tray_icon import Win32TrayIcon


APP_NAME = "vugla"
APP_VERSION = "1.0.0 beta"
APP_DIR = os.path.dirname(os.path.abspath(__file__))


def resolve_app_paths() -> tuple[str, str]:
    """Возвращает (bundle_dir, data_dir) для исходников и собранного .exe."""
    if getattr(sys, "frozen", False):
        bundle_dir = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
        base_local = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        data_dir = os.path.join(base_local, APP_NAME)
        return bundle_dir, data_dir
    return APP_DIR, APP_DIR


BUNDLE_DIR, DATA_DIR = resolve_app_paths()
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
TRAY_ICO_PATH = os.path.join(DATA_DIR, "tray.ico")
LOGO_PNG_PATH = os.path.join(BUNDLE_DIR, "vugla_logo.png")

# GetSystemMetrics: границы виртуального экрана (все подключённые мониторы).
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79


def virtual_screen_bounds() -> tuple[int, int, int, int]:
    """Возвращает (x, y, ширина, высота) всех мониторов; winfo_* даёт только первый."""
    try:
        user32 = ctypes.windll.user32
        user32.GetSystemMetrics.restype = ctypes.c_int
        return (
            user32.GetSystemMetrics(SM_XVIRTUALSCREEN),
            user32.GetSystemMetrics(SM_YVIRTUALSCREEN),
            user32.GetSystemMetrics(SM_CXVIRTUALSCREEN),
            user32.GetSystemMetrics(SM_CYVIRTUALSCREEN),
        )
    except (AttributeError, OSError):
        return (0, 0, 0, 0)


def clamp_position(x: int, y: int, win_w: int, win_h: int) -> tuple[int, int]:
    """Держит окно внутри виртуального экрана, не сбрасывая позицию со второго монитора."""
    sx, sy, sw, sh = virtual_screen_bounds()
    if sw <= 0 or sh <= 0:
        return (x, y)
    min_x, min_y = sx, sy
    max_x = max(min_x, sx + sw - win_w)
    max_y = max(min_y, sy + sh - win_h)
    return (max(min_x, min(x, max_x)), max(min_y, min(y, max_y)))


def cfg_int(data: dict[str, Any], key: str, default: int) -> int:
    """Целое из config.json с защитой от мусора и null."""
    try:
        return int(data[key])
    except (KeyError, TypeError, ValueError):
        return default


def cfg_float(data: dict[str, Any], key: str, default: float) -> float:
    """Вещественное из config.json с защитой от мусора и null."""
    try:
        value = float(data[key])
    except (KeyError, TypeError, ValueError):
        return default
    return value if value == value else default  # NaN тоже уходит в default


def cfg_bool(data: dict[str, Any], key: str, default: bool) -> bool:
    """Логическое из config.json: true/false, 1/0 или строковые варианты."""
    if key not in data:
        return default
    value = data[key]
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "да")
    return default

COLORS = {
    "bg": "#181B22",
    "card": "#202530",
    "row_bg": "#1A1E27",
    "border": "#333A4A",
    "text": "#FFFFFF",
    "muted": "#9AA4B8",
    "accent": "#60CDFF",
    "fill": "#224A63",
    "fill_line": "#4399C4",
    "shadow": "#0B0E14",
    "btn_hover": "#2F3646",
    "close_hover": "#C42B1C",
}

THEMES: dict[str, dict[str, str]] = {
    "blue": {
        "accent": "#60CDFF",
        "fill": "#224A63",
        "fill_line": "#4399C4",
    },
    "red": {
        "accent": "#FF6B6B",
        "fill": "#5A242B",
        "fill_line": "#C74B50",
    },
    "green": {
        "accent": "#4ADE80",
        "fill": "#1E4D36",
        "fill_line": "#38A169",
    },
}

TRANSLATIONS: dict[str, dict[str, Any]] = {
    "ru": {
        "days_short": ("Пон", "Вто", "Сре", "Чет", "Пят", "Суб", "Вос"),
        "months_short": (
            "янв", "фев", "мар", "апр", "май", "июн",
            "июл", "авг", "сен", "окт", "ноя", "дек",
        ),
        "load": "Нагрузка",
        "used": "Занято",
        "drive": "Диск",
        "disks_hdr": "ДИСКИ",
        "settings_hdr": "Настройки",
        "vram_title": "Видеопамять (VRAM)",
        "ram_fallback": "Оперативная память",
        "gpu_missing": "Видеокарта (не найдена)",
        "gb": "ГБ",
        "na": "н/д",
        "dec": ",",
        "language": "ЯЗЫК",
        "color": "ЦВЕТ ИНТЕРФЕЙСА",
        "opacity": "Прозрачность",
        "lang_ru": "Русский",
        "lang_en": "English",
        "lang_sr": "Srpski",
        "color_blue": "Голубой",
        "color_red": "Красный",
        "color_green": "Зелёный",
        "menu_detailed": "Подробный вид",
        "menu_settings": "Настройки",
        "menu_tray": "Свернуть в трей",
        "menu_topmost": "Поверх всех окон",
        "menu_alpha": "Прозрачность",
        "menu_reset": "Сбросить позицию",
        "menu_exit": "Закрыть виджет",
    },
    "en": {
        "days_short": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
        "months_short": (
            "Jan", "Feb", "Mar", "Apr", "May", "Jun",
            "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
        ),
        "load": "Load",
        "used": "Used",
        "drive": "Drive",
        "disks_hdr": "DRIVES",
        "settings_hdr": "Settings",
        "vram_title": "Video Memory (VRAM)",
        "ram_fallback": "System Memory",
        "gpu_missing": "GPU (not found)",
        "gb": "GB",
        "na": "N/A",
        "dec": ".",
        "language": "LANGUAGE",
        "color": "ACCENT COLOR",
        "opacity": "Opacity",
        "lang_ru": "Русский",
        "lang_en": "English",
        "lang_sr": "Srpski",
        "color_blue": "Blue",
        "color_red": "Red",
        "color_green": "Green",
        "menu_detailed": "Detailed view",
        "menu_settings": "Settings",
        "menu_tray": "Minimize to tray",
        "menu_topmost": "Always on top",
        "menu_alpha": "Opacity",
        "menu_reset": "Reset position",
        "menu_exit": "Close widget",
    },
    "sr": {
        "days_short": ("Pon", "Uto", "Sre", "Čet", "Pet", "Sub", "Ned"),
        "months_short": (
            "jan", "feb", "mar", "apr", "maj", "jun",
            "jul", "avg", "sep", "okt", "nov", "dec",
        ),
        "load": "Opterećenje",
        "used": "Zauzeto",
        "drive": "Disk",
        "disks_hdr": "DISKOVI",
        "settings_hdr": "Podešavanja",
        "vram_title": "Video memorija (VRAM)",
        "ram_fallback": "Radna memorija",
        "gpu_missing": "Grafička karta (nije nađena)",
        "gb": "GB",
        "na": "N/D",
        "dec": ",",
        "language": "JEZIK",
        "color": "BOJA INTERFEJSA",
        "opacity": "Providnost",
        "lang_ru": "Русский",
        "lang_en": "English",
        "lang_sr": "Srpski",
        "color_blue": "Plava",
        "color_red": "Crvena",
        "color_green": "Zelena",
        "menu_detailed": "Detaljan prikaz",
        "menu_settings": "Podešavanja",
        "menu_tray": "Spusti u trej",
        "menu_topmost": "Uvek na vrhu",
        "menu_alpha": "Providnost",
        "menu_reset": "Resetuj poziciju",
        "menu_exit": "Zatvori vidžet",
    },
}


def _enable_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


def _apply_win11_round_corners(root: tk.Tk) -> None:
    """Просит DWM Windows 11 скруглить углы окна без рамки."""
    try:
        root.update_idletasks()
        user32 = ctypes.windll.user32
        # Без restype ctypes усекает 64-битный HWND до c_int, и DWM получает мусор.
        user32.GetParent.restype = wintypes.HWND
        hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
        dwm_corner_attr = 33  # DWMWA_WINDOW_CORNER_PREFERENCE
        round_pref = ctypes.c_int(2)  # DWMWCP_ROUND
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, dwm_corner_attr, ctypes.byref(round_pref), ctypes.sizeof(round_pref)
        )
    except (AttributeError, OSError):
        pass


def rounded_rect_points(
    x1: float, y1: float, x2: float, y2: float, r: float
) -> list[float]:
    """Возвращает вершины сглаженного полигона для скруглённого прямоугольника."""
    if x2 <= x1 or y2 <= y1:
        return [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    r = max(0.0, min(r, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    return [
        x1 + r, y1,
        x1 + r, y1,
        x2 - r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1 + r,
        x1, y1,
    ]


def create_rounded_rect(
    canvas: tk.Canvas,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    r: float,
    **kwargs: Any,
) -> int:
    """Создаёт скруглённый прямоугольник на tk.Canvas."""
    return canvas.create_polygon(
        *rounded_rect_points(x1, y1, x2, y2, r),
        smooth=True,
        splinesteps=24,
        **kwargs,
    )


def draw_circle_badge(
    canvas: tk.Canvas,
    cx: float,
    cy: float,
    rad: float,
    kind: str,
    mask_bg: str,
) -> None:
    """Рисует круглый флаг (ru/en/sr) или цветовой кружок на tk.Canvas."""
    x1, y1, x2, y2 = cx - rad, cy - rad, cx + rad, cy + rad
    if kind in THEMES:
        canvas.create_oval(
            x1, y1, x2, y2,
            fill=THEMES[kind]["accent"],
            outline=COLORS["border"],
            width=1,
            tags="badge",
        )
        return

    if kind == "ru":
        stripes = ("#FFFFFF", "#1C57B8", "#D9383A")
    elif kind == "sr":
        stripes = ("#C6363C", "#0C4076", "#FFFFFF")
    else:
        stripes = None

    if stripes is not None:
        stripe_h = (2 * rad) / 3.0
        for idx, color in enumerate(stripes):
            sy1 = y1 + idx * stripe_h
            sy2 = y1 + (idx + 1) * stripe_h
            canvas.create_rectangle(
                x1 - 1, sy1, x2 + 1, sy2, fill=color, width=0, tags="badge"
            )
    else:
        # Флаг для English (синий фон + белый и красный крест)
        canvas.create_rectangle(
            x1 - 1, y1 - 1, x2 + 1, y2 + 1, fill="#012169", width=0, tags="badge"
        )
        canvas.create_rectangle(
            x1 - 1, cy - 2.5, x2 + 1, cy + 2.5, fill="#FFFFFF", width=0, tags="badge"
        )
        canvas.create_rectangle(
            cx - 2.5, y1 - 1, cx + 2.5, y2 + 1, fill="#FFFFFF", width=0, tags="badge"
        )
        canvas.create_rectangle(
            x1 - 1, cy - 1.2, x2 + 1, cy + 1.2, fill="#CF142B", width=0, tags="badge"
        )
        canvas.create_rectangle(
            cx - 1.2, y1 - 1, cx + 1.2, y2 + 1, fill="#CF142B", width=0, tags="badge"
        )

    # Маска превращает квадратный флаг в аккуратный круг
    canvas.create_oval(
        x1 - 3, y1 - 3, x2 + 3, y2 + 3,
        outline=mask_bg,
        width=6,
        fill="",
        tags="badge",
    )
    canvas.create_oval(
        x1, y1, x2, y2,
        outline=COLORS["border"],
        width=1,
        fill="",
        tags="badge",
    )


def format_date_short(now: datetime.datetime, lang: str = "ru") -> str:
    """Возвращает дату с 3-буквенными сокращениями дня недели и месяца на выбранном языке."""
    tr = TRANSLATIONS.get(lang, TRANSLATIONS["ru"])
    day_short = tr["days_short"][now.weekday()]
    month_short = tr["months_short"][now.month - 1]
    return f"{day_short}, {now.day} {month_short}"


def format_date_short_ru(now: datetime.datetime) -> str:
    """Обратная совместимость: русская дата с 3-буквенными сокращениями."""
    return format_date_short(now, "ru")


def format_fixed(value: float, digits: int, dec: str = ",") -> str:
    """Число с локализованным десятичным разделителем (ru/sr — запятая, en — точка)."""
    return f"{value:.{digits}f}".replace(".", dec)


def format_vram_gb(used_mb: float | None, na_text: str = "н/д", dec: str = ",") -> str:
    """Форматирует видеопамять в виде '10,4 gb'."""
    if used_mb is None:
        return na_text
    used_gb = used_mb / 1024.0
    return format_fixed(used_gb, 1, dec) + " gb"


class _TopIconButton:
    """Кнопка верхней панели со скруглённой подсветкой при наведении."""

    def __init__(
        self,
        parent: tk.Frame,
        text: str,
        command: Any,
        hover_color: str,
        font_spec: tuple[Any, ...] = ("Segoe UI", 9, "bold"),
    ) -> None:
        self._hover_color = hover_color
        self._active = False
        self._accent = COLORS["accent"]
        self.canvas = tk.Canvas(
            parent,
            width=24,
            height=22,
            bg=COLORS["bg"],
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._bg_id = create_rounded_rect(
            self.canvas, 1, 1, 23, 21, 6, fill=COLORS["bg"], outline=""
        )
        self._text_id = self.canvas.create_text(
            12,
            11,
            text=text,
            font=font_spec,
            fill=COLORS["muted"],
            anchor="center",
        )
        self.canvas.bind("<Enter>", self._on_enter)
        self.canvas.bind("<Leave>", self._on_leave)
        self.canvas.bind("<Button-1>", lambda _e: command())

    def set_text(self, text: str) -> None:
        self.canvas.itemconfigure(self._text_id, text=text)

    def set_active(self, active: bool, accent: str | None = None) -> None:
        self._active = active
        if accent:
            self._accent = accent
        self._refresh_visual(hovered=False)

    def _refresh_visual(self, hovered: bool) -> None:
        if hovered:
            self.canvas.itemconfigure(self._bg_id, fill=self._hover_color)
            self.canvas.itemconfigure(self._text_id, fill=COLORS["text"])
        elif self._active:
            self.canvas.itemconfigure(self._bg_id, fill=COLORS["card"])
            self.canvas.itemconfigure(self._text_id, fill=self._accent)
        else:
            self.canvas.itemconfigure(self._bg_id, fill=COLORS["bg"])
            self.canvas.itemconfigure(self._text_id, fill=COLORS["muted"])

    def _on_enter(self, _e: Any) -> None:
        self._refresh_visual(hovered=True)

    def _on_leave(self, _e: Any) -> None:
        self._refresh_visual(hovered=False)


class _RoundedClockCard:
    """Скруглённая карточка цифровых часов."""

    HEIGHT = 56

    def __init__(self, parent: tk.Frame) -> None:
        self._time_text = "00:00"
        self.canvas = tk.Canvas(
            parent,
            width=220,
            height=self.HEIGHT,
            bg=COLORS["bg"],
            highlightthickness=0,
            bd=0,
        )
        self.canvas.pack(fill="x", pady=(0, 6))
        self._bg_id = create_rounded_rect(
            self.canvas, 1, 1, 219, self.HEIGHT - 1, 12,
            fill=COLORS["card"], outline=COLORS["border"], width=1,
        )
        self._text_id = self.canvas.create_text(
            110,
            self.HEIGHT / 2.0,
            text=self._time_text,
            font=("Segoe UI Variable Display", 29, "bold"),
            fill=COLORS["text"],
            anchor="center",
        )
        self.canvas.bind("<Configure>", lambda _e: self._redraw())

    def set_time(self, text: str) -> None:
        self._time_text = text
        self.canvas.itemconfigure(self._text_id, text=text)

    def get_time(self) -> str:
        return self._time_text

    def _redraw(self) -> None:
        w = self.canvas.winfo_width()
        h = self.canvas.winfo_height()
        if w <= 4 or h <= 4:
            return
        self.canvas.coords(
            self._bg_id, *rounded_rect_points(1, 1, w - 1, h - 1, 12)
        )
        self.canvas.coords(self._text_id, w / 2.0, h / 2.0 - 1)

    def bind_events(self, on_start: Any, on_move: Any, on_end: Any, on_menu: Any) -> None:
        self.canvas.bind("<ButtonPress-1>", on_start)
        self.canvas.bind("<B1-Motion>", on_move)
        self.canvas.bind("<ButtonRelease-1>", on_end)
        self.canvas.bind("<ButtonRelease-3>", on_menu)


class _MetricBox:
    """Скруглённая ячейка показателя с заполнением снизу вверх."""

    HEIGHT = 50
    RADIUS = 10.0

    def __init__(
        self,
        parent: tk.Frame,
        column: int,
        name: str,
        pad_left: int = 0,
        pad_right: int = 0,
    ) -> None:
        self._percent = 0.0
        self._value_text = "—"

        self.canvas = tk.Canvas(
            parent,
            width=72,
            height=self.HEIGHT,
            bg=COLORS["bg"],
            highlightthickness=0,
            bd=0,
        )
        self.canvas.grid(row=0, column=column, sticky="ew", padx=(pad_left, pad_right))

        self._bg_id = create_rounded_rect(
            self.canvas, 1, 1, 71, self.HEIGHT - 1, self.RADIUS,
            fill=COLORS["card"], outline="",
        )
        self._fill_id = create_rounded_rect(
            self.canvas, 0, 0, 0, 0, 0, fill=COLORS["fill"], outline=""
        )
        self._line_id = self.canvas.create_rectangle(
            0, 0, 0, 0, fill=COLORS["fill_line"], width=0
        )
        self._border_id = create_rounded_rect(
            self.canvas, 1, 1, 71, self.HEIGHT - 1, self.RADIUS,
            fill="", outline=COLORS["border"], width=1,
        )
        self._title_shadow_id = self.canvas.create_text(
            37, 16, text=name, font=("Segoe UI", 10, "bold"),
            fill=COLORS["shadow"], anchor="center",
        )
        self._title_id = self.canvas.create_text(
            36, 15, text=name, font=("Segoe UI", 10, "bold"),
            fill=COLORS["accent"], anchor="center",
        )
        self._val_id = self.canvas.create_text(
            36, 34, text=self._value_text, font=("Segoe UI", 9, "bold"),
            fill=COLORS["text"], anchor="center",
        )
        self.canvas.bind("<Configure>", lambda _e: self._redraw())

    def update(self, percent: float, value_text: str) -> None:
        self._percent = max(0.0, min(100.0, percent))
        self._value_text = value_text
        self.canvas.itemconfigure(self._val_id, text=value_text)
        self._redraw()

    def _redraw(self) -> None:
        w = self.canvas.winfo_width()
        h = self.canvas.winfo_height()
        if w <= 6 or h <= 6:
            return

        self.canvas.coords(
            self._bg_id, *rounded_rect_points(1, 1, w - 1, h - 1, self.RADIUS)
        )
        self.canvas.coords(
            self._border_id, *rounded_rect_points(1, 1, w - 1, h - 1, self.RADIUS)
        )

        cx = w / 2.0
        title_y = h * 0.31
        self.canvas.coords(self._title_shadow_id, cx + 1.0, title_y + 1.0)
        self.canvas.coords(self._title_id, cx, title_y)
        self.canvas.coords(self._val_id, cx, h * 0.70)

        inset = 2.0
        right = w - inset
        bottom = h - inset
        if self._percent <= 0.0:
            self.canvas.coords(self._fill_id, 0, 0, 0, 0)
            self.canvas.coords(self._line_id, 0, 0, 0, 0)
            return

        fill_h = (bottom - inset) * (self._percent / 100.0)
        top_y = max(inset, bottom - fill_h)
        fill_r = min(self.RADIUS - 2.0, fill_h / 2.0, (right - inset) / 2.0)
        self.canvas.coords(
            self._fill_id, *rounded_rect_points(inset, top_y, right, bottom, fill_r)
        )
        line_inset = max(inset + 2.0, inset + fill_r * 0.45)
        self.canvas.coords(
            self._line_id,
            line_inset,
            top_y,
            max(line_inset, right - (line_inset - inset)),
            min(bottom, top_y + 1.0),
        )

    def bind_events(self, on_start: Any, on_move: Any, on_end: Any, on_menu: Any) -> None:
        self.canvas.bind("<ButtonPress-1>", on_start)
        self.canvas.bind("<B1-Motion>", on_move)
        self.canvas.bind("<ButtonRelease-1>", on_end)
        self.canvas.bind("<ButtonRelease-3>", on_menu)

    def apply_theme(self, theme: dict[str, str]) -> None:
        self.canvas.itemconfigure(self._fill_id, fill=theme["fill"])
        self.canvas.itemconfigure(self._line_id, fill=theme["fill_line"])
        self.canvas.itemconfigure(self._title_id, fill=theme["accent"])


class _DetailBar:
    """Скруглённая широкая карточка подробного режима с заполнением слева направо."""

    HEIGHT = 48
    RADIUS = 10.0

    def __init__(self, parent: tk.Frame, title: str = "") -> None:
        self._percent = 0.0
        self._title = title

        self.canvas = tk.Canvas(
            parent,
            width=320,
            height=self.HEIGHT,
            bg=COLORS["bg"],
            highlightthickness=0,
            bd=0,
        )
        self.canvas.pack(fill="x", pady=(0, 5))

        self._bg_id = create_rounded_rect(
            self.canvas, 1, 1, 319, self.HEIGHT - 1, self.RADIUS,
            fill=COLORS["card"], outline="",
        )
        self._fill_id = create_rounded_rect(
            self.canvas, 0, 0, 0, 0, 0, fill=COLORS["fill"], outline=""
        )
        self._line_id = self.canvas.create_rectangle(
            0, 0, 0, 0, fill=COLORS["fill_line"], width=0
        )
        self._border_id = create_rounded_rect(
            self.canvas, 1, 1, 319, self.HEIGHT - 1, self.RADIUS,
            fill="", outline=COLORS["border"], width=1,
        )
        self._title_shadow_id = self.canvas.create_text(
            11, 16, text=title, font=("Segoe UI", 9, "bold"),
            fill=COLORS["shadow"], anchor="w",
        )
        self._title_id = self.canvas.create_text(
            10, 15, text=title, font=("Segoe UI", 9, "bold"),
            fill=COLORS["accent"], anchor="w",
        )
        self._left_val_id = self.canvas.create_text(
            10, 34, text="—", font=("Segoe UI", 9, "bold"),
            fill=COLORS["text"], anchor="w",
        )
        self._right_val_id = self.canvas.create_text(
            310, 34, text="", font=("Segoe UI", 9),
            fill=COLORS["text"], anchor="e",
        )
        self.canvas.bind("<Configure>", lambda _e: self._redraw())

    def update(
        self,
        percent: float,
        title: str,
        left_text: str,
        right_text: str = "",
    ) -> None:
        self._percent = max(0.0, min(100.0, percent))
        short_title = title if len(title) <= 44 else title[:43] + "…"
        self._title = short_title
        self.canvas.itemconfigure(self._title_shadow_id, text=short_title)
        self.canvas.itemconfigure(self._title_id, text=short_title)
        self.canvas.itemconfigure(self._left_val_id, text=left_text)
        self.canvas.itemconfigure(self._right_val_id, text=right_text)
        self._redraw()

    def _redraw(self) -> None:
        w = self.canvas.winfo_width()
        h = self.canvas.winfo_height()
        if w <= 6 or h <= 6:
            return

        self.canvas.coords(
            self._bg_id, *rounded_rect_points(1, 1, w - 1, h - 1, self.RADIUS)
        )
        self.canvas.coords(
            self._border_id, *rounded_rect_points(1, 1, w - 1, h - 1, self.RADIUS)
        )

        title_y = h * 0.31
        val_y = h * 0.70
        self.canvas.coords(self._title_shadow_id, 11.0, title_y + 1.0)
        self.canvas.coords(self._title_id, 10.0, title_y)
        self.canvas.coords(self._left_val_id, 10.0, val_y)
        self.canvas.coords(self._right_val_id, w - 10.0, val_y)

        inset = 2.0
        bottom = h - inset
        max_x = w - inset
        if self._percent <= 0.0:
            self.canvas.coords(self._fill_id, 0, 0, 0, 0)
            self.canvas.coords(self._line_id, 0, 0, 0, 0)
            return

        fill_w = (max_x - inset) * (self._percent / 100.0)
        right_x = min(max_x, inset + fill_w)
        fill_r = min(self.RADIUS - 2.0, fill_w / 2.0, (bottom - inset) / 2.0)
        self.canvas.coords(
            self._fill_id, *rounded_rect_points(inset, inset, right_x, bottom, fill_r)
        )
        line_inset = max(inset + 2.0, inset + fill_r * 0.45)
        self.canvas.coords(
            self._line_id,
            max(inset, right_x - 1.0),
            line_inset,
            right_x,
            max(line_inset, bottom - (line_inset - inset)),
        )

    def bind_events(self, on_start: Any, on_move: Any, on_end: Any, on_menu: Any) -> None:
        self.canvas.bind("<ButtonPress-1>", on_start)
        self.canvas.bind("<B1-Motion>", on_move)
        self.canvas.bind("<ButtonRelease-1>", on_end)
        self.canvas.bind("<ButtonRelease-3>", on_menu)

    def apply_theme(self, theme: dict[str, str]) -> None:
        self.canvas.itemconfigure(self._fill_id, fill=theme["fill"])
        self.canvas.itemconfigure(self._line_id, fill=theme["fill_line"])
        self.canvas.itemconfigure(self._title_id, fill=theme["accent"])

    def destroy(self) -> None:
        self.canvas.destroy()


class _OptionRow:
    """Скруглённая строка выбора в стиле настроек (иконка слева + акцентная рамка)."""

    HEIGHT = 34
    RADIUS = 11.0

    def __init__(
        self,
        parent: tk.Frame,
        badge_kind: str,
        label_text: str,
        command: Any,
    ) -> None:
        self._badge_kind = badge_kind
        self._selected = False
        self._accent = COLORS["accent"]
        self._fill_tint = COLORS["fill"]

        self.canvas = tk.Canvas(
            parent,
            width=240,
            height=self.HEIGHT,
            bg=COLORS["card"],
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.canvas.pack(fill="x", pady=(0, 5))

        self._bg_id = create_rounded_rect(
            self.canvas, 1, 1, 239, self.HEIGHT - 1, self.RADIUS,
            fill=COLORS["row_bg"], outline=COLORS["border"], width=1,
        )
        draw_circle_badge(
            self.canvas, 20.0, self.HEIGHT / 2.0, 8.0, badge_kind, COLORS["row_bg"]
        )
        self._text_id = self.canvas.create_text(
            38,
            self.HEIGHT / 2.0,
            text=label_text,
            font=("Segoe UI", 9, "bold"),
            fill=COLORS["text"],
            anchor="w",
        )
        self._check_id = self.canvas.create_text(
            224,
            self.HEIGHT / 2.0,
            text="",
            font=("Segoe UI", 9, "bold"),
            fill=self._accent,
            anchor="e",
        )
        self.canvas.bind("<Configure>", lambda _e: self._redraw())
        self.canvas.bind("<Button-1>", lambda _e: command())

    def set_text(self, text: str) -> None:
        self.canvas.itemconfigure(self._text_id, text=text)

    def set_selected(self, selected: bool, theme: dict[str, str]) -> None:
        self._selected = selected
        self._accent = theme["accent"]
        self._fill_tint = theme["fill"]
        self._apply_style()

    def _apply_style(self) -> None:
        if self._selected:
            bg = self._fill_tint
            outline = self._accent
            width = 1.5
            check = "✓"
        else:
            bg = COLORS["row_bg"]
            outline = COLORS["border"]
            width = 1.0
            check = ""

        self.canvas.itemconfigure(self._bg_id, fill=bg, outline=outline, width=width)
        self.canvas.itemconfigure(self._check_id, text=check, fill=self._accent)
        self.canvas.delete("badge")
        draw_circle_badge(
            self.canvas, 20.0, self.HEIGHT / 2.0, 8.0, self._badge_kind, bg
        )

    def _redraw(self) -> None:
        w = self.canvas.winfo_width()
        h = self.canvas.winfo_height()
        if w <= 6 or h <= 6:
            return
        self.canvas.coords(
            self._bg_id, *rounded_rect_points(1, 1, w - 1, h - 1, self.RADIUS)
        )
        self.canvas.coords(self._text_id, 38.0, h / 2.0)
        self.canvas.coords(self._check_id, w - 12.0, h / 2.0)


class _ConfirmPill:
    """Скруглённая кнопка-пилюля подтверждения '✓' в заголовке настроек."""

    def __init__(self, parent: tk.Frame, command: Any) -> None:
        self.canvas = tk.Canvas(
            parent,
            width=40,
            height=22,
            bg=COLORS["card"],
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._bg_id = create_rounded_rect(
            self.canvas, 1, 1, 39, 21, 10, fill=COLORS["accent"], outline=""
        )
        self._text_id = self.canvas.create_text(
            20, 11, text="✓", font=("Segoe UI", 9, "bold"), fill="#101318", anchor="center"
        )
        self.canvas.bind("<Button-1>", lambda _e: command())

    def apply_theme(self, theme: dict[str, str]) -> None:
        self.canvas.itemconfigure(self._bg_id, fill=theme["accent"])


class _OpacitySlider:
    """Компактный скруглённый регулятор прозрачности (50%–100%)."""

    def __init__(
        self,
        parent: tk.Frame,
        initial_alpha: float,
        on_change: Any,
        on_commit: Any,
    ) -> None:
        self._alpha = max(0.5, min(1.0, initial_alpha))
        self._on_change = on_change
        self._on_commit = on_commit
        self._accent = COLORS["accent"]

        self.canvas = tk.Canvas(
            parent,
            width=125,
            height=20,
            bg=COLORS["row_bg"],
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._track_bg = create_rounded_rect(
            self.canvas, 0, 0, 0, 0, 2, fill="#2E3545", outline=""
        )
        self._track_fg = create_rounded_rect(
            self.canvas, 0, 0, 0, 0, 2, fill=self._accent, outline=""
        )
        self._thumb = self.canvas.create_oval(
            0, 0, 0, 0, fill=COLORS["text"], outline=self._accent, width=2
        )

        self.canvas.bind("<Configure>", lambda _e: self._redraw())
        self.canvas.bind("<ButtonPress-1>", self._handle_pointer)
        self.canvas.bind("<B1-Motion>", self._handle_pointer)
        self.canvas.bind("<ButtonRelease-1>", lambda _e: self._on_commit())

    def set_value(self, alpha: float) -> None:
        self._alpha = max(0.5, min(1.0, alpha))
        self._redraw()

    def apply_theme(self, theme: dict[str, str]) -> None:
        self._accent = theme["accent"]
        self.canvas.itemconfigure(self._track_fg, fill=self._accent)
        self.canvas.itemconfigure(self._thumb, outline=self._accent)

    def _handle_pointer(self, event: tk.Event[Any]) -> None:
        w = max(self.canvas.winfo_width(), 40)
        pad = 7
        span = max(1, w - 2 * pad)
        ratio = max(0.0, min(1.0, (event.x - pad) / span))
        self._alpha = 0.5 + ratio * 0.5
        self._redraw()
        self._on_change(self._alpha)

    def _redraw(self) -> None:
        w = self.canvas.winfo_width()
        h = self.canvas.winfo_height()
        if w <= 16 or h <= 4:
            return
        pad = 7
        cy = h / 2.0
        ratio = (self._alpha - 0.5) / 0.5
        thumb_x = pad + ratio * (w - 2 * pad)
        self.canvas.coords(
            self._track_bg, *rounded_rect_points(pad, cy - 2, w - pad, cy + 2, 2)
        )
        self.canvas.coords(
            self._track_fg, *rounded_rect_points(pad, cy - 2, max(pad + 4, thumb_x), cy + 2, 2)
        )
        self.canvas.coords(self._thumb, thumb_x - 5, cy - 5, thumb_x + 5, cy + 5)


class DesktopWidgetApp:
    """Компактное главное окно виджета Windows 11 со скруглённым интерфейсом."""

    COMPACT_WIDTH = 264
    SETTINGS_MIN_WIDTH = 304
    EXPANDED_WIDTH = 360
    WIDTH = COMPACT_WIDTH

    def __init__(self) -> None:
        _enable_dpi_awareness()
        self.root = tk.Tk()
        self.root.title(f"{APP_NAME} {APP_VERSION}")
        self.root.overrideredirect(True)
        self.root.configure(bg=COLORS["bg"])

        self.config_data = self._load_config()
        self.topmost = cfg_bool(self.config_data, "topmost", True)
        self.alpha = max(0.5, min(1.0, cfg_float(self.config_data, "alpha", 0.90)))
        self.expanded = cfg_bool(self.config_data, "expanded", False)
        self.settings_open = False
        lang_cfg = str(self.config_data.get("lang", "ru"))
        self.lang = lang_cfg if lang_cfg in TRANSLATIONS else "ru"
        theme_cfg = str(self.config_data.get("theme", "blue"))
        self.theme = theme_cfg if theme_cfg in THEMES else "blue"
        self.visible = True

        self.root.attributes("-topmost", self.topmost)
        self.root.attributes("-alpha", self.alpha)

        self.monitor = SystemMonitor()
        self._last_stats: SystemStats | None = None
        self._drag_offset = (0, 0)
        self._after_id: str | None = None
        self._closing = False
        self._saved_config: dict[str, Any] | None = None
        # События трея приходят из win32-потока: Tk-вызовы из него недопустимы,
        # поэтому поток только кладет метки в очередь, а исполняет их mainloop.
        self._tray_events: queue.Queue[str] = queue.Queue()
        # Опрос метрик (nvidia-smi, WMI) может занимать секунды — уводим из UI-потока.
        self._stats_lock = threading.Lock()
        self._poll_thread: threading.Thread | None = None

        self._build_ui()
        self._apply_theme_colors()
        self._apply_language_texts()
        self._apply_initial_position()
        _apply_win11_round_corners(self.root)

        self.tray = Win32TrayIcon(
            tooltip=f"{APP_NAME} {APP_VERSION}",
            ico_path=TRAY_ICO_PATH,
            on_toggle=lambda: self._tray_events.put("toggle"),
            on_toggle_topmost=lambda: self._tray_events.put("topmost"),
            on_exit=lambda: self._tray_events.put("exit"),
            is_visible_fn=lambda: self.visible,
            is_topmost_fn=lambda: self.topmost,
        )
        self.tray.start()

        self._start_poll_thread()
        self._tick()

    def _load_config(self) -> dict[str, Any]:
        if not os.path.exists(CONFIG_PATH):
            return {}
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_config(self) -> None:
        data = {
            "x": self.root.winfo_x(),
            "y": self.root.winfo_y(),
            "topmost": self.topmost,
            "alpha": self.alpha,
            "expanded": self.expanded,
            "lang": self.lang,
            "theme": self.theme,
        }
        # Клик по настройкам тоже вызывает сохранение: пишем только при изменениях.
        if data == self._saved_config:
            return
        self._saved_config = data
        try:
            os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
            with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
        except OSError:
            pass

    def _current_target_width(self) -> int:
        if self.expanded:
            return self.EXPANDED_WIDTH
        if self.settings_open:
            return self.SETTINGS_MIN_WIDTH
        return self.COMPACT_WIDTH

    def _apply_initial_position(self) -> None:
        self.root.update_idletasks()
        sx, sy, sw, sh = virtual_screen_bounds()
        if sw <= 0 or sh <= 0:
            sx, sy = 0, 0
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
        win_w = max(self._current_target_width(), self.root.winfo_reqwidth())
        win_h = self.root.winfo_reqheight()

        default_x = sx + max(16, sw - win_w - 24)
        default_y = sy + 24

        x = cfg_int(self.config_data, "x", default_x)
        y = cfg_int(self.config_data, "y", default_y)
        x, y = clamp_position(x, y, win_w, win_h)
        self.root.geometry(f"{win_w}x{win_h}+{x}+{y}")

    def _build_ui(self) -> None:
        outer = tk.Frame(self.root, bg=COLORS["bg"], padx=12, pady=9)
        outer.pack(fill="both", expand=True)

        # Верхняя строка: дата слева + кнопки (шестерёнка, развернуть, трей, закрыть) справа
        top_bar = tk.Frame(outer, bg=COLORS["bg"])
        top_bar.pack(fill="x", pady=(0, 6))

        self.date_label = tk.Label(
            top_bar,
            text="Пон, 14 дек",
            font=("Segoe UI", 9),
            fg=COLORS["muted"],
            bg=COLORS["bg"],
            anchor="w",
        )
        self.date_label.pack(side="left")

        btn_close = _TopIconButton(top_bar, "×", self.exit_app, COLORS["close_hover"])
        btn_close.canvas.pack(side="right", padx=(2, 0))

        btn_tray = _TopIconButton(top_bar, "—", self.hide_to_tray, COLORS["btn_hover"])
        btn_tray.canvas.pack(side="right", padx=(2, 0))

        self.expand_btn = _TopIconButton(
            top_bar,
            "▴" if self.expanded else "▾",
            self.toggle_expanded,
            COLORS["btn_hover"],
        )
        self.expand_btn.canvas.pack(side="right", padx=(2, 0))

        self.gear_btn = _TopIconButton(
            top_bar,
            "⚙",
            self.toggle_settings,
            COLORS["btn_hover"],
            font_spec=("Segoe UI Symbol", 10),
        )
        self.gear_btn.canvas.pack(side="right")

        # Скруглённый блок часов на всю ширину виджета
        self.clock_card = _RoundedClockCard(outer)

        # Компактная панель (3 скруглённые ячейки)
        self.stats_row = tk.Frame(outer, bg=COLORS["bg"])
        for col in range(3):
            self.stats_row.columnconfigure(col, weight=1, uniform="metric_col")

        self.cpu_box = _MetricBox(self.stats_row, 0, "cpu", pad_right=3)
        self.ram_box = _MetricBox(self.stats_row, 1, "ram", pad_left=2, pad_right=2)
        self.vram_box = _MetricBox(self.stats_row, 2, "vram", pad_left=3)

        # Подробная панель (процессор, память, видеокарта, диски)
        self.detail_frame = tk.Frame(outer, bg=COLORS["bg"])
        self.detail_cpu_bar = _DetailBar(self.detail_frame, "Процессор")
        self.detail_ram_bar = _DetailBar(self.detail_frame, "Оперативная память")
        self.detail_gpu_bar = _DetailBar(self.detail_frame, "Видеокарта")
        self.detail_vram_bar = _DetailBar(self.detail_frame, "Видеопамять (VRAM)")

        self.disks_header = tk.Label(
            self.detail_frame,
            text="ДИСКИ",
            font=("Segoe UI", 8, "bold"),
            fg=COLORS["muted"],
            bg=COLORS["bg"],
            anchor="w",
        )
        self.disks_header.pack(fill="x", pady=(3, 4))
        self.disks_container = tk.Frame(self.detail_frame, bg=COLORS["bg"])
        self.disks_container.pack(fill="x")
        self.disk_boxes: dict[str, _DetailBar] = {}

        if self.expanded:
            self.detail_frame.pack(fill="x")
        else:
            self.stats_row.pack(fill="x")

        # Выпадающее меню настроек по нажатию на шестерёнку ⚙
        self.settings_dropdown = tk.Frame(outer, bg=COLORS["bg"])
        self.settings_canvas = tk.Canvas(
            self.settings_dropdown,
            width=280,
            height=10,
            bg=COLORS["bg"],
            highlightthickness=0,
            bd=0,
        )
        self.settings_canvas.pack(fill="x")
        self._settings_bg_id = create_rounded_rect(
            self.settings_canvas, 1, 1, 279, 9, 14,
            fill=COLORS["card"], outline=COLORS["border"], width=1,
        )

        settings_inner = tk.Frame(self.settings_canvas, bg=COLORS["card"], padx=10, pady=9)
        self._settings_win_id = self.settings_canvas.create_window(
            1, 1, window=settings_inner, anchor="nw"
        )
        self.settings_canvas.bind("<Configure>", lambda _e: self._sync_settings_card())
        settings_inner.bind("<Configure>", lambda _e: self._sync_settings_card())

        # Заголовок выпадающего меню настроек: < Настройки   [✓]
        settings_hdr_row = tk.Frame(settings_inner, bg=COLORS["card"])
        settings_hdr_row.pack(fill="x", pady=(0, 8))

        self.settings_back_lbl = tk.Label(
            settings_hdr_row,
            text="<",
            font=("Segoe UI", 10, "bold"),
            fg=COLORS["muted"],
            bg=COLORS["card"],
            cursor="hand2",
        )
        self.settings_back_lbl.pack(side="left", padx=(0, 5))
        self.settings_back_lbl.bind("<Button-1>", lambda _e: self.toggle_settings())

        self.settings_title_lbl = tk.Label(
            settings_hdr_row,
            text="Настройки",
            font=("Segoe UI", 10, "bold"),
            fg=COLORS["text"],
            bg=COLORS["card"],
            anchor="w",
            cursor="hand2",
        )
        self.settings_title_lbl.pack(side="left")
        self.settings_title_lbl.bind("<Button-1>", lambda _e: self.toggle_settings())

        self.confirm_pill = _ConfirmPill(settings_hdr_row, self.toggle_settings)
        self.confirm_pill.canvas.pack(side="right")

        # Секция языка: скруглённые строки с круглыми флагами как на макете
        self.lang_section_lbl = tk.Label(
            settings_inner,
            text="ЯЗЫК",
            font=("Segoe UI", 7, "bold"),
            fg=COLORS["muted"],
            bg=COLORS["card"],
            anchor="w",
        )
        self.lang_section_lbl.pack(fill="x", pady=(0, 4))

        self.lang_rows: dict[str, _OptionRow] = {}
        for code in ("ru", "en", "sr"):
            row = _OptionRow(
                settings_inner,
                code,
                TRANSLATIONS[self.lang][f"lang_{code}"],
                lambda c=code: self.set_language(c),
            )
            self.lang_rows[code] = row

        # Секция цвета интерфейса: скруглённые строки с цветными кружками
        self.color_section_lbl = tk.Label(
            settings_inner,
            text="ЦВЕТ ИНТЕРФЕЙСА",
            font=("Segoe UI", 7, "bold"),
            fg=COLORS["muted"],
            bg=COLORS["card"],
            anchor="w",
        )
        self.color_section_lbl.pack(fill="x", pady=(4, 4))

        self.theme_rows: dict[str, _OptionRow] = {}
        for key in ("blue", "red", "green"):
            row = _OptionRow(
                settings_inner,
                key,
                TRANSLATIONS[self.lang][f"color_{key}"],
                lambda k=key: self.set_theme(k),
            )
            self.theme_rows[key] = row

        # Секция прозрачности в скруглённой строке
        opacity_canvas = tk.Canvas(
            settings_inner,
            width=240,
            height=34,
            bg=COLORS["card"],
            highlightthickness=0,
            bd=0,
        )
        opacity_canvas.pack(fill="x", pady=(4, 0))
        opacity_bg_id = create_rounded_rect(
            opacity_canvas, 1, 1, 239, 33, 11,
            fill=COLORS["row_bg"], outline=COLORS["border"], width=1,
        )
        opacity_inner = tk.Frame(opacity_canvas, bg=COLORS["row_bg"], padx=10)
        opacity_win_id = opacity_canvas.create_window(
            1, 17, window=opacity_inner, anchor="w"
        )

        self.opacity_row_lbl = tk.Label(
            opacity_inner,
            text="Прозрачность",
            font=("Segoe UI", 8, "bold"),
            fg=COLORS["muted"],
            bg=COLORS["row_bg"],
            anchor="w",
        )
        self.opacity_row_lbl.pack(side="left")

        self.opacity_val_lbl = tk.Label(
            opacity_inner,
            text=f"{int(round(self.alpha * 100))}%",
            font=("Segoe UI", 8, "bold"),
            fg=COLORS["text"],
            bg=COLORS["row_bg"],
            width=4,
            anchor="e",
        )
        self.opacity_val_lbl.pack(side="right")

        self.opacity_slider = _OpacitySlider(
            opacity_inner,
            self.alpha,
            on_change=lambda val: self.set_alpha(val, save=False),
            on_commit=self._save_config,
        )
        self.opacity_slider.canvas.pack(side="right", padx=(6, 4))

        def _sync_opacity_box(_e: Any = None) -> None:
            w = opacity_canvas.winfo_width()
            h = opacity_canvas.winfo_height()
            if w <= 6 or h <= 6:
                return
            opacity_canvas.coords(
                opacity_bg_id, *rounded_rect_points(1, 1, w - 1, h - 1, 11)
            )
            opacity_canvas.itemconfigure(opacity_win_id, width=max(10, w - 2))

        opacity_canvas.bind("<Configure>", _sync_opacity_box)

        self._logo_img: tk.PhotoImage | None = None
        if os.path.exists(LOGO_PNG_PATH):
            try:
                self._logo_img = tk.PhotoImage(file=LOGO_PNG_PATH).subsample(26, 26)
            except tk.TclError:
                self._logo_img = None

        self.version_lbl = tk.Label(
            settings_inner,
            text=f"{APP_NAME} · {APP_VERSION}",
            image=self._logo_img if self._logo_img is not None else "",
            compound="left",
            padx=6,
            font=("Segoe UI", 8, "bold"),
            fg=COLORS["muted"],
            bg=COLORS["card"],
            anchor="center",
        )
        self.version_lbl.pack(fill="x", pady=(8, 0))

        self.settings_inner = settings_inner

        self.expanded_var = tk.BooleanVar(value=self.expanded)
        self.settings_var = tk.BooleanVar(value=self.settings_open)
        self.topmost_var = tk.BooleanVar(value=self.topmost)
        self.context_menu: tk.Menu | None = None
        self._rebuild_context_menu()

        draggable_widgets = (
            outer,
            top_bar,
            self.date_label,
            self.stats_row,
            self.detail_frame,
            self.disks_header,
            self.disks_container,
            self.settings_dropdown,
            settings_inner,
            settings_hdr_row,
            self.lang_section_lbl,
            self.color_section_lbl,
            opacity_inner,
            self.opacity_row_lbl,
            self.opacity_val_lbl,
            self.version_lbl,
        )
        for widget in draggable_widgets:
            widget.bind("<ButtonPress-1>", self._start_drag)
            widget.bind("<B1-Motion>", self._on_drag)
            widget.bind("<ButtonRelease-1>", self._end_drag)
            widget.bind("<ButtonRelease-3>", self._show_menu)

        self.clock_card.bind_events(
            self._start_drag, self._on_drag, self._end_drag, self._show_menu
        )
        for box in (
            self.cpu_box,
            self.ram_box,
            self.vram_box,
            self.detail_cpu_bar,
            self.detail_ram_bar,
            self.detail_gpu_bar,
            self.detail_vram_bar,
        ):
            box.bind_events(
                self._start_drag, self._on_drag, self._end_drag, self._show_menu
            )

    def _sync_settings_card(self) -> None:
        w = self.settings_canvas.winfo_width()
        req_h = max(self.settings_inner.winfo_reqheight(), 20)
        target_h = req_h + 2
        if int(float(self.settings_canvas.cget("height"))) != target_h:
            self.settings_canvas.configure(height=target_h)
        if w <= 6:
            return
        self.settings_canvas.itemconfigure(self._settings_win_id, width=max(10, w - 2))
        self.settings_canvas.coords(
            self._settings_bg_id, *rounded_rect_points(1, 1, w - 1, target_h - 1, 14)
        )

    def _rebuild_context_menu(self) -> None:
        tr = TRANSLATIONS[self.lang]
        accent = THEMES[self.theme]["accent"]
        if self.context_menu is not None:
            self.context_menu.destroy()

        menu = tk.Menu(
            self.root,
            tearoff=0,
            bg=COLORS["bg"],
            fg=COLORS["text"],
            activebackground=accent,
            activeforeground="#101318",
            bd=0,
        )
        menu.add_checkbutton(
            label=tr["menu_detailed"],
            variable=self.expanded_var,
            command=self.toggle_expanded,
        )
        menu.add_checkbutton(
            label=tr["menu_settings"],
            variable=self.settings_var,
            command=self.toggle_settings,
        )
        menu.add_command(label=tr["menu_tray"], command=self.hide_to_tray)
        menu.add_checkbutton(
            label=tr["menu_topmost"],
            variable=self.topmost_var,
            command=self.toggle_topmost,
        )

        alpha_menu = tk.Menu(
            menu,
            tearoff=0,
            bg=COLORS["bg"],
            fg=COLORS["text"],
            activebackground=accent,
            activeforeground="#101318",
            bd=0,
        )
        for pct in (100, 92, 85, 75):
            alpha_menu.add_command(
                label=f"{pct}%",
                command=lambda val=pct / 100.0: self.set_alpha(val),
            )
        menu.add_cascade(label=tr["menu_alpha"], menu=alpha_menu)
        menu.add_command(label=tr["menu_reset"], command=self.reset_position)
        menu.add_separator()
        menu.add_command(label=tr["menu_exit"], command=self.exit_app)
        self.context_menu = menu

    def _apply_theme_colors(self) -> None:
        theme_colors = THEMES[self.theme]
        for box in (
            self.cpu_box,
            self.ram_box,
            self.vram_box,
            self.detail_cpu_bar,
            self.detail_ram_bar,
            self.detail_gpu_bar,
            self.detail_vram_bar,
            *self.disk_boxes.values(),
        ):
            box.apply_theme(theme_colors)

        self.opacity_slider.apply_theme(theme_colors)
        self.confirm_pill.apply_theme(theme_colors)
        self.gear_btn.set_active(self.settings_open, theme_colors["accent"])

        for code, row in self.lang_rows.items():
            row.set_selected(code == self.lang, theme_colors)
        for key, row in self.theme_rows.items():
            row.set_selected(key == self.theme, theme_colors)

        self._rebuild_context_menu()

    def _apply_language_texts(self) -> None:
        tr = TRANSLATIONS[self.lang]
        self.disks_header.configure(text=tr["disks_hdr"])
        self.settings_title_lbl.configure(text=tr["settings_hdr"])
        self.lang_section_lbl.configure(text=tr["language"])
        self.color_section_lbl.configure(text=tr["color"])
        self.opacity_row_lbl.configure(text=tr["opacity"])
        for code, row in self.lang_rows.items():
            row.set_text(tr[f"lang_{code}"])
            row.set_selected(code == self.lang, THEMES[self.theme])
        for key, row in self.theme_rows.items():
            row.set_text(tr[f"color_{key}"])
            row.set_selected(key == self.theme, THEMES[self.theme])
        self._rebuild_context_menu()
        self._update_clock()
        if self._last_stats is not None:
            self._update_stats(self._last_stats)

    def set_language(self, lang: str) -> None:
        if lang not in TRANSLATIONS:
            return
        self.lang = lang
        self._apply_language_texts()
        self._save_config()

    def set_theme(self, theme: str) -> None:
        if theme not in THEMES:
            return
        self.theme = theme
        self._apply_theme_colors()
        self._save_config()

    def _start_drag(self, event: tk.Event[Any]) -> None:
        self._drag_offset = (
            event.x_root - self.root.winfo_x(),
            event.y_root - self.root.winfo_y(),
        )

    def _on_drag(self, event: tk.Event[Any]) -> None:
        new_x = event.x_root - self._drag_offset[0]
        new_y = event.y_root - self._drag_offset[1]
        self.root.geometry(f"+{new_x}+{new_y}")

    def _end_drag(self, _event: tk.Event[Any]) -> None:
        self._save_config()

    def _show_menu(self, event: tk.Event[Any]) -> None:
        self.expanded_var.set(self.expanded)
        self.settings_var.set(self.settings_open)
        self.topmost_var.set(self.topmost)
        if self.context_menu is None:
            return
        try:
            self.context_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.context_menu.grab_release()

    def _reflow_window(self, anchor_right: bool = False) -> None:
        self.root.update_idletasks()
        if self.settings_open:
            self._sync_settings_card()
            self.root.update_idletasks()
        old_right = self.root.winfo_x() + self.root.winfo_width()
        old_y = self.root.winfo_y()

        new_w = max(self._current_target_width(), self.root.winfo_reqwidth())
        new_h = self.root.winfo_reqheight()
        new_x = (old_right - new_w) if anchor_right else self.root.winfo_x()
        new_x, new_y = clamp_position(new_x, old_y, new_w, new_h)
        self.root.geometry(f"{new_w}x{new_h}+{new_x}+{new_y}")

    def toggle_expanded(self) -> None:
        self.expanded = not self.expanded
        self.expanded_var.set(self.expanded)
        self.expand_btn.set_text("▴" if self.expanded else "▾")

        if self.settings_open:
            self.settings_dropdown.pack_forget()
        if self.expanded:
            self.stats_row.pack_forget()
            self.detail_frame.pack(fill="x")
        else:
            self.detail_frame.pack_forget()
            self.stats_row.pack(fill="x")
        if self.settings_open:
            self.settings_dropdown.pack(fill="x", pady=(6, 0))

        stats = self._get_stats()
        if stats is not None:
            self._update_stats(stats)
        self._reflow_window(anchor_right=True)
        self._save_config()

    def toggle_settings(self) -> None:
        self.settings_open = not self.settings_open
        self.settings_var.set(self.settings_open)
        self.gear_btn.set_active(self.settings_open, THEMES[self.theme]["accent"])
        if self.settings_open:
            self.settings_dropdown.pack(fill="x", pady=(6, 0))
        else:
            self.settings_dropdown.pack_forget()
        self._reflow_window(anchor_right=True)

    def hide_to_tray(self) -> None:
        if self.visible:
            self._save_config()
            self.root.withdraw()
            self.visible = False

    def show_from_tray(self) -> None:
        if not self.visible:
            self.root.deiconify()
            self.root.attributes("-topmost", self.topmost)
            self.root.lift()
            self.visible = True
            self._update_clock()
            stats = self._get_stats()
            if stats is not None:
                self._update_stats(stats)

    def toggle_visibility(self) -> None:
        if self.visible:
            self.hide_to_tray()
        else:
            self.show_from_tray()

    def toggle_topmost(self) -> None:
        self.topmost = not self.topmost
        self.topmost_var.set(self.topmost)
        self.root.attributes("-topmost", self.topmost)
        self._save_config()

    def set_alpha(self, alpha: float, save: bool = True) -> None:
        self.alpha = max(0.5, min(1.0, alpha))
        self.root.attributes("-alpha", self.alpha)
        self.opacity_val_lbl.configure(text=f"{int(round(self.alpha * 100))}%")
        self.opacity_slider.set_value(self.alpha)
        if save:
            self._save_config()

    def reset_position(self) -> None:
        sx, sy, sw, _sh = virtual_screen_bounds()
        if sw <= 0:
            sx, sw = 0, self.root.winfo_screenwidth()
        win_w = max(self._current_target_width(), self.root.winfo_reqwidth())
        x, y = clamp_position(sx + max(16, sw - win_w - 24), sy + 24, win_w, self.root.winfo_reqheight())
        self.root.geometry(f"+{x}+{y}")
        self._save_config()

    def _update_clock(self) -> None:
        now = datetime.datetime.now()
        self.date_label.configure(text=format_date_short(now, self.lang))
        self.clock_card.set_time(now.strftime("%H:%M"))

    def _sync_disks_ui(self, stats: SystemStats) -> None:
        tr = TRANSLATIONS[self.lang]
        current_drives = [d.drive for d in stats.disks]
        existing_drives = list(self.disk_boxes.keys())
        if current_drives != existing_drives:
            for box in self.disk_boxes.values():
                box.destroy()
            self.disk_boxes.clear()
            for disk in stats.disks:
                box = _DetailBar(self.disks_container, f"{tr['drive']} {disk.drive}")
                box.apply_theme(THEMES[self.theme])
                box.bind_events(
                    self._start_drag, self._on_drag, self._end_drag, self._show_menu
                )
                self.disk_boxes[disk.drive] = box
            if self.expanded:
                self._reflow_window(anchor_right=False)

        for disk in stats.disks:
            title = (
                f"{tr['drive']} {disk.drive} ({disk.label})"
                if disk.label
                else f"{tr['drive']} {disk.drive}"
            )
            self.disk_boxes[disk.drive].update(
                disk.percent,
                title,
                f"{tr['used']}: {disk.percent:.0f}%",
                f"{disk.used_gb:.0f} / {disk.total_gb:.0f} {tr['gb']}",
            )

    def _update_stats(self, stats: SystemStats) -> None:
        self._last_stats = stats
        tr = TRANSLATIONS[self.lang]
        vram_pct = stats.gpu_vram_percent if stats.gpu_vram_percent is not None else 0.0
        if not self.expanded:
            self.cpu_box.update(stats.cpu_percent, f"{stats.cpu_percent:.0f}%")
            self.ram_box.update(stats.ram_percent, f"{stats.ram_percent:.0f}%")
            self.vram_box.update(vram_pct, format_vram_gb(stats.gpu_vram_used_mb, tr["na"], tr["dec"]))
            return

        temp_str = f"t°: {stats.cpu_temp_c:.0f}°C" if stats.cpu_temp_c is not None else f"t°: {tr['na']}"
        self.detail_cpu_bar.update(
            stats.cpu_percent,
            stats.cpu_name,
            f"{tr['load']}: {stats.cpu_percent:.0f}%",
            temp_str,
        )

        dec = tr["dec"]
        ram_title = stats.ram_name
        if ram_title.startswith(RAM_FALLBACK_PREFIX):
            ram_title = f"{tr['ram_fallback']} ({stats.ram_total_gb:.0f} {tr['gb']})"
        self.detail_ram_bar.update(
            stats.ram_percent,
            ram_title,
            f"{tr['used']}: {stats.ram_percent:.0f}%",
            f"{format_fixed(stats.ram_used_gb, 1, dec)} / {format_fixed(stats.ram_total_gb, 0, dec)} {tr['gb']}",
        )

        gpu_title = stats.gpu_name or tr["gpu_missing"]
        gpu_util = stats.gpu_util_percent if stats.gpu_util_percent is not None else 0.0
        gpu_util_txt = (
            f"{tr['load']}: {gpu_util:.0f}%"
            if stats.gpu_util_percent is not None
            else f"{tr['load']}: {tr['na']}"
        )
        gpu_temp_txt = (
            f"t°: {stats.gpu_temp_c:.0f}°C" if stats.gpu_temp_c is not None else f"t°: {tr['na']}"
        )
        self.detail_gpu_bar.update(gpu_util, gpu_title, gpu_util_txt, gpu_temp_txt)

        if stats.gpu_vram_used_mb is not None and stats.gpu_vram_total_mb is not None:
            used_gb = stats.gpu_vram_used_mb / 1024.0
            total_gb = stats.gpu_vram_total_mb / 1024.0
            dec = tr["dec"]
            vram_right = (
                f"{format_fixed(used_gb, 1, dec)} / {format_fixed(total_gb, 0, dec)} {tr['gb']}"
            )
            vram_left = f"{tr['used']}: {vram_pct:.0f}%"
        else:
            vram_left = f"{tr['used']}: {tr['na']}"
            vram_right = ""
        self.detail_vram_bar.update(
            vram_pct, tr["vram_title"], vram_left, vram_right
        )
        self._sync_disks_ui(stats)

    def _start_poll_thread(self) -> None:
        self._poll_thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._poll_thread.start()

    def _poll_loop(self) -> None:
        # read() может запускать PowerShell/nvidia-smi: делаем это вне mainloop,
        # чтобы окно не подвисало и часы не отставали.
        while not self._closing:
            try:
                stats = self.monitor.read()
            except Exception:
                stats = None
            if stats is not None:
                with self._stats_lock:
                    self._last_stats = stats
            time.sleep(1.0)

    def _get_stats(self) -> SystemStats | None:
        with self._stats_lock:
            return self._last_stats

    def _drain_tray_events(self) -> None:
        # Исполняет события трея в потоке Tk; очередь наполняет win32-поток.
        for _ in range(8):
            try:
                event = self._tray_events.get_nowait()
            except queue.Empty:
                return
            if event == "toggle":
                self.toggle_visibility()
            elif event == "topmost":
                self.toggle_topmost()
            elif event == "exit":
                self.exit_app()
                return

    def _tick(self) -> None:
        if self._closing:
            return
        self._drain_tray_events()
        if self._closing:
            return
        if self.visible:
            self._update_clock()
            stats = self._get_stats()
            if stats is not None:
                self._update_stats(stats)
        self._after_id = self.root.after(1000, self._tick)

    def exit_app(self) -> None:
        if self._closing:
            return
        self._closing = True
        if self._after_id is not None:
            try:
                self.root.after_cancel(self._after_id)
            except tk.TclError:
                pass
        self._save_config()
        if self._poll_thread is not None:
            self._poll_thread.join(timeout=2.0)
        self.tray.stop()
        self.monitor.close()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


if __name__ == "__main__":
    DesktopWidgetApp().run()
