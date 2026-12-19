"""跨平台窗口毛玻璃（Acrylic / Mica / KWin Blur）与 Windows 11 原生窗口外观辅助。"""
from __future__ import annotations

import ctypes
import sys
from typing import Optional

from PyQt6.QtWidgets import QApplication, QWidget


_HEADLESS_PLATFORMS = {"offscreen", "minimal", "minimalegl", "vnc"}

# Windows DWM 常量
_DWMWA_USE_IMMERSIVE_DARK_MODE = 20
_DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1 = 19
_DWMWA_WINDOW_CORNER_PREFERENCE = 33
_DWMWA_SYSTEMBACKDROP_TYPE = 38

_DWMWCP_DEFAULT = 0
_DWMWCP_DONOTROUND = 1
_DWMWCP_ROUND = 2

_DWMSBT_AUTO = 0
_DWMSBT_NONE = 1
_DWMSBT_MAINWINDOW = 2       # Mica
_DWMSBT_TRANSIENTWINDOW = 3  # Acrylic（毛玻璃）
_DWMSBT_TABBEDWINDOW = 4     # Mica Alt

_WCA_ACCENT_POLICY = 19
_ACCENT_ENABLE_BLURBEHIND = 3
_ACCENT_ENABLE_ACRYLICBLURBEHIND = 4


def is_headless_platform() -> bool:
    """判断当前 Qt 平台是否为无头渲染（例如 pytest offscreen）。"""
    app = QApplication.instance()
    if app is None:
        return True
    try:
        name = (app.platformName() or "").lower()
    except Exception:
        return True
    return name in _HEADLESS_PLATFORMS


def supports_translucent_window() -> bool:
    """是否允许启用半透明毛玻璃背景。"""
    return not is_headless_platform()


def _win_build_number() -> int:
    if sys.platform != "win32":
        return 0
    try:
        return int(sys.getwindowsversion().build)
    except Exception:
        return 0


def _apply_windows_backdrop(
    hwnd: int,
    *,
    dark: bool,
    mode: str = "acrylic",
    rounded: bool = True,
    tint_abgr: Optional[int] = None,
) -> bool:
    """在 Windows 10/11 上应用 DWM 毛玻璃 / Mica、圆角与深浅色框架。"""
    try:
        dwmapi = ctypes.windll.dwmapi
        user32 = ctypes.windll.user32
    except Exception:
        return False

    class _MARGINS(ctypes.Structure):
        _fields_ = [
            ("cxLeftWidth", ctypes.c_int),
            ("cxRightWidth", ctypes.c_int),
            ("cyTopHeight", ctypes.c_int),
            ("cyBottomHeight", ctypes.c_int),
        ]

    # 1. 同步深/浅色模式给 DWM（控制原生阴影与系统菜单/亚克力色调）
    dark_val = ctypes.c_int(1 if dark else 0)
    res = dwmapi.DwmSetWindowAttribute(
        hwnd,
        _DWMWA_USE_IMMERSIVE_DARK_MODE,
        ctypes.byref(dark_val),
        ctypes.sizeof(dark_val),
    )
    if res != 0:
        dwmapi.DwmSetWindowAttribute(
            hwnd,
            _DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1,
            ctypes.byref(dark_val),
            ctypes.sizeof(dark_val),
        )

    # 2. Windows 11 原生圆角（最大化时取消圆角）
    build = _win_build_number()
    if build >= 22000:
        corner = ctypes.c_int(_DWMWCP_ROUND if rounded else _DWMWCP_DONOTROUND)
        dwmapi.DwmSetWindowAttribute(
            hwnd,
            _DWMWA_WINDOW_CORNER_PREFERENCE,
            ctypes.byref(corner),
            ctypes.sizeof(corner),
        )

    # 3. 扩展玻璃框架覆盖整个客户区
    margins = _MARGINS(-1, -1, -1, -1)
    dwmapi.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(margins))

    # 4. Windows 11 22H2+ 原生 SystemBackdrop（Acrylic / Mica）
    if build >= 22621:
        backdrop_map = {
            "acrylic": _DWMSBT_TRANSIENTWINDOW,
            "mica": _DWMSBT_MAINWINDOW,
            "tabbed": _DWMSBT_TABBEDWINDOW,
            "none": _DWMSBT_NONE,
        }
        backdrop = ctypes.c_int(backdrop_map.get(mode, _DWMSBT_TRANSIENTWINDOW))
        hr = dwmapi.DwmSetWindowAttribute(
            hwnd,
            _DWMWA_SYSTEMBACKDROP_TYPE,
            ctypes.byref(backdrop),
            ctypes.sizeof(backdrop),
        )
        if hr == 0:
            return True

    # 5. 回退：Windows 10 / 早期 Win11 使用 SetWindowCompositionAttribute
    try:
        class _ACCENT_POLICY(ctypes.Structure):
            _fields_ = [
                ("AccentState", ctypes.c_int),
                ("AccentFlags", ctypes.c_int),
                ("GradientColor", ctypes.c_uint32),
                ("AnimationId", ctypes.c_int),
            ]

        class _WINDOWCOMPOSITIONATTRIBDATA(ctypes.Structure):
            _fields_ = [
                ("Attribute", ctypes.c_int),
                ("Data", ctypes.c_void_p),
                ("SizeOfData", ctypes.c_size_t),
            ]

        if tint_abgr is None:
            # 0xAABBGGRR
            tint_abgr = 0xCC1F170F if dark else 0xCCF8F4F0

        accent = _ACCENT_POLICY()
        accent.AccentState = (
            _ACCENT_ENABLE_ACRYLICBLURBEHIND
            if build >= 17134
            else _ACCENT_ENABLE_BLURBEHIND
        )
        accent.AccentFlags = 2  # Draw all borders
        accent.GradientColor = tint_abgr

        data = _WINDOWCOMPOSITIONATTRIBDATA()
        data.Attribute = _WCA_ACCENT_POLICY
        data.Data = ctypes.addressof(accent)
        data.SizeOfData = ctypes.sizeof(accent)

        ok = bool(user32.SetWindowCompositionAttribute(hwnd, ctypes.byref(data)))
        return ok
    except Exception:
        return False


