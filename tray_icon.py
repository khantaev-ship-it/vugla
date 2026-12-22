"""Нативная иконка в системном трее Windows без сторонних зависимостей."""

from __future__ import annotations

import ctypes
import math
import os
import struct
import threading
from ctypes import wintypes
from typing import Callable


WM_NULL = 0x0000
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20

WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002

NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
IDI_APPLICATION = 32512

MF_STRING = 0x00000000
MF_CHECKED = 0x00000008
MF_SEPARATOR = 0x00000800

TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0020
TPM_RETURNCMD = 0x0100
TPM_RIGHTBUTTON = 0x0002

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

CMD_TOGGLE = 1001
CMD_TOPMOST = 1002
CMD_EXIT = 1003


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class _NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", ctypes.c_wchar * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", ctypes.c_wchar * 256),
        ("uTimeoutOrVersion", wintypes.UINT),
        ("szInfoTitle", ctypes.c_wchar * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", ctypes.c_ubyte * 16),
        ("hBalloonIcon", wintypes.HICON),
    ]


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


def build_tray_ico_bytes(size: int = 32) -> bytes:
    """Генерирует иконку vugla (.ico, RGBA): тёмная плитка, акцентная шкала и белая «v».

    Та же геометрия, что и в tools/make_brand.py (вариант B), только без Pillow:
    3x3 суперсэмплинг даёт гладкие края и на 16 px, и на 32 px.
    """
    ss = 3
    tile_top, tile_bot = (38, 45, 58), (17, 20, 27)
    accent, track, white = (96, 205, 255), (78, 90, 112), (246, 249, 253)
    v_pts = ((0.35, 0.36), (0.50, 0.65), (0.65, 0.36))

    def rrect_dist(x: float, y: float, half: float, r: float) -> float:
        qx, qy = abs(x - 0.5) - (half - r), abs(y - 0.5) - (half - r)
        return math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0) - r

    def seg_dist(x: float, y: float, a: tuple, b: tuple) -> float:
        abx, aby = b[0] - a[0], b[1] - a[1]
        t = max(0.0, min(1.0, ((x - a[0]) * abx + (y - a[1]) * aby) / (abx * abx + aby * aby)))
        return math.hypot(x - (a[0] + abx * t), y - (a[1] + aby * t))

    def in_arc(x: float, y: float, a0: float, a1: float, half_w: float) -> bool:
        dx, dy = x - 0.5, y - 0.5
        if abs(math.hypot(dx, dy) - 0.273) > half_w:
            return False
        ang = math.degrees(math.atan2(dy, dx))
        return a0 <= ang <= a1

    pixels = bytearray()
    # BMP в ICO хранится снизу вверх (bottom-up), в формате BGRA.
    for y in range(size - 1, -1, -1):
        for x in range(size):
            acc = [0.0, 0.0, 0.0]
            alpha = 0.0
            for sy in range(ss):
                for sx in range(ss):
                    u = (x + (sx + 0.5) / ss) / size
                    v = (y + (sy + 0.5) / ss) / size
                    if rrect_dist(u, v, 0.5, 0.113) > 0.0:
                        continue
                    col = [tile_top[i] + (tile_bot[i] - tile_top[i]) * v for i in range(3)]
                    if in_arc(u, v, -30.0, 210.0, 0.027):
                        col = list(track)
                    if in_arc(u, v, -30.0, 70.0, 0.027):
                        col = list(accent)
                    if min(seg_dist(u, v, v_pts[0], v_pts[1]),
                           seg_dist(u, v, v_pts[1], v_pts[2])) <= 0.036:
                        col = list(white)
                    for i in range(3):
                        acc[i] += col[i]
                    alpha += 1.0
            n = float(ss * ss)
            if alpha <= 0.0:
                pixels.extend((0, 0, 0, 0))
                continue
            a = int(round(255.0 * alpha / n))
            pixels.extend((int(acc[2] / n), int(acc[1] / n), int(acc[0] / n), a))

    and_mask_row = ((size + 31) // 32) * 4
    and_mask = b"\x00" * (and_mask_row * size)

    # BITMAPINFOHEADER (40 байт); высота в ICO указывается удвоенной (color + mask).
    bih = struct.pack(
        "<IIIHHIIIIII",
        40,
        size,
        size * 2,
        1,
        32,
        0,
        len(pixels) + len(and_mask),
        0,
        0,
        0,
        0,
    )
    image_data = bih + bytes(pixels) + and_mask

    # ICONDIR (6 байт) + ICONDIRENTRY (16 байт).
    icondir = struct.pack("<HHH", 0, 1, 1)
    entry = struct.pack(
        "<BBBBHHII",
        size if size < 256 else 0,
        size if size < 256 else 0,
        0,
        0,
        1,
        32,
        len(image_data),
        22,
    )
    return icondir + entry + image_data


def ensure_tray_icon_file(ico_path: str, overwrite: bool = False) -> str:
    """Создаёт или обновляет файл иконки для трея."""
    if overwrite or not os.path.exists(ico_path):
        parent = os.path.dirname(ico_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(ico_path, "wb") as fh:
            fh.write(build_tray_ico_bytes(32))
    return ico_path


class Win32TrayIcon:
    """Управляет иконкой виджета в области уведомлений Windows 11."""

    def __init__(
        self,
        tooltip: str,
        ico_path: str,
        on_toggle: Callable[[], None],
        on_toggle_topmost: Callable[[], None],
        on_exit: Callable[[], None],
        is_visible_fn: Callable[[], bool],
        is_topmost_fn: Callable[[], bool],
    ) -> None:
        self._tooltip = tooltip[:127]
        self._ico_path = ensure_tray_icon_file(ico_path, overwrite=True)
        self._on_toggle = on_toggle
        self._on_toggle_topmost = on_toggle_topmost
        self._on_exit = on_exit
        self._is_visible = is_visible_fn
        self._is_topmost = is_topmost_fn

        self._user32 = ctypes.windll.user32
        self._shell32 = ctypes.windll.shell32
        self._kernel32 = ctypes.windll.kernel32
        self._configure_win32_types()

        self._hwnd: int | None = None
        self._hicon: int | None = None
        self._taskbar_created = 0
        self._stopping = False
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._wndproc_ref = WNDPROC(self._wnd_proc)

    def _configure_win32_types(self) -> None:
        # Без restype ctypes усекает 64-битные HANDLE/HINSTANCE до c_int.
        self._kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
        self._user32.RegisterWindowMessageW.restype = wintypes.UINT
        self._user32.PostMessageW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        self._user32.PostMessageW.restype = wintypes.BOOL
        self._user32.DefWindowProcW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        self._user32.DefWindowProcW.restype = LRESULT
        self._user32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
        self._user32.RegisterClassExW.restype = wintypes.ATOM
        self._user32.CreateWindowExW.restype = wintypes.HWND
        self._user32.LoadImageW.restype = wintypes.HANDLE
        self._user32.LoadIconW.restype = wintypes.HICON
        self._user32.CreatePopupMenu.restype = wintypes.HMENU
        self._user32.TrackPopupMenu.restype = wintypes.BOOL

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.0)

    def stop(self) -> None:
        # Хэндл обнуляет поток трея после DestroyWindow: иначе повторный stop()
        # шлёт WM_CLOSE в уже уничтоженное окно и NIM_DELETE не выполняется.
        if self._stopping or not self._hwnd:
            return
        self._stopping = True
        self._user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=1.5)

    def _wnd_proc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if self._taskbar_created and msg == self._taskbar_created:
            self._remove_tray_icon(hwnd)
            self._add_tray_icon(hwnd)
            return 0
        if msg == WM_TRAYICON:
            event = lparam & 0xFFFF
            if event == WM_LBUTTONUP:
                self._on_toggle()
            elif event == WM_RBUTTONUP:
                self._show_context_menu(hwnd)
            return 0
        if msg == WM_CLOSE:
            self._remove_tray_icon(hwnd)
            self._user32.DestroyWindow(hwnd)
            self._hwnd = None
            return 0
        if msg == WM_DESTROY:
            self._user32.PostQuitMessage(0)
            return 0
        return self._user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _show_context_menu(self, hwnd: int) -> None:
        menu = self._user32.CreatePopupMenu()
        if not menu:
            return
        try:
            toggle_label = "Свернуть в трей" if self._is_visible() else "Показать виджет"
            topmost_flags = MF_STRING | (MF_CHECKED if self._is_topmost() else 0)

            self._user32.AppendMenuW(menu, MF_STRING, CMD_TOGGLE, toggle_label)
            self._user32.AppendMenuW(menu, topmost_flags, CMD_TOPMOST, "Поверх всех окон")
            self._user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            self._user32.AppendMenuW(menu, MF_STRING, CMD_EXIT, "Закрыть виджет")

            pt = _POINT()
            self._user32.GetCursorPos(ctypes.byref(pt))
            self._user32.SetForegroundWindow(hwnd)
            cmd = self._user32.TrackPopupMenu(
                menu,
                TPM_LEFTALIGN | TPM_BOTTOMALIGN | TPM_RETURNCMD | TPM_RIGHTBUTTON,
                pt.x,
                pt.y,
                0,
                hwnd,
                None,
            )
            self._user32.PostMessageW(hwnd, WM_NULL, 0, 0)

            if cmd == CMD_TOGGLE:
                self._on_toggle()
            elif cmd == CMD_TOPMOST:
                self._on_toggle_topmost()
            elif cmd == CMD_EXIT:
                self._on_exit()
        finally:
            self._user32.DestroyMenu(menu)

    def _add_tray_icon(self, hwnd: int) -> None:
        hicon = self._user32.LoadImageW(
            None, self._ico_path, IMAGE_ICON, 16, 16, LR_LOADFROMFILE
        )
        if not hicon:
            hicon = self._user32.LoadIconW(None, IDI_APPLICATION)
        self._hicon = hicon

        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = hicon
        nid.szTip = self._tooltip
        self._shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

    def _remove_tray_icon(self, hwnd: int) -> None:
        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        self._shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
        if self._hicon:
            self._user32.DestroyIcon(self._hicon)
            self._hicon = None

    def _run_loop(self) -> None:
        hinst = self._kernel32.GetModuleHandleW(None)
        class_name = f"Win11WidgetTrayClass_{os.getpid()}"
        #Explorer сообщает об этом сообщении после перезапуска: без повторного
        #NIM_ADD иконка виджета исчезает из трея до следующей перезагрузки.
        self._taskbar_created = self._user32.RegisterWindowMessageW("TaskbarCreated")

        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = class_name
        self._user32.RegisterClassExW(ctypes.byref(wc))

        hwnd = self._user32.CreateWindowExW(
            0, class_name, "Win11WidgetTray", 0, 0, 0, 0, 0, None, None, hinst, None
        )
        self._hwnd = hwnd
        if hwnd:
            self._add_tray_icon(hwnd)
        self._ready.set()

        msg = wintypes.MSG()
        while self._user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            self._user32.TranslateMessage(ctypes.byref(msg))
            self._user32.DispatchMessageW(ctypes.byref(msg))