def _apply_x11_kwin_blur(win_id: int) -> bool:
    """在支持 KWin 合成器的 Linux X11 桌面上尝试开启后台模糊。"""
    app = QApplication.instance()
    if app is None or (app.platformName() or "").lower() != "xcb":
        return False
    try:
        x11 = ctypes.cdll.LoadLibrary("libX11.so.6")
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XInternAtom.restype = ctypes.c_ulong
        x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        x11.XChangeProperty.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong,
            ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_int,
        ]
        x11.XFlush.argtypes = [ctypes.c_void_p]
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]

        display = x11.XOpenDisplay(None)
        if not display:
            return False
        try:
            blur_atom = x11.XInternAtom(display, b"_KDE_NET_WM_BLUR_BEHIND_REGION", 0)
            cardinal_atom = x11.XInternAtom(display, b"CARDINAL", 0)
            if not blur_atom or not cardinal_atom:
                return False
            # 空区域表示整窗开启 KWin 毛玻璃模糊
            region = (ctypes.c_ulong * 1)(0)
            # PropModeReplace = 0, format = 32, nelements = 0
            x11.XChangeProperty(
                display,
                ctypes.c_ulong(win_id),
                blur_atom,
                cardinal_atom,
                32,
                0,
                ctypes.byref(region),
                0,
            )
            x11.XFlush(display)
            return True
        finally:
            x11.XCloseDisplay(display)
    except Exception:
        return False


def apply_window_backdrop(
    widget: QWidget,
    *,
    dark: bool,
    mode: str = "acrylic",
    rounded: bool = True,
    tint_abgr: Optional[int] = None,
) -> bool:
    """为顶层窗口开启系统级毛玻璃 / 圆角 / 深浅色框架（失败时静默降级）。"""
    if widget is None or is_headless_platform():
        return False
    try:
        win_id = int(widget.winId())
    except Exception:
        return False
    if not win_id:
        return False

    if sys.platform == "win32":
        return _apply_windows_backdrop(
            win_id,
            dark=dark,
            mode=mode,
            rounded=rounded,
            tint_abgr=tint_abgr,
        )
    if sys.platform.startswith("linux"):
        return _apply_x11_kwin_blur(win_id)
    return False
