"""
NetMonitor Desktop APP & Mini Floating Capsule (桌面网络监控中心与极简悬浮窗)
---------------------------------------------------------------------------
特性：
1. 极简桌面悬浮窗 (Mini Widget)：
   - Windows 11 原生硬件圆角 + 始终置顶
   - 「累计用量在前、实时速率在后」防抖动固定槽位布局，数值变化零抖动
   - 6 套精选深浅配色主题（深邃曜石、淡雅素白、莫兰迪青瓷、暖砂羊皮、深海极光、赛博霓虹）实时三端联动
   - HTTP/1.1 Keep-Alive 持久长连接 + 卡死自愈自动拉起后台服务

2. 现代化桌面原生监控中心 APP (Detail Window)：
   - Windows 11 原生标题栏自动浸润着色（与主题无缝融合）
   - 顶部四卡数据看板：累计总用量 + 代理/直连双色分流条在前，实时下行/上行速率 + 36秒实时波形图在后
   - 现代胶囊分段式导航栏（应用消耗排行 / 代理与分流明细 / 实时活跃进程 / 存储与系统设置）+ 实时进程搜索
   - 内置「本地存储文件路径配置」图形化设置页：支持浏览文件/文件夹、SQLite 在线无损迁移历史数据、恢复默认、一键 VACUUM 压缩优化与目录直达
"""

import collections
import ctypes
import ctypes.wintypes as wt
import http.client
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import tkinter as tk
from tkinter import filedialog, ttk

# 嵌入式/隔离模式的 Python 不会自动把脚本目录加入 sys.path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import nm_config  # noqa: E402
import nm_windows  # noqa: E402

# 确保附加到用户交互式默认桌面 (WinSta0\Default)，防止在受限桌面或后台环境中隐形
if os.name == "nt":
    try:
        user32 = ctypes.windll.user32
        hdesk = user32.OpenDesktopW("Default", 0, False, 0x01FF)
        if hdesk:
            user32.SetThreadDesktop(hdesk)
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

# 基础配置与文件路径（端口、数据目录与 monitor.py 共用 nm_config）
BASE_DIR = nm_config.APP_DIR
CONFIG_FILE = nm_config.CONFIG_FILE
ICON_FILE = nm_config.ICON_FILE
LOG_FILE = nm_config.WIDGET_LOG
API_MINI_URL = os.environ.get("NETMONITOR_MINI_API", f"http://127.0.0.1:{nm_config.WEB_PORT}/api/mini/stats")
API_FULL_URL = os.environ.get("NETMONITOR_API", f"http://127.0.0.1:{nm_config.WEB_PORT}/api/stats")
IPC_PORT = nm_config.IPC_PORT  # 本地进程间通信端口，用于已运行悬浮窗的即时唤醒与退出控制

# 6 套精选企业级主题配色（同时驱动悬浮窗、Tooltip、桌面 APP 标题栏与全量组件）
THEMES = {
    "dark": {
        "name": "深邃曜石 (默认深色)",
        "short": "深邃曜石",
        "swatch": "#38bdf8",
        "is_light": False,
        "win_bg": "#0b1120",
        "header_bg": "#0f172a",
        "card_bg": "#111c33",
        "card_alt_bg": "#152340",
        "usage_zone_bg": "#162442",
        "input_bg": "#0c1426",
        "pill_bg": "#172542",
        "pill_hover": "#21345c",
        "border": "#1e2e4d",
        "border_subtle": "#17243d",
        "border_hover": "#38bdf8",
        "sep_main": "#253759",
        "sep_sub": "#1b2a47",
        "text_main": "#f8fafc",
        "text_sub": "#94a3b8",
        "text_muted": "#64748b",
        "accent": "#2563eb",
        "accent_hover": "#3b82f6",
        "accent_tint": "#14264a",
        "accent_fg": "#60a5fa",
        "badge_bg": "#13294b",
        "badge_fg": "#38bdf8",
        "tab_track_bg": "#0f172a",
        "tab_fg": "#94a3b8",
        "tab_sel_bg": "#2563eb",
        "tab_sel_fg": "#ffffff",
        "tree_bg": "#111c33",
        "tree_even_bg": "#14213b",
        "tree_fg": "#e2e8f0",
        "tree_head_bg": "#162440",
        "tree_head_fg": "#94a3b8",
        "bar_track": "#1e2e4d",
        "scroll_thumb": "#2a3e63",
        "scroll_hover": "#3b5687",
        "c_today": "#fbbf24",
        "c_today_bar": "#f59e0b",
        "c_proxy": "#818cf8",
        "c_proxy_bar": "#6366f1",
        "c_direct": "#34d399",
        "c_direct_bar": "#10b981",
        "c_down": "#34d399",
        "c_down_fill": "#133633",
        "c_up": "#38bdf8",
        "c_up_fill": "#122f47",
        "c_speed_val": "#f1f5f9",
        "c_danger": "#f87171",
    },
    "light": {
        "name": "淡雅素白 (清爽浅色)",
        "short": "淡雅素白",
        "swatch": "#2563eb",
        "is_light": True,
        "win_bg": "#f3f6fa",
        "header_bg": "#ffffff",
        "card_bg": "#ffffff",
        "card_alt_bg": "#f8fafc",
        "usage_zone_bg": "#eef5ff",
        "input_bg": "#f8fafc",
        "pill_bg": "#eef2f7",
        "pill_hover": "#e2e8f0",
        "border": "#dce4ee",
        "border_subtle": "#e7edf5",
        "border_hover": "#2563eb",
        "sep_main": "#d3dde8",
        "sep_sub": "#e5ebf3",
        "text_main": "#111827",
        "text_sub": "#4b5563",
        "text_muted": "#6b7280",
        "accent": "#2563eb",
        "accent_hover": "#1d4ed8",
        "accent_tint": "#e8f0fe",
        "accent_fg": "#1d4ed8",
        "badge_bg": "#e8f0fe",
        "badge_fg": "#1d4ed8",
        "tab_track_bg": "#e9eef5",
        "tab_fg": "#4b5563",
        "tab_sel_bg": "#ffffff",
        "tab_sel_fg": "#1d4ed8",
        "tree_bg": "#ffffff",
        "tree_even_bg": "#f8fafc",
        "tree_fg": "#1f2937",
        "tree_head_bg": "#f4f7fb",
        "tree_head_fg": "#4b5563",
        "bar_track": "#e5ebf3",
        "scroll_thumb": "#cbd5e1",
        "scroll_hover": "#94a3b8",
        "c_today": "#d97706",
        "c_today_bar": "#f59e0b",
        "c_proxy": "#4f46e5",
        "c_proxy_bar": "#6366f1",
        "c_direct": "#059669",
        "c_direct_bar": "#10b981",
        "c_down": "#059669",
        "c_down_fill": "#dff5ec",
        "c_up": "#0284c7",
        "c_up_fill": "#dff1fb",
        "c_speed_val": "#111827",
        "c_danger": "#dc2626",
    },
    "morandi": {
        "name": "莫兰迪青瓷 (温润护眼)",
        "short": "莫兰迪青瓷",
        "swatch": "#2e8b6e",
        "is_light": True,
        "win_bg": "#ebf0ea",
        "header_bg": "#f7faf6",
        "card_bg": "#f7faf6",
        "card_alt_bg": "#eff4ee",
        "usage_zone_bg": "#e0eadf",
        "input_bg": "#f0f5ef",
        "pill_bg": "#e2ebe0",
        "pill_hover": "#d4e2d1",
        "border": "#c9d8c6",
        "border_subtle": "#d8e4d6",
        "border_hover": "#2e8b6e",
        "sep_main": "#bdd0ba",
        "sep_sub": "#d5e2d2",
        "text_main": "#1b2b20",
        "text_sub": "#47604f",
        "text_muted": "#667f6e",
        "accent": "#2e8b6e",
        "accent_hover": "#24735a",
        "accent_tint": "#d9ece4",
        "accent_fg": "#1f6f54",
        "badge_bg": "#d9ece4",
        "badge_fg": "#1f6f54",
        "tab_track_bg": "#dfeae0",
        "tab_fg": "#47604f",
        "tab_sel_bg": "#f7faf6",
        "tab_sel_fg": "#1f6f54",
        "tree_bg": "#f7faf6",
        "tree_even_bg": "#eef4ed",
        "tree_fg": "#1b2b20",
        "tree_head_bg": "#e6efe4",
        "tree_head_fg": "#385240",
        "bar_track": "#d8e4d6",
        "scroll_thumb": "#b5c9b2",
        "scroll_hover": "#8fae8b",
        "c_today": "#b45309",
        "c_today_bar": "#d97706",
        "c_proxy": "#4338ca",
        "c_proxy_bar": "#6366f1",
        "c_direct": "#047857",
        "c_direct_bar": "#10b981",
        "c_down": "#047857",
        "c_down_fill": "#d7eee5",
        "c_up": "#0369a1",
        "c_up_fill": "#d9ebf5",
        "c_speed_val": "#1b2b20",
        "c_danger": "#b91c1c",
    },
    "warm": {
        "name": "暖砂羊皮 (柔和复古)",
        "short": "暖砂羊皮",
        "swatch": "#b45309",
        "is_light": True,
        "win_bg": "#f1ece3",
        "header_bg": "#fbf8f2",
        "card_bg": "#fbf8f2",
        "card_alt_bg": "#f4efe5",
        "usage_zone_bg": "#eee5d5",
        "input_bg": "#f6f1e7",
        "pill_bg": "#ebe3d3",
        "pill_hover": "#dfd4c0",
        "border": "#d9ceba",
        "border_subtle": "#e6ddcc",
        "border_hover": "#b45309",
        "sep_main": "#d1c4ae",
        "sep_sub": "#e4dac7",
        "text_main": "#292524",
        "text_sub": "#57534e",
        "text_muted": "#78716c",
        "accent": "#b45309",
        "accent_hover": "#92400e",
        "accent_tint": "#f5e6d0",
        "accent_fg": "#9a3412",
        "badge_bg": "#f5e6d0",
        "badge_fg": "#9a3412",
        "tab_track_bg": "#e9e0cf",
        "tab_fg": "#57534e",
        "tab_sel_bg": "#fbf8f2",
        "tab_sel_fg": "#9a3412",
        "tree_bg": "#fbf8f2",
        "tree_even_bg": "#f4efe6",
        "tree_fg": "#292524",
        "tree_head_bg": "#ede6d8",
        "tree_head_fg": "#44403c",
        "bar_track": "#e3d9c6",
        "scroll_thumb": "#cbbda4",
        "scroll_hover": "#ad9c80",
        "c_today": "#b45309",
        "c_today_bar": "#d97706",
        "c_proxy": "#4f46e5",
        "c_proxy_bar": "#6366f1",
        "c_direct": "#0f766e",
        "c_direct_bar": "#14b8a6",
        "c_down": "#15803d",
        "c_down_fill": "#dff1e3",
        "c_up": "#0369a1",
        "c_up_fill": "#ddecf4",
        "c_speed_val": "#292524",
        "c_danger": "#b91c1c",
    },
    "ocean": {
        "name": "深海极光 (科技蓝调)",
        "short": "深海极光",
        "swatch": "#0ea5e9",
        "is_light": False,
        "win_bg": "#061322",
        "header_bg": "#0a1d33",
        "card_bg": "#0c223b",
        "card_alt_bg": "#102a47",
        "usage_zone_bg": "#113052",
        "input_bg": "#07182b",
        "pill_bg": "#122f50",
        "pill_hover": "#1a416e",
        "border": "#193f69",
        "border_subtle": "#123254",
        "border_hover": "#38bdf8",
        "sep_main": "#1d4a7a",
        "sep_sub": "#14365c",
        "text_main": "#f0f9ff",
        "text_sub": "#8fd4fb",
        "text_muted": "#588eb8",
        "accent": "#0284c7",
        "accent_hover": "#0ea5e9",
        "accent_tint": "#0f3357",
        "accent_fg": "#38bdf8",
        "badge_bg": "#0f3357",
        "badge_fg": "#38bdf8",
        "tab_track_bg": "#091a2e",
        "tab_fg": "#7dd3fc",
        "tab_sel_bg": "#0284c7",
        "tab_sel_fg": "#ffffff",
        "tree_bg": "#0c223b",
        "tree_even_bg": "#0f2947",
        "tree_fg": "#e0f2fe",
        "tree_head_bg": "#123052",
        "tree_head_fg": "#93c5fd",
        "bar_track": "#16385e",
        "scroll_thumb": "#1f4e80",
        "scroll_hover": "#2b67a6",
        "c_today": "#fde047",
        "c_today_bar": "#eab308",
        "c_proxy": "#a5b4fc",
        "c_proxy_bar": "#818cf8",
        "c_direct": "#2dd4bf",
        "c_direct_bar": "#14b8a6",
        "c_down": "#34d399",
        "c_down_fill": "#0d3839",
        "c_up": "#38bdf8",
        "c_up_fill": "#0d3654",
        "c_speed_val": "#f0f9ff",
        "c_danger": "#fb7185",
    },
    "cyber": {
        "name": "赛博霓虹 (暗紫流光)",
        "short": "赛博霓虹",
        "swatch": "#d946ef",
        "is_light": False,
        "win_bg": "#0e081c",
        "header_bg": "#160d2b",
        "card_bg": "#1a1033",
        "card_alt_bg": "#211540",
        "usage_zone_bg": "#26164a",
        "input_bg": "#120a24",
        "pill_bg": "#27184a",
        "pill_hover": "#362166",
        "border": "#382266",
        "border_subtle": "#2a194f",
        "border_hover": "#e879f9",
        "sep_main": "#44297a",
        "sep_sub": "#2d1b54",
        "text_main": "#faf5ff",
        "text_sub": "#c4b5fd",
        "text_muted": "#8e73c7",
        "accent": "#9333ea",
        "accent_hover": "#a855f7",
        "accent_tint": "#2e1759",
        "accent_fg": "#e879f9",
        "badge_bg": "#2e1759",
        "badge_fg": "#e879f9",
        "tab_track_bg": "#130b26",
        "tab_fg": "#c4b5fd",
        "tab_sel_bg": "#9333ea",
        "tab_sel_fg": "#ffffff",
        "tree_bg": "#1a1033",
        "tree_even_bg": "#20143d",
        "tree_fg": "#f3e8ff",
        "tree_head_bg": "#26184a",
        "tree_head_fg": "#d8b4fe",
        "bar_track": "#321f5c",
        "scroll_thumb": "#482c82",
        "scroll_hover": "#623db0",
        "c_today": "#facc15",
        "c_today_bar": "#eab308",
        "c_proxy": "#e879f9",
        "c_proxy_bar": "#d946ef",
        "c_direct": "#2dd4bf",
        "c_direct_bar": "#14b8a6",
        "c_down": "#4ade80",
        "c_down_fill": "#193634",
        "c_up": "#38bdf8",
        "c_up_fill": "#182d4f",
        "c_speed_val": "#faf5ff",
        "c_danger": "#fb7185",
    },
}

THEME_ORDER = ["dark", "light", "morandi", "warm", "ocean", "cyber"]


def get_theme(theme_key):
    return THEMES.get(theme_key, THEMES["dark"])


def _hex_to_colorref(hex_color):
    """将 #RRGGBB 转换为 Win32 COLORREF (0x00BBGGRR)"""
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return (b << 16) | (g << 8) | r


def apply_win11_dwm(tk_win, th, is_capsule=False):
    """调用 Windows 11 DWM API 为原生窗口施加圆角及与主题无缝融合的标题栏配色"""
    if os.name != "nt":
        return
    try:
        tk_win.update_idletasks()
        hwnd = int(tk_win.wm_frame(), 16) if hasattr(tk_win, "wm_frame") and not is_capsule else tk_win.winfo_id()
        dwmapi = ctypes.windll.dwmapi
        if is_capsule:
            # DWMWCP_ROUNDSMALL = 3（极简悬浮条精致微圆角）
            pref = ctypes.c_int(3)
            dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
            return

        # 标题栏暗黑/浅色模式
        dark_flag = ctypes.c_int(0 if th.get("is_light") else 1)
        dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark_flag), ctypes.sizeof(dark_flag))
        # 标题栏背景色（与 Header 无缝融合）
        cap_color = ctypes.c_int(_hex_to_colorref(th["header_bg"]))
        dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(cap_color), ctypes.sizeof(cap_color))
        # 标题栏文字色
        txt_color = ctypes.c_int(_hex_to_colorref(th["text_main"]))
        dwmapi.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(txt_color), ctypes.sizeof(txt_color))
        # 窗口边框色
        brd_color = ctypes.c_int(_hex_to_colorref(th["border"]))
        dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(brd_color), ctypes.sizeof(brd_color))
        # DWMWCP_ROUND = 2
        pref = ctypes.c_int(2)
        dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
    except Exception:
        pass


def log_event(msg):
    """记录运行时关键诊断日志到 mini_widget.log（超过 512KB 自动截断保留最新部分）"""
    try:
        nm_config.ensure_data_dir()
        t = time.strftime("%Y-%m-%d %H:%M:%S")
        if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > 512 * 1024:
            try:
                with open(LOG_FILE, "r", encoding="utf-8", errors="replace") as rf:
                    tail = rf.readlines()[-300:]
                with open(LOG_FILE, "w", encoding="utf-8") as wf:
                    wf.writelines(tail)
            except Exception:
                pass
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"[{t}] [PID:{os.getpid()}] {msg}\n")
    except Exception:
        pass


DEFAULT_CONFIG = {
    "x": None,
    "y": None,
    "layout": "horizontal",
    "height_mode": "compact",
    "theme": "dark",
    "topmost": True,
    "locked": False,
    "alpha": 0.95
}


def load_config():
    cfg = DEFAULT_CONFIG.copy()
    saved = nm_config.load_json_config()
    if isinstance(saved, dict):
        for k in DEFAULT_CONFIG:
            if k in saved:
                cfg[k] = saved[k]
    if cfg.get("theme") not in THEMES:
        cfg["theme"] = "dark"
    return cfg


def save_config(cfg):
    """原子写入 UI 配置，严格保留磁盘上由后端管理的 db_file / launch_with_widget 字段"""
    try:
        ui_keys = ("x", "y", "layout", "height_mode", "theme", "topmost", "locked", "alpha")
        updates = {k: cfg[k] for k in ui_keys if k in cfg}
        nm_config.update_json_config(updates)
    except Exception:
        pass


def read_local_autostart_fallback():
    """读取本地开机自启快捷方式与悬浮窗启动偏好作为初始状态回退"""
    try:
        return nm_windows.get_autostart_info()
    except Exception:
        return {
            "autostart_enabled": False,
            "launch_with_widget": True,
            "shortcut_path": "",
            "supported": nm_config.IS_WINDOWS
        }


def format_speed(bps):
    """格式化网络速率 (bps = 字节/秒)"""
    if bps is None or bps < 0:
        bps = 0
    if bps < 1024:
        return f"{bps:.0f} B/s"
    elif bps < 1024 * 1024:
        return f"{bps / 1024:.1f} KB/s"
    elif bps < 1024 * 1024 * 1024:
        return f"{bps / (1024 * 1024):.2f} MB/s"
    else:
        return f"{bps / (1024 * 1024 * 1024):.2f} GB/s"


def format_bytes(b):
    """格式化累计流量"""
    if b is None or b < 0:
        b = 0
    if b < 1024 * 1024:
        return f"{b / 1024:.1f} KB"
    elif b < 1024 * 1024 * 1024:
        return f"{b / (1024 * 1024):.2f} MB"
    else:
        return f"{b / (1024 * 1024 * 1024):.2f} GB"


def format_bytes_short(b):
    """紧凑格式化流量"""
    if b is None or b < 0:
        b = 0
    if b < 1024 * 1024:
        return f"{b / 1024:.0f} KB"
    elif b < 1024 * 1024 * 1024:
        return f"{b / (1024 * 1024):.1f} MB"
    else:
        return f"{b / (1024 * 1024 * 1024):.2f} GB"


def make_pct_bar(pct, width=5):
    """生成表格用的精致紧凑占比条文本（绝不超宽裁切）"""
    try:
        p = max(0.0, min(100.0, float(pct)))
    except Exception:
        p = 0.0
    filled = int(round(p / 100.0 * width))
    if p > 0.5 and filled == 0:
        filled = 1
    return f"{'■' * filled}{'▫' * (width - filled)} {p:4.1f}%"


def open_url_on_default_desktop(url):
    """在用户交互桌面 (WinSta0\\Default) 上可靠打开浏览器 URL"""
    log_event(f"正在打开网页看板: {url}")
    if os.name == "nt":
        try:
            import winreg
            cmd_template = None
            try:
                with winreg.OpenKey(
                    winreg.HKEY_CURRENT_USER,
                    r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\http\UserChoice"
                ) as k:
                    prog_id, _ = winreg.QueryValueEx(k, "ProgId")
                with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"{prog_id}\shell\open\command") as k2:
                    cmd_template, _ = winreg.QueryValueEx(k2, "")
            except Exception:
                pass

            if cmd_template:
                exe_path = None
                if cmd_template.startswith('"'):
                    end_q = cmd_template.find('"', 1)
                    if end_q > 1:
                        exe_path = cmd_template[1:end_q]
                else:
                    exe_path = cmd_template.split()[0]

                if exe_path and os.path.exists(exe_path):
                    cmd_line = f'"{exe_path}" "{url}"'
                else:
                    cmd_line = f'cmd.exe /c start "" "{url}"'
            else:
                cmd_line = f'cmd.exe /c start "" "{url}"'

            class STARTUPINFOW(ctypes.Structure):
                _fields_ = [
                    ("cb", wt.DWORD), ("lpReserved", wt.LPWSTR), ("lpDesktop", wt.LPWSTR),
                    ("lpTitle", wt.LPWSTR), ("dwX", wt.DWORD), ("dwY", wt.DWORD),
                    ("dwXSize", wt.DWORD), ("dwYSize", wt.DWORD), ("dwXCountChars", wt.DWORD),
                    ("dwYCountChars", wt.DWORD), ("dwFillAttribute", wt.DWORD),
                    ("dwFlags", wt.DWORD), ("wShowWindow", wt.WORD), ("cbReserved2", wt.WORD),
                    ("lpReserved2", ctypes.POINTER(wt.BYTE)), ("hStdInput", wt.HANDLE),
                    ("hStdOutput", wt.HANDLE), ("hStdError", wt.HANDLE),
                ]

            class PROCESS_INFORMATION(ctypes.Structure):
                _fields_ = [
                    ("hProcess", wt.HANDLE), ("hThread", wt.HANDLE),
                    ("dwProcessId", wt.DWORD), ("dwThreadId", wt.DWORD),
                ]

            si = STARTUPINFOW()
            si.cb = ctypes.sizeof(si)
            si.lpDesktop = "WinSta0\\Default"
            pi = PROCESS_INFORMATION()
            buf = ctypes.create_unicode_buffer(cmd_line)
            ok = ctypes.windll.kernel32.CreateProcessW(
                None, buf, None, None, False, 0, None, None, ctypes.byref(si), ctypes.byref(pi)
            )
            if ok:
                ctypes.windll.kernel32.CloseHandle(pi.hThread)
                ctypes.windll.kernel32.CloseHandle(pi.hProcess)
                log_event(f"CreateProcessW(WinSta0\\Default) 成功拉起浏览器: {cmd_line}")
                return
        except Exception as e:
            log_event(f"CreateProcessW 打开浏览器异常，回退 startfile: {e}")

    try:
        os.startfile(url)
    except Exception:
        webbrowser.open(url)


def open_path_in_explorer(file_path):
    """在文件资源管理器中打开并定位到数据库文件"""
    if not file_path:
        return
    try:
        abs_p = os.path.abspath(file_path)
        if os.name == "nt":
            if os.path.exists(abs_p):
                subprocess.Popen(["explorer.exe", f"/select,{abs_p}"])
            else:
                d = os.path.dirname(abs_p)
                if os.path.exists(d):
                    subprocess.Popen(["explorer.exe", d])
        else:
            webbrowser.open(os.path.dirname(abs_p))
    except Exception as e:
        log_event(f"打开目录失败: {e}")


_last_backend_launch_time = 0
_last_backend_heal_time = 0


def parse_api_endpoint(url):
    """解析 API 地址为 (host, port, path_and_query)"""
    u = urllib.parse.urlparse(url)
    host = u.hostname or "127.0.0.1"
    port = u.port or (443 if u.scheme == "https" else nm_config.WEB_PORT)
    path = u.path or "/"
    if u.query:
        path = f"{path}?{u.query}"
    return host, port, path


def is_tcp_port_open(host, port, timeout=0.35):
    """快速检测本地端口是否在监听（短超时，避免 127.0.0.1 拒绝等待 2s）"""
    try:
        s = socket.create_connection((host, port), timeout=timeout)
        s.close()
        return True
    except Exception:
        return False


def check_backend_health(host, port, timeout=1.2):
    """直接经本地环回检测后台 HTTP 服务健康状态（不经过系统代理）"""
    conn = None
    try:
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
        conn.request("GET", "/api/health")
        resp = conn.getresponse()
        resp.read()
        return resp.status == 200
    except Exception:
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def get_active_api_endpoints():
    """动态解析当前后端服务的 (host, port, path) 候选列表（自动追踪端口顺延回退）"""
    env_mini = os.environ.get("NETMONITOR_MINI_API", "").strip()
    env_full = os.environ.get("NETMONITOR_API", "").strip()
    if env_mini or env_full:
        out = []
        if env_mini:
            out.append(parse_api_endpoint(env_mini))
        if env_full:
            out.append(parse_api_endpoint(env_full))
        return tuple(out)
    ports = []
    for p in (nm_config.active_web_port(), nm_config.WEB_PORT):
        if p and p not in ports:
            ports.append(p)
    endpoints = []
    for p in ports:
        endpoints.append(("127.0.0.1", p, "/api/mini/stats"))
        endpoints.append(("127.0.0.1", p, "/api/stats"))
    return tuple(endpoints)


def backend_api_request(method, path, payload=None, timeout=15.0):
    """向本地 monitor.py 发起直连 JSON API 请求（携带 X-NetMonitor 同源头，自动发现实际端口）"""
    host, port, _ = get_active_api_endpoints()[0]
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        headers = {
            "User-Agent": "NetMonitorMini/2.0",
            "X-NetMonitor": "1",
            "Origin": f"http://{host}:{port}",
        }
        body = None
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw) if raw else {}
        return resp.status, data
    finally:
        try:
            conn.close()
        except Exception:
            pass


def launch_backend_if_needed(force_heal=False):
    """如果 NetMonitor 后台采集服务未运行或已卡死，自动拉起或自愈重启 monitor.py"""
    global _last_backend_launch_time, _last_backend_heal_time
    now = time.time()
    if force_heal:
        if now - _last_backend_heal_time < 15.0:
            return
        _last_backend_heal_time = now
    else:
        if now - _last_backend_launch_time < 8.0:
            return
    _last_backend_launch_time = now

    checked = set()
    for host, port, _ in get_active_api_endpoints():
        if (host, port) in checked:
            continue
        checked.add((host, port))
        if check_backend_health(host, port, timeout=1.0):
            return

    monitor_py = os.path.join(BASE_DIR, "monitor.py")
    if not os.path.exists(monitor_py):
        return

    python_exe = sys.executable
    pythonw_candidate = os.path.join(os.path.dirname(python_exe), "pythonw.exe")
    target_exe = pythonw_candidate if os.path.exists(pythonw_candidate) else python_exe
    flags = 0x08000000 if os.name == "nt" else 0

    if force_heal:
        try:
            log_event("检测到后台服务持续无响应，正在执行自愈清理旧 monitor.py...")
            subprocess.run(
                [target_exe, monitor_py, "--stop"],
                cwd=BASE_DIR,
                creationflags=flags,
                capture_output=True,
                timeout=5
            )
            time.sleep(0.4)
        except Exception as e:
            log_event(f"清理卡死 monitor.py 异常: {e}")

    try:
        subprocess.Popen([target_exe, monitor_py], cwd=BASE_DIR, creationflags=flags)
        log_event("检测到后台监控服务未响应，已自动拉起 monitor.py 采集服务")
    except Exception as e:
        log_event(f"自动拉起 monitor.py 异常: {e}")


def bring_window_to_foreground(tk_win, is_pinned=False):
    """强制将 Tkinter 窗口置于 Windows 最前台激活并获取焦点"""
    try:
        tk_win.deiconify()
        tk_win.lift()
        if os.name == "nt":
            try:
                hwnd = int(tk_win.wm_frame(), 16) if hasattr(tk_win, "wm_frame") else tk_win.winfo_id()
                ctypes.windll.user32.ShowWindow(hwnd, 9)
                ctypes.windll.user32.SetForegroundWindow(hwnd)
                ctypes.windll.user32.BringWindowToTop(hwnd)
            except Exception as e:
                log_event(f"bring_window_to_foreground win32 error: {e}")
        tk_win.attributes("-topmost", True)
        if not is_pinned:
            def restore_topmost():
                if tk_win.winfo_exists() and not getattr(tk_win, "is_pinned", False):
                    try:
                        tk_win.attributes("-topmost", False)
                    except Exception:
                        pass
            tk_win.after(350, restore_topmost)
        tk_win.focus_force()
    except Exception as e:
        log_event(f"bring_window_to_foreground error: {e}")


def draw_rounded_rect(canvas, x1, y1, x2, y2, r, **kwargs):
    """在 Canvas 上绘制平滑圆角矩形"""
    r = max(1, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    points = [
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
    return canvas.create_polygon(points, smooth=True, **kwargs)


class Tooltip:
    """随主题自动变色的现代悬停提示窗"""
    def __init__(self, app):
        self.app = app
        self.root = app.root
        self.tw = None
        self.after_id = None

    def schedule(self, text_getter, event):
        self.cancel()
        x, y = event.x_root + 14, event.y_root + 16
        self.after_id = self.root.after(320, lambda: self.show(text_getter(), x, y))

    def show(self, text, x, y):
        if not text or self.tw:
            return
        th = get_theme(self.app.cfg.get("theme", "dark"))
        self.tw = tw = tk.Toplevel(self.root)
        tw.wm_overrideredirect(True)
        tw.wm_attributes("-topmost", True)
        tw.geometry(f"+{x}+{y}")

        outer = tk.Frame(tw, bg=th["border_hover"], padx=1, pady=1)
        outer.pack(fill="both", expand=True)
        frame = tk.Frame(outer, bg=th["card_bg"])
        frame.pack(fill="both", expand=True)
        lbl = tk.Label(
            frame,
            text=text,
            justify="left",
            bg=th["card_bg"],
            fg=th["text_main"],
            font=("Microsoft YaHei UI", 9),
            padx=12,
            pady=9
        )
        lbl.pack()
        apply_win11_dwm(tw, th, is_capsule=True)

    def hide(self):
        self.cancel()
        if self.tw:
            try:
                self.tw.destroy()
            except Exception:
                pass
            self.tw = None

    def cancel(self):
        if self.after_id:
            try:
                self.root.after_cancel(self.after_id)
            except Exception:
                pass
            self.after_id = None


class SparklineCanvas(tk.Canvas):
    """实时网速微型波形图组件（支持自动平滑缩放与主题变色）"""
    def __init__(self, parent, height=28, **kwargs):
        kwargs.setdefault("width", 10)
        super().__init__(parent, height=height, highlightthickness=0, bd=0, **kwargs)
        self._values = []
        self._line_color = "#34d399"
        self._fill_color = "#133633"
        self._grid_color = "#1e2e4d"
        self.bind("<Configure>", lambda e: self.redraw())

    def set_colors(self, bg, line_color, fill_color, grid_color):
        self.configure(bg=bg)
        self._line_color = line_color
        self._fill_color = fill_color
        self._grid_color = grid_color
        self.redraw()

    def update_values(self, values):
        self._values = list(values)
        self.redraw()

    def redraw(self):
        self.delete("all")
        w = max(self.winfo_width(), 60)
        h = max(self.winfo_height(), 22)
        # 底部微弱基线
        self.create_line(0, h - 2, w, h - 2, fill=self._grid_color, width=1)
        self.create_line(0, h // 2, w, h // 2, fill=self._grid_color, width=1, dash=(2, 4))

        vals = self._values
        if len(vals) < 2:
            return
        max_v = max(max(vals), 8 * 1024)  # 最低基线 8 KB/s，避免极小噪声拉满画布
        n = len(vals)
        step = w / max(n - 1, 1)
        pad_top = 3
        usable_h = h - pad_top - 3

        pts = []
        for idx, v in enumerate(vals):
            x = idx * step
            y = h - 2 - (min(max(v, 0), max_v) / max_v) * usable_h
            pts.append((x, y))

        # 填充面积
        poly = [0, h - 2]
        for x, y in pts:
            poly.extend([x, y])
        poly.extend([w, h - 2])
        self.create_polygon(poly, fill=self._fill_color, outline="")

        # 顶层折线
        line_coords = []
        for x, y in pts:
            line_coords.extend([x, y])
        self.create_line(line_coords, fill=self._line_color, width=1.8, smooth=True)


class SplitBarCanvas(tk.Canvas):
    """代理 / 直连 双色圆角占比条"""
    def __init__(self, parent, height=10, **kwargs):
        kwargs.setdefault("width", 10)
        super().__init__(parent, height=height, highlightthickness=0, bd=0, **kwargs)
        self._proxy_pct = 0.0
        self._direct_pct = 0.0
        self._track_color = "#1e2e4d"
        self._proxy_color = "#6366f1"
        self._direct_color = "#10b981"
        self.bind("<Configure>", lambda e: self.redraw())

    def set_colors(self, bg, track_color, proxy_color, direct_color):
        self.configure(bg=bg)
        self._track_color = track_color
        self._proxy_color = proxy_color
        self._direct_color = direct_color
        self.redraw()

    def set_ratio(self, proxy_pct, direct_pct):
        self._proxy_pct = max(0.0, min(100.0, proxy_pct))
        self._direct_pct = max(0.0, min(100.0, direct_pct))
        self.redraw()

    def redraw(self):
        self.delete("all")
        w = max(self.winfo_width(), 40)
        h = max(self.winfo_height(), 8)
        r = h / 2
        draw_rounded_rect(self, 0, 1, w, h - 1, r, fill=self._track_color, outline="")
        tot = self._proxy_pct + self._direct_pct
        if tot <= 0:
            return
        pw = max(0, int(round((self._proxy_pct / 100.0) * w)))
        dw = w - pw
        if pw > 2:
            draw_rounded_rect(self, 0, 1, min(w, pw + (2 if dw > 2 else 0)), h - 1, r, fill=self._proxy_color, outline="")
        if dw > 2:
            x_start = pw + (2 if pw > 2 else 0)
            if w - x_start > 2:
                draw_rounded_rect(self, x_start, 1, w, h - 1, r, fill=self._direct_color, outline="")


class FlatButton(tk.Label):
    """现代扁平悬浮按钮（替代老旧的 3D 凸起原生 Tk Button）"""
    def __init__(self, parent, text, command=None, padx=12, pady=5, font=("Microsoft YaHei UI", 9), **kwargs):
        super().__init__(parent, text=text, padx=padx, pady=pady, font=font, cursor="hand2", **kwargs)
        self._command = command
        self._bg_normal = "#172542"
        self._bg_hover = "#21345c"
        self._fg_normal = "#f8fafc"
        self._fg_hover = "#ffffff"
        self._disabled = False
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonRelease-1>", self._on_click)

    def set_palette(self, bg, hover_bg, fg, hover_fg=None, border_color=None):
        self._bg_normal = bg
        self._bg_hover = hover_bg
        self._fg_normal = fg
        self._fg_hover = hover_fg or fg
        kw = {"bg": bg, "fg": fg}
        if border_color is not None:
            kw["highlightthickness"] = 1
            kw["highlightbackground"] = border_color
        self.configure(**kw)

    def set_disabled(self, disabled):
        self._disabled = bool(disabled)
        self.configure(cursor="arrow" if self._disabled else "hand2")

    def _on_enter(self, _e):
        if not self._disabled:
            self.configure(bg=self._bg_hover, fg=self._fg_hover)

    def _on_leave(self, _e):
        self.configure(bg=self._bg_normal, fg=self._fg_normal)

    def _on_click(self, _e):
        if not self._disabled and self._command:
            self._command()


class ModernTable(tk.Frame):
    """支持真像素级双色圆角进度条、奖牌徽章、分色指标与丝滑滚轮的高质感 Canvas 表格"""
    ROW_H = 34
    HEAD_H = 36

    def __init__(self, parent, columns, **kwargs):
        """
        columns: list of (key, title, min_width, stretch, anchor, col_type)
        col_type: 'rank' | 'text_bold' | 'total' | 'proxy' | 'direct' | 'down' | 'up' | 'route_pill' | 'pct_bar'
        """
        super().__init__(parent, **kwargs)
        self.columns = columns
        self.rows = []
        self.theme = THEMES["dark"]
        self.hover_idx = -1
        self.selected_key = None
        self._last_render_key = None
        self._body_w = 880

        # 顶部固定表头
        self.header_canvas = tk.Canvas(self, height=self.HEAD_H, highlightthickness=0, bd=0)
        self.header_canvas.pack(side="top", fill="x")
        self.header_sep = tk.Frame(self, height=1)
        self.header_sep.pack(side="top", fill="x")

        # 主体滚动区
        self.body_wrap = tk.Frame(self)
        self.body_wrap.pack(fill="both", expand=True)

        self.body_canvas = tk.Canvas(self.body_wrap, highlightthickness=0, bd=0)
        self.scrollbar = ttk.Scrollbar(
            self.body_wrap, orient="vertical", command=self.body_canvas.yview, style="Modern.Vertical.TScrollbar"
        )
        self.body_canvas.configure(yscrollcommand=self.scrollbar.set)
        self.body_canvas.pack(side="left", fill="both", expand=True)
        self.scrollbar.pack(side="right", fill="y")

        self.body_canvas.bind("<Configure>", self._on_resize)
        self.body_canvas.bind("<Motion>", self._on_motion)
        self.body_canvas.bind("<Leave>", self._on_leave)
        self.body_canvas.bind("<Button-1>", self._on_click)
        self.body_canvas.bind("<Enter>", self._bind_wheel)

    def _bind_wheel(self, _e):
        self.body_canvas.bind_all("<MouseWheel>", self._on_mousewheel)

    def _on_leave(self, _e):
        try:
            self.body_canvas.unbind_all("<MouseWheel>")
        except Exception:
            pass
        if self.hover_idx != -1:
            self.hover_idx = -1
            self._redraw_body(force=True)

    def _on_mousewheel(self, event):
        if not self.rows:
            return
        total_h = len(self.rows) * self.ROW_H
        vis_h = max(self.body_canvas.winfo_height(), 1)
        if total_h <= vis_h:
            return
        delta = int(-1 * (event.delta / 120)) * 2
        self.body_canvas.yview_scroll(delta, "units")

    def _on_resize(self, event):
        new_w = max(event.width, 300)
        if abs(new_w - self._body_w) >= 2:
            self._body_w = new_w
            self._redraw_header()
            self._redraw_body(force=True)

    def _on_motion(self, event):
        if not self.rows:
            return
        y = self.body_canvas.canvasy(event.y)
        idx = int(y // self.ROW_H)
        if idx < 0 or idx >= len(self.rows):
            idx = -1
        if idx != self.hover_idx:
            self.hover_idx = idx
            self._redraw_body(force=True)

    def _on_click(self, event):
        if not self.rows:
            return
        y = self.body_canvas.canvasy(event.y)
        idx = int(y // self.ROW_H)
        if 0 <= idx < len(self.rows):
            rk = self.rows[idx].get("_key")
            self.selected_key = None if self.selected_key == rk else rk
            self._redraw_body(force=True)

    def set_theme(self, th):
        self.theme = th
        self.configure(bg=th["tree_bg"])
        self.body_wrap.configure(bg=th["tree_bg"])
        self.header_canvas.configure(bg=th["tree_head_bg"])
        self.header_sep.configure(bg=th["border_subtle"])
        self.body_canvas.configure(bg=th["tree_bg"])
        self._redraw_header()
        self._redraw_body(force=True)

    def set_rows(self, rows):
        self.rows = rows
        if self.hover_idx >= len(rows):
            self.hover_idx = -1
        self._redraw_body(force=False)

    def _compute_col_rects(self, total_w):
        fixed_w = sum(c[2] for c in self.columns if not c[3])
        stretch_cols = [c for c in self.columns if c[3]]
        stretch_min = sum(c[2] for c in stretch_cols)
        extra = max(0, total_w - fixed_w - stretch_min)
        per_extra = extra / len(stretch_cols) if stretch_cols else 0

        rects = []
        x = 0.0
        for col in self.columns:
            w = col[2] + (per_extra if col[3] else 0)
            rects.append((int(round(x)), int(round(x + w)), col))
            x += w
        return rects

    def _redraw_header(self):
        c = self.header_canvas
        th = self.theme
        c.delete("all")
        w = max(self._body_w, 300)
        rects = self._compute_col_rects(w)
        cy = self.HEAD_H // 2
        for x1, x2, (_, title, _, _, anchor, _) in rects:
            if anchor == "center":
                tx = (x1 + x2) // 2
            elif anchor == "e":
                tx = x2 - 12
            else:
                tx = x1 + 12
            c.create_text(
                tx, cy, text=title, anchor=anchor,
                fill=th["tree_head_fg"], font=("Microsoft YaHei UI", 9, "bold")
            )

    @staticmethod
    def _clip_text(text, max_px, avg_char_px=7.2):
        s = str(text or "")
        if max_px <= 20:
            return s
        # 粗略按中文宽字符 2 倍估算，确保长进程/节点名优雅省略而不越列
        cap = max(6, int(max_px / avg_char_px))
        used = 0.0
        out = []
        for ch in s:
            w = 1.85 if ord(ch) > 127 else 1.0
            if used + w > cap:
                return "".join(out).rstrip() + "…"
            out.append(ch)
            used += w
        return s

    def _redraw_body(self, force=False):
        sig = (self._body_w, self.theme.get("short"), self.hover_idx, self.selected_key, repr(self.rows))
        if not force and sig == self._last_render_key:
            return
        self._last_render_key = sig

        c = self.body_canvas
        th = self.theme
        is_light = th.get("is_light", False)
        y_frac = c.yview()[0] if self.rows else 0.0

        c.delete("all")
        w = max(self._body_w, 300)
        total_h = max(len(self.rows) * self.ROW_H, 1)
        c.configure(scrollregion=(0, 0, w, total_h))

        if not self.rows:
            c.create_text(
                w // 2, 70, text="暂无匹配数据",
                fill=th["text_muted"], font=("Microsoft YaHei UI", 9)
            )
            return

        rects = self._compute_col_rects(w)

        for idx, row in enumerate(self.rows):
            y1 = idx * self.ROW_H
            y2 = y1 + self.ROW_H
            cy = (y1 + y2) // 2

            is_sel = (self.selected_key is not None and row.get("_key") == self.selected_key)
            is_hov = (idx == self.hover_idx)
            if is_sel:
                row_bg = th["accent_tint"]
            elif is_hov:
                row_bg = th["pill_bg"]
            else:
                row_bg = th["tree_even_bg"] if idx % 2 == 1 else th["tree_bg"]

            c.create_rectangle(0, y1, w, y2, fill=row_bg, outline="")
            c.create_line(0, y2 - 1, w, y2 - 1, fill=th["border_subtle"], width=1)

            for x1, x2, (col_key, _, _, _, anchor, col_type) in rects:
                val = row.get(col_key, "")
                cell_w = x2 - x1

                if col_type == "rank":
                    cx = (x1 + x2) // 2
                    if val in (1, 2, 3):
                        if val == 1:
                            bg_m, fg_m = ("#fef3c7", "#b45309") if is_light else ("#422a08", "#fbbf24")
                        elif val == 2:
                            bg_m, fg_m = ("#e2e8f0", "#475569") if is_light else ("#25344d", "#cbd5e1")
                        else:
                            bg_m, fg_m = ("#ffedd5", "#c2410c") if is_light else ("#3d2010", "#fb923c")
                        c.create_oval(cx - 10, cy - 10, cx + 10, cy + 10, fill=bg_m, outline="")
                        c.create_text(cx, cy, text=str(val), fill=fg_m, font=("Segoe UI", 8, "bold"))
                    else:
                        c.create_text(cx, cy, text=str(val), fill=th["text_muted"], font=("Consolas", 9))

                elif col_type == "text_bold":
                    clipped = self._clip_text(val, cell_w - 22, avg_char_px=7.5)
                    c.create_text(
                        x1 + 12, cy, text=clipped, anchor="w",
                        fill=th["accent_fg"] if is_sel else th["text_main"],
                        font=("Microsoft YaHei UI", 9, "bold" if idx < 3 else "normal")
                    )

                elif col_type == "total":
                    c.create_text(
                        x2 - 12, cy, text=str(val), anchor="e",
                        fill=th["text_main"], font=("Consolas", 9, "bold")
                    )

                elif col_type == "proxy":
                    is_zero = (val in ("0.0 KB", "0 B", "-", "—", ""))
                    c.create_text(
                        x2 - 12, cy, text="—" if is_zero else str(val), anchor="e",
                        fill=th["text_muted"] if is_zero else th["c_proxy"],
                        font=("Consolas", 9, "normal" if is_zero else "bold")
                    )

                elif col_type == "direct":
                    is_zero = (val in ("0.0 KB", "0 B", "-", "—", ""))
                    c.create_text(
                        x2 - 12, cy, text="—" if is_zero else str(val), anchor="e",
                        fill=th["text_muted"] if is_zero else th["c_direct"],
                        font=("Consolas", 9, "normal" if is_zero else "bold")
                    )

                elif col_type in ("down", "up"):
                    c.create_text(
                        x2 - 12, cy, text=str(val), anchor="e",
                        fill=th["text_sub"], font=("Consolas", 9)
                    )

                elif col_type == "route_pill":
                    cx = (x1 + x2) // 2
                    is_proxy = (str(val) == "代理")
                    if is_proxy:
                        p_bg = th["accent_tint"]
                        p_fg = th["c_proxy"]
                    else:
                        p_bg = th["c_down_fill"]
                        p_fg = th["c_direct"]
                    draw_rounded_rect(c, cx - 24, cy - 10, cx + 24, cy + 10, 8, fill=p_bg, outline="")
                    c.create_text(cx, cy, text=str(val), fill=p_fg, font=("Microsoft YaHei UI", 8, "bold"))

                elif col_type == "pct_bar":
                    # val 为 dict: {"pct": float, "proxy_ratio": float | None, "color": str | None}
                    if isinstance(val, dict):
                        pct = max(0.0, min(100.0, float(val.get("pct", 0.0))))
                        p_ratio = val.get("proxy_ratio", None)
                        single_color = val.get("color", None)
                    else:
                        pct = 0.0
                        p_ratio = None
                        single_color = None

                    pct_text_w = 50
                    bx1 = x1 + 10
                    bx2 = x2 - pct_text_w - 10
                    bar_w = max(24, bx2 - bx1)
                    by1 = cy - 4
                    by2 = cy + 4

                    # 精致圆角底轨
                    draw_rounded_rect(c, bx1, by1, bx2, by2, 4, fill=th["bar_track"], outline="")

                    # 真实像素比例填充条（>0 时至少保留 5px 精致胶囊点，视觉比例一眼可辨）
                    if pct > 0.0:
                        fill_w = max(5, int(round(bar_w * (pct / 100.0))))
                        fill_w = min(bar_w, fill_w)
                        fx2 = bx1 + fill_w
                        if single_color:
                            draw_rounded_rect(c, bx1, by1, fx2, by2, 4, fill=single_color, outline="")
                        elif p_ratio is not None:
                            pw = int(round(fill_w * p_ratio))
                            dw = fill_w - pw
                            if pw > 0 and dw == 0:
                                draw_rounded_rect(c, bx1, by1, fx2, by2, 4, fill=th["c_proxy_bar"], outline="")
                            elif dw > 0 and pw == 0:
                                draw_rounded_rect(c, bx1, by1, fx2, by2, 4, fill=th["c_direct_bar"], outline="")
                            else:
                                # 混合流量：先绘整条直连底色，再覆盖左侧代理色段，衔接平滑无毛刺
                                draw_rounded_rect(c, bx1, by1, fx2, by2, 4, fill=th["c_direct_bar"], outline="")
                                pw_vis = max(4, min(fill_w - 2, pw))
                                draw_rounded_rect(c, bx1, by1, bx1 + pw_vis, by2, 4, fill=th["c_proxy_bar"], outline="")
                        else:
                            draw_rounded_rect(c, bx1, by1, fx2, by2, 4, fill=th["accent"], outline="")

                    # 右侧对齐百分比数字
                    c.create_text(
                        x2 - 12, cy, text=f"{pct:.1f}%", anchor="e",
                        fill=th["text_main"] if pct >= 10.0 else th["text_sub"],
                        font=("Consolas", 9, "bold" if pct >= 10.0 else "normal")
                    )

        if y_frac > 0:
            c.yview_moveto(y_frac)


class DetailWindow:
    """现代化桌面原生监控中心 APP（双击悬浮窗时弹出）"""
    def __init__(self, parent_app, initial_tab="rank"):
        self.app = parent_app
        self.root = tk.Toplevel(parent_app.root)
        self.root.title("NetMonitor 流量监控中心")
        self.is_pinned = False
        self.active_tab = initial_tab
        self.search_var = tk.StringVar(value="")
        self.storage_path_var = tk.StringVar(value="")
        self.migrate_mode_var = tk.StringVar(value="migrate")
        self._storage_info = {}
        self._storage_loaded = False

        if os.path.exists(ICON_FILE):
            try:
                self.root.iconbitmap(ICON_FILE)
            except Exception:
                pass

        w, h = 1020, 700
        self.root.minsize(880, 560)
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        cx = max(20, (sw - w) // 2)
        cy = max(20, (sh - h) // 3)
        self.root.geometry(f"{w}x{h}+{cx}+{cy}")

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.is_pinned = False

        if os.name == "nt":
            try:
                self.root.update_idletasks()
                hwnd = int(self.root.wm_frame(), 16)
                GWL_EXSTYLE = -20
                WS_EX_APPWINDOW = 0x00040000
                cur_style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
                ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, cur_style | WS_EX_APPWINDOW)
            except Exception:
                pass

        self.build_ui()
        self.apply_theme()
        self.switch_tab(self.active_tab)
        self.load_storage_config_async()
        self.update_content()

        bring_window_to_foreground(self.root, is_pinned=self.is_pinned)

    def build_ui(self):
        # 1. 顶部一体化 Header
        self.header_wrap = tk.Frame(self.root, pady=0)
        self.header_wrap.pack(fill="x")
        self.header = tk.Frame(self.header_wrap, padx=20, pady=12)
        self.header.pack(fill="x", side="top")
        self.header_sep = tk.Frame(self.header_wrap, height=1)
        self.header_sep.pack(fill="x", side="bottom")

        # 左侧品牌矢量图标与标题
        self.title_box = tk.Frame(self.header)
        self.title_box.pack(side="left")

        self.logo_canvas = tk.Canvas(self.title_box, width=32, height=32, highlightthickness=0, bd=0)
        self.logo_canvas.pack(side="left", padx=(0, 10))

        self.title_text_box = tk.Frame(self.title_box)
        self.title_text_box.pack(side="left")

        self.title_top_row = tk.Frame(self.title_text_box)
        self.title_top_row.pack(anchor="w")

        self.title_lbl = tk.Label(
            self.title_top_row,
            text="NetMonitor",
            font=("Segoe UI", 13, "bold")
        )
        self.title_lbl.pack(side="left")

        self.badge_lbl = tk.Label(
            self.title_top_row,
            text="TUN 精准分流",
            font=("Microsoft YaHei UI", 8, "bold"),
            padx=7,
            pady=1
        )
        self.badge_lbl.pack(side="left", padx=(8, 0))

        self.conn_pill = tk.Label(
            self.title_top_row,
            text="● 正在同步",
            font=("Microsoft YaHei UI", 8),
            padx=7,
            pady=1
        )
        self.conn_pill.pack(side="left", padx=(6, 0))

        # 右侧操作栏（统一扁平胶囊按钮）
        self.btn_box = tk.Frame(self.header)
        self.btn_box.pack(side="right")

        self.btn_pin = FlatButton(self.btn_box, text="置顶: 关", command=self.toggle_pin, padx=10, pady=5)
        self.btn_pin.pack(side="left", padx=(0, 8))

        self.btn_theme = FlatButton(self.btn_box, text="风格 ▾", command=self.show_theme_menu, padx=11, pady=5)
        self.btn_theme.pack(side="left", padx=(0, 8))

        self.btn_storage_shortcut = FlatButton(
            self.btn_box, text="系统设置", command=lambda: self.switch_tab("settings"), padx=11, pady=5
        )
        self.btn_storage_shortcut.pack(side="left", padx=(0, 8))

        self.btn_browser = FlatButton(
            self.btn_box, text="网页高级看板 ↗", command=self.open_web_dashboard,
            padx=13, pady=5, font=("Microsoft YaHei UI", 9, "bold")
        )
        self.btn_browser.pack(side="left")

        # 2. 顶部 4 卡核心指标区（用量前置、实时速度+波形后置，严格比例列宽零抖动）
        self.kpi_frame = tk.Frame(self.root, padx=20, pady=12)
        self.kpi_frame.pack(fill="x")
        self.kpi_frame.grid_columnconfigure(0, weight=25, uniform="kpi_4")
        self.kpi_frame.grid_columnconfigure(1, weight=31, uniform="kpi_4")
        self.kpi_frame.grid_columnconfigure(2, weight=22, uniform="kpi_4")
        self.kpi_frame.grid_columnconfigure(3, weight=22, uniform="kpi_4")

        # 卡片 1（最前）：今日共用总用量
        self.card_td = self._build_usage_hero_card(self.kpi_frame)
        self.card_td.grid(row=0, column=0, sticky="nsew", padx=(0, 6))

        # 卡片 2：代理 / 直连分流占比（含双色进度条）
        self.card_split = self._build_route_split_card(self.kpi_frame)
        self.card_split.grid(row=0, column=1, sticky="nsew", padx=6)

        # 卡片 3：实时下行速率 + 实时波形
        self.card_dl = self._build_speed_card(self.kpi_frame, "实时下行速率", "↓ 0 B/s", "down")
        self.card_dl.grid(row=0, column=2, sticky="nsew", padx=6)

        # 卡片 4（最后）：实时上行速率 + 实时波形
        self.card_ul = self._build_speed_card(self.kpi_frame, "实时上行速率", "↑ 0 B/s", "up")
        self.card_ul.grid(row=0, column=3, sticky="nsew", padx=(6, 0))

        # 3. 现代分段式胶囊导航栏 + 右侧即时搜索框
        self.nav_bar = tk.Frame(self.root, padx=20, pady=0)
        self.nav_bar.pack(fill="x", pady=(0, 10))

        self.tab_track = tk.Frame(self.nav_bar, padx=4, pady=4, highlightthickness=1)
        self.tab_track.pack(side="left")

        self.tab_buttons = {}
        tab_defs = [
            ("rank", "应用消耗排行"),
            ("nodes", "代理与分流明细"),
            ("live", "实时活跃进程"),
            ("settings", "存储与系统设置"),
        ]
        for key, label in tab_defs:
            btn = tk.Label(
                self.tab_track,
                text=label,
                font=("Microsoft YaHei UI", 9, "bold"),
                padx=14,
                pady=5,
                cursor="hand2"
            )
            btn.pack(side="left", padx=2)
            btn.bind("<ButtonRelease-1>", lambda e, k=key: self.switch_tab(k))
            btn.bind("<Enter>", lambda e, k=key: self._on_tab_hover(k, True))
            btn.bind("<Leave>", lambda e, k=key: self._on_tab_hover(k, False))
            self.tab_buttons[key] = btn

        # 右侧搜索过滤与手动刷新区
        self.tools_right = tk.Frame(self.nav_bar)
        self.tools_right.pack(side="right")

        self.search_box = tk.Frame(self.tools_right, highlightthickness=1, padx=8, pady=4)
        self.search_box.pack(side="left", padx=(0, 8))

        self.lbl_search_ico = tk.Label(self.search_box, text="筛选", font=("Microsoft YaHei UI", 8))
        self.lbl_search_ico.pack(side="left", padx=(0, 6))

        self.search_entry = tk.Entry(
            self.search_box,
            textvariable=self.search_var,
            width=18,
            bd=0,
            font=("Microsoft YaHei UI", 9)
        )
        self.search_entry.pack(side="left")
        self.search_var.trace_add("write", lambda *_: self._refresh_tables_only())

        self.btn_clear_search = tk.Label(
            self.search_box, text="×", font=("Segoe UI", 10, "bold"), cursor="hand2", padx=3
        )
        self.btn_clear_search.pack(side="left")
        self.btn_clear_search.bind("<ButtonRelease-1>", lambda e: self.search_var.set(""))

        self.btn_refresh = FlatButton(
            self.tools_right, text="刷新", command=self._manual_refresh, padx=11, pady=5
        )
        self.btn_refresh.pack(side="left")

        # 4. 底部状态栏先于主内容区固定贴底，防止小窗高度下被主内容区挤出视口
        self.footer_wrap = tk.Frame(self.root)
        self.footer_wrap.pack(side="bottom", fill="x")
        self.footer_sep = tk.Frame(self.footer_wrap, height=1)
        self.footer_sep.pack(fill="x", side="top")
        self.footer = tk.Frame(self.footer_wrap, padx=20, pady=8)
        self.footer.pack(fill="x")

        self.lbl_status = tk.Label(
            self.footer,
            text="● 服务连接正常 · 数据实时同步中",
            font=("Microsoft YaHei UI", 8)
        )
        self.lbl_status.pack(side="left")

        self.lbl_footer_db = tk.Label(
            self.footer,
            text="存储路径: 加载中...",
            font=("Consolas", 8),
            cursor="hand2",
            padx=8,
            pady=2
        )
        self.lbl_footer_db.pack(side="right")
        self.lbl_footer_db.bind("<ButtonRelease-1>", lambda e: self.switch_tab("settings"))

        # 5. 主内容容器卡片（容纳 4 个切换页面，彻底告别丑陋的 ttk.Notebook）
        self.content_shell = tk.Frame(self.root, padx=20, pady=0)
        self.content_shell.pack(fill="both", expand=True, pady=(0, 10))

        self.content_card = tk.Frame(self.content_shell, highlightthickness=1)
        self.content_card.pack(fill="both", expand=True)

        self.style = ttk.Style(self.root)
        self.style.theme_use("clam")

        # 构建 4 个子页面
        self.pages = {}
        self._build_rank_page()
        self._build_nodes_page()
        self._build_live_page()
        self._build_settings_page()

    def _build_usage_hero_card(self, parent):
        card = tk.Frame(parent, highlightthickness=1)
        bar = tk.Frame(card, height=3)
        bar.pack(fill="x", side="top")
        inner = tk.Frame(card, padx=14, pady=12)
        inner.pack(fill="both", expand=True)

        lbl_title = tk.Label(inner, text="今日共用总用量", width=1, font=("Microsoft YaHei UI", 9, "bold"), anchor="w")
        lbl_title.pack(fill="x", anchor="w")

        lbl_val = tk.Label(inner, text="0.00 MB", width=1, font=("Segoe UI", 17, "bold"), anchor="w")
        lbl_val.pack(fill="x", anchor="w", pady=(6, 8))

        sub_row = tk.Frame(inner)
        sub_row.pack(fill="x", anchor="w")
        lbl_dl = tk.Label(sub_row, text="↓ 0 MB", font=("Consolas", 8, "bold"), padx=6, pady=2)
        lbl_dl.pack(side="left", padx=(0, 6))
        lbl_ul = tk.Label(sub_row, text="↑ 0 MB", font=("Consolas", 8, "bold"), padx=6, pady=2)
        lbl_ul.pack(side="left")

        card.top_bar = bar
        card.inner = inner
        card.lbl_title = lbl_title
        card.lbl_val = lbl_val
        card.sub_row = sub_row
        card.lbl_dl = lbl_dl
        card.lbl_ul = lbl_ul
        return card

    def _build_route_split_card(self, parent):
        card = tk.Frame(parent, highlightthickness=1)
        bar = tk.Frame(card, height=3)
        bar.pack(fill="x", side="top")
        inner = tk.Frame(card, padx=14, pady=12)
        inner.pack(fill="both", expand=True)

        hdr = tk.Frame(inner)
        hdr.pack(fill="x")
        lbl_title = tk.Label(hdr, text="代理 / 直连分流", font=("Microsoft YaHei UI", 9, "bold"), anchor="w")
        lbl_title.pack(side="left")
        lbl_ratio_badge = tk.Label(hdr, text="0.0% 代理", font=("Microsoft YaHei UI", 8, "bold"), padx=6, pady=1)
        lbl_ratio_badge.pack(side="right")

        split_bar = SplitBarCanvas(inner, height=10)
        split_bar.pack(fill="x", pady=(10, 10))

        row_p = tk.Frame(inner)
        row_p.pack(fill="x", pady=(0, 4))
        lbl_p_dot = tk.Label(row_p, text="●", font=("Segoe UI", 8))
        lbl_p_dot.pack(side="left", padx=(0, 5))
        lbl_p_name = tk.Label(row_p, text="走代理", font=("Microsoft YaHei UI", 8))
        lbl_p_name.pack(side="left")
        lbl_p_val = tk.Label(row_p, text="0.00 MB (0.0%)", font=("Consolas", 9, "bold"))
        lbl_p_val.pack(side="right")

        row_d = tk.Frame(inner)
        row_d.pack(fill="x")
        lbl_d_dot = tk.Label(row_d, text="●", font=("Segoe UI", 8))
        lbl_d_dot.pack(side="left", padx=(0, 5))
        lbl_d_name = tk.Label(row_d, text="走直连", font=("Microsoft YaHei UI", 8))
        lbl_d_name.pack(side="left")
        lbl_d_val = tk.Label(row_d, text="0.00 MB (0.0%)", font=("Consolas", 9, "bold"))
        lbl_d_val.pack(side="right")

        card.top_bar = bar
        card.inner = inner
        card.hdr = hdr
        card.lbl_title = lbl_title
        card.lbl_ratio_badge = lbl_ratio_badge
        card.split_bar = split_bar
        card.row_p = row_p
        card.lbl_p_dot = lbl_p_dot
        card.lbl_p_name = lbl_p_name
        card.lbl_p_val = lbl_p_val
        card.row_d = row_d
        card.lbl_d_dot = lbl_d_dot
        card.lbl_d_name = lbl_d_name
        card.lbl_d_val = lbl_d_val
        return card

    def _build_speed_card(self, parent, title, initial_val, role):
        card = tk.Frame(parent, highlightthickness=1)
        card.role = role
        bar = tk.Frame(card, height=3)
        bar.pack(fill="x", side="top")
        inner = tk.Frame(card, padx=13, pady=12)
        inner.pack(fill="both", expand=True)

        lbl_title = tk.Label(inner, text=title, width=1, font=("Microsoft YaHei UI", 9, "bold"), anchor="w")
        lbl_title.pack(fill="x", anchor="w")

        lbl_val = tk.Label(inner, text=initial_val, width=1, font=("Consolas", 13, "bold"), anchor="w")
        lbl_val.pack(fill="x", anchor="w", pady=(4, 2))

        lbl_sub = tk.Label(inner, text="代 0 B/s · 直 0 B/s", width=1, font=("Microsoft YaHei UI", 8), anchor="w")
        lbl_sub.pack(fill="x", anchor="w", pady=(0, 6))

        spark = SparklineCanvas(inner, height=26)
        spark.pack(fill="x", side="bottom")

        card.top_bar = bar
        card.inner = inner
        card.lbl_title = lbl_title
        card.lbl_val = lbl_val
        card.lbl_sub = lbl_sub
        card.spark = spark
        return card

    def _build_rank_page(self):
        page = tk.Frame(self.content_card)
        cols = [
            ("rank", "#", 48, False, "center", "rank"),
            ("proc", "进程名称", 190, True, "w", "text_bold"),
            ("total", "今日总用量", 98, False, "e", "total"),
            ("proxy", "走代理用量", 96, False, "e", "proxy"),
            ("direct", "走直连用量", 96, False, "e", "direct"),
            ("down", "下载量", 88, False, "e", "down"),
            ("up", "上传量", 88, False, "e", "up"),
            ("pct", "占比分布", 166, False, "e", "pct_bar"),
        ]
        self.table_rank = ModernTable(page, cols)
        self.table_rank.pack(fill="both", expand=True)
        self.pages["rank"] = page

    def _build_nodes_page(self):
        page = tk.Frame(self.content_card)
        cols = [
            ("rank", "#", 48, False, "center", "rank"),
            ("node", "出站通道 / 代理节点名称", 260, True, "w", "text_bold"),
            ("type", "分流类型", 84, False, "center", "route_pill"),
            ("total", "今日总用量", 104, False, "e", "total"),
            ("down", "下行流量", 100, False, "e", "down"),
            ("up", "上传流量", 100, False, "e", "up"),
            ("pct", "占比分布", 172, False, "e", "pct_bar"),
        ]
        self.table_nodes = ModernTable(page, cols)
        self.table_nodes.pack(fill="both", expand=True)
        self.pages["nodes"] = page

    def _build_live_page(self):
        page = tk.Frame(self.content_card)
        self.tree_rt = ttk.Treeview(
            page,
            columns=("proc", "route", "down", "up"),
            show="headings",
            style="Modern.Treeview"
        )
        self.tree_rt.heading("proc", text="活跃进程名", anchor="w")
        self.tree_rt.heading("route", text="当前分流走向 / 节点", anchor="w")
        self.tree_rt.heading("down", text="实时下行速率", anchor="e")
        self.tree_rt.heading("up", text="实时上行速率", anchor="e")

        self.tree_rt.column("proc", width=250, stretch=True, anchor="w")
        self.tree_rt.column("route", width=310, stretch=True, anchor="w")
        self.tree_rt.column("down", width=150, stretch=False, anchor="e")
        self.tree_rt.column("up", width=150, stretch=False, anchor="e")

        scroll = ttk.Scrollbar(page, orient="vertical", command=self.tree_rt.yview, style="Modern.Vertical.TScrollbar")
        self.tree_rt.configure(yscrollcommand=scroll.set)
        self.tree_rt.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.pages["live"] = page

    def _build_settings_page(self):
        """构建「存储与系统设置」可滚动原生配置页面（含路径浏览、无损迁移、一键压缩与主题色卡）"""
        outer = tk.Frame(self.content_card)

        self.settings_canvas = tk.Canvas(outer, highlightthickness=0, bd=0)
        st_scroll = ttk.Scrollbar(
            outer, orient="vertical", command=self.settings_canvas.yview, style="Modern.Vertical.TScrollbar"
        )
        self.settings_canvas.configure(yscrollcommand=st_scroll.set)
        self.settings_canvas.pack(side="left", fill="both", expand=True)
        st_scroll.pack(side="right", fill="y")

        page = tk.Frame(self.settings_canvas, padx=22, pady=14)
        self.settings_inner = page
        win_id = self.settings_canvas.create_window((0, 0), window=page, anchor="nw")

        def _sync_settings_scroll(_e=None):
            self.settings_canvas.configure(scrollregion=self.settings_canvas.bbox("all"))

        def _sync_settings_width(event):
            self.settings_canvas.itemconfigure(win_id, width=event.width)
            try:
                self.lbl_st_feedback.configure(wraplength=max(event.width - 56, 300))
                self.lbl_startup_feedback.configure(wraplength=max(event.width - 84, 280))
            except Exception:
                pass

        def _on_st_wheel(event):
            bbox = self.settings_canvas.bbox("all")
            if not bbox:
                return
            if (bbox[3] - bbox[1]) <= max(self.settings_canvas.winfo_height(), 1):
                return
            self.settings_canvas.yview_scroll(int(-1 * (event.delta / 120)) * 2, "units")

        page.bind("<Configure>", _sync_settings_scroll)
        self.settings_canvas.bind("<Configure>", _sync_settings_width)
        self.settings_canvas.bind("<Enter>", lambda _e: self.settings_canvas.bind_all("<MouseWheel>", _on_st_wheel))
        self.settings_canvas.bind("<Leave>", lambda _e: self.settings_canvas.unbind_all("<MouseWheel>"))

        # --- 分组 1：开机自动启动与悬浮窗偏好（置顶首屏可见） ---
        self.startup_sec_title = tk.Label(
            page, text="开机自动启动与悬浮窗偏好",
            font=("Microsoft YaHei UI", 10, "bold"), anchor="w"
        )
        self.startup_sec_title.pack(fill="x", anchor="w")

        self.startup_sec_desc = tk.Label(
            page,
            text="设置 Windows 登录时自动静默运行监控服务，以及开机或启动监控中心时是否自动显示桌面胶囊悬浮窗。",
            font=("Microsoft YaHei UI", 8),
            anchor="w"
        )
        self.startup_sec_desc.pack(fill="x", anchor="w", pady=(2, 6))

        self.startup_box = tk.Frame(page, padx=14, pady=9, highlightthickness=1)
        self.startup_box.pack(fill="x", pady=(0, 10))

        self.startup_btn_row = tk.Frame(self.startup_box)
        self.startup_btn_row.pack(fill="x")

        self.btn_autostart_enabled = FlatButton(
            self.startup_btn_row,
            text="○ 开机自动启动: 读取中...",
            command=lambda: self.on_toggle_autostart("autostart_enabled"),
            padx=14,
            pady=5,
            font=("Microsoft YaHei UI", 9, "bold")
        )
        self.btn_autostart_enabled.pack(side="left", padx=(0, 10))

        self.btn_launch_with_widget = FlatButton(
            self.startup_btn_row,
            text="● 启动时显示悬浮窗: 已开启",
            command=lambda: self.on_toggle_autostart("launch_with_widget"),
            padx=14,
            pady=5,
            font=("Microsoft YaHei UI", 9, "bold")
        )
        self.btn_launch_with_widget.pack(side="left")

        self.lbl_startup_feedback = tk.Label(
            self.startup_box,
            text="点击按钮即可实时生效并写入系统启动项与本地配置",
            font=("Microsoft YaHei UI", 8),
            anchor="w",
            justify="left",
            wraplength=850
        )
        self.lbl_startup_feedback.pack(fill="x", anchor="w", pady=(6, 0))

        self.startup_divider = tk.Frame(page, height=1)
        self.startup_divider.pack(fill="x", pady=(0, 10))

        # --- 分组 2：本地存储文件路径配置 ---
        self.st_sec_title = tk.Label(
            page, text="本地流量数据库存储路径", font=("Microsoft YaHei UI", 10, "bold"), anchor="w"
        )
        self.st_sec_title.pack(fill="x", anchor="w")

        self.st_sec_desc = tk.Label(
            page,
            text="自定义 SQLite 历史流量数据库的本地保存位置，支持热切换并自动在线迁移全部历史统计数据。",
            font=("Microsoft YaHei UI", 8),
            anchor="w"
        )
        self.st_sec_desc.pack(fill="x", anchor="w", pady=(2, 6))

        # 当前状态摘要条
        self.st_info_box = tk.Frame(page, padx=14, pady=8, highlightthickness=1)
        self.st_info_box.pack(fill="x", pady=(0, 8))

        info_top = tk.Frame(self.st_info_box)
        info_top.pack(fill="x")
        self.st_info_top = info_top

        self.lbl_st_cur_tag = tk.Label(info_top, text="当前生效路径：", font=("Microsoft YaHei UI", 8, "bold"))
        self.lbl_st_cur_tag.pack(side="left")

        self.lbl_st_cur_path = tk.Label(info_top, text="加载中...", font=("Consolas", 9, "bold"), anchor="w")
        self.lbl_st_cur_path.pack(side="left", fill="x", expand=True, padx=(4, 8))

        self.lbl_st_cur_size = tk.Label(info_top, text="-", font=("Consolas", 8, "bold"), padx=8, pady=2)
        self.lbl_st_cur_size.pack(side="right", padx=(6, 0))

        self.btn_open_dir = FlatButton(
            info_top, text="打开所在目录", command=self.on_open_storage_dir, padx=10, pady=3,
            font=("Microsoft YaHei UI", 8)
        )
        self.btn_open_dir.pack(side="right")

        # 路径输入框 + 浏览按钮行
        self.st_input_row = tk.Frame(page)
        self.st_input_row.pack(fill="x", pady=(0, 6))

        self.st_entry_wrap = tk.Frame(self.st_input_row, highlightthickness=1, padx=8, pady=5)
        self.st_entry_wrap.pack(side="left", fill="x", expand=True, padx=(0, 8))

        self.st_entry = tk.Entry(
            self.st_entry_wrap,
            textvariable=self.storage_path_var,
            bd=0,
            font=("Consolas", 9)
        )
        self.st_entry.pack(fill="x", expand=True)

        self.btn_browse_file = FlatButton(
            self.st_input_row, text="选择文件...", command=self.on_browse_db_file, padx=12, pady=5
        )
        self.btn_browse_file.pack(side="left", padx=(0, 6))

        self.btn_browse_dir = FlatButton(
            self.st_input_row, text="选择文件夹...", command=self.on_browse_db_dir, padx=12, pady=5
        )
        self.btn_browse_dir.pack(side="left")

        # 迁移方式单选（纵向排列，绝不横向裁切）
        self.st_radio_row = tk.Frame(page)
        self.st_radio_row.pack(fill="x", pady=(0, 8))

        self.rb_migrate = tk.Radiobutton(
            self.st_radio_row,
            text="迁移现有历史数据到新路径（推荐，使用 SQLite 在线无损备份）",
            variable=self.migrate_mode_var,
            value="migrate",
            font=("Microsoft YaHei UI", 8),
            anchor="w",
            cursor="hand2"
        )
        self.rb_migrate.pack(fill="x", anchor="w", pady=(0, 2))

        self.rb_switch = tk.Radiobutton(
            self.st_radio_row,
            text="仅切换路径（直接读取目标位置已有数据库，不存在则新建空白库）",
            variable=self.migrate_mode_var,
            value="switch",
            font=("Microsoft YaHei UI", 8),
            anchor="w",
            cursor="hand2"
        )
        self.rb_switch.pack(fill="x", anchor="w")

        # 操作按钮行 + 状态提示
        self.st_action_row = tk.Frame(page)
        self.st_action_row.pack(fill="x", pady=(0, 4))

        self.btn_save_storage = FlatButton(
            self.st_action_row,
            text="保存并热切换路径",
            command=self.on_save_storage_path,
            padx=16,
            pady=5,
            font=("Microsoft YaHei UI", 9, "bold")
        )
        self.btn_save_storage.pack(side="left", padx=(0, 8))

        self.btn_reset_storage = FlatButton(
            self.st_action_row, text="恢复默认路径", command=self.on_reset_default_storage, padx=12, pady=5
        )
        self.btn_reset_storage.pack(side="left", padx=(0, 8))

        self.btn_vacuum_db = FlatButton(
            self.st_action_row, text="压缩优化数据库 (VACUUM)", command=self.on_vacuum_db, padx=12, pady=5
        )
        self.btn_vacuum_db.pack(side="left")

        self.lbl_st_feedback = tk.Label(
            page, text="", font=("Microsoft YaHei UI", 8), anchor="w", justify="left", wraplength=880
        )
        self.lbl_st_feedback.pack(fill="x", anchor="w", pady=(4, 8))

        # 分隔线
        self.st_divider = tk.Frame(page, height=1)
        self.st_divider.pack(fill="x", pady=(0, 10))

        # --- 分组 3：主题风格色卡与悬浮窗偏好 ---
        self.th_sec_title = tk.Label(
            page, text="界面主题风格（悬浮窗 · 桌面中心 · 网页看板 三端联动）",
            font=("Microsoft YaHei UI", 10, "bold"), anchor="w"
        )
        self.th_sec_title.pack(fill="x", anchor="w", pady=(0, 8))

        self.theme_grid = tk.Frame(page)
        self.theme_grid.pack(fill="x", pady=(0, 12))
        for i in range(6):
            self.theme_grid.grid_columnconfigure(i, weight=1, uniform="th_card")

        self.theme_cards = {}
        for idx, t_key in enumerate(THEME_ORDER):
            info = THEMES[t_key]
            t_card = tk.Frame(self.theme_grid, padx=10, pady=8, highlightthickness=2, cursor="hand2")
            t_card.grid(row=0, column=idx, sticky="nsew", padx=(0 if idx == 0 else 4, 0 if idx == 5 else 4))

            dot = tk.Canvas(t_card, width=14, height=14, highlightthickness=0, bd=0, cursor="hand2")
            dot.pack(side="left", padx=(0, 6))
            dot.create_oval(2, 2, 12, 12, fill=info["swatch"], outline="")

            lbl = tk.Label(t_card, text=info["short"], font=("Microsoft YaHei UI", 8, "bold"), cursor="hand2")
            lbl.pack(side="left")

            for w in (t_card, dot, lbl):
                w.bind("<ButtonRelease-1>", lambda e, k=t_key: self.app.set_theme(k))

            t_card.dot = dot
            t_card.lbl = lbl
            self.theme_cards[t_key] = t_card

        # 悬浮窗快捷偏好
        self.widget_pref_row = tk.Frame(page)
        self.widget_pref_row.pack(fill="x", pady=(0, 6))

        self.lbl_wpref = tk.Label(self.widget_pref_row, text="悬浮窗快捷设置：", font=("Microsoft YaHei UI", 8, "bold"))
        self.lbl_wpref.pack(side="left", padx=(0, 10))

        self.btn_pref_layout = FlatButton(
            self.widget_pref_row, text="形态: 单行胶囊", command=self._toggle_widget_layout_from_settings, padx=10, pady=4
        )
        self.btn_pref_layout.pack(side="left", padx=(0, 8))

        self.btn_pref_topmost = FlatButton(
            self.widget_pref_row, text="悬浮窗置顶: 开", command=self._toggle_widget_topmost_from_settings, padx=10, pady=4
        )
        self.btn_pref_topmost.pack(side="left", padx=(0, 8))

        self.btn_pref_lock = FlatButton(
            self.widget_pref_row, text="位置锁定: 关", command=self._toggle_widget_lock_from_settings, padx=10, pady=4
        )
        self.btn_pref_lock.pack(side="left")

        self.pages["settings"] = outer

    def _draw_logo(self, th):
        c = self.logo_canvas
        c.delete("all")
        c.configure(bg=th["header_bg"])
        draw_rounded_rect(c, 1, 1, 31, 31, 8, fill=th["accent_tint"], outline=th["accent_fg"])
        # 居中信号弧线与核心圆点
        c.create_arc(6, 6, 26, 26, start=35, extent=110, style="arc", outline=th["accent_fg"], width=2)
        c.create_arc(10, 10, 22, 22, start=35, extent=110, style="arc", outline=th["c_direct"], width=2)
        c.create_oval(14, 15, 18, 19, fill=th["c_today"], outline="")
        c.create_line(16, 19, 16, 25, fill=th["accent_fg"], width=2)

    def _on_tab_hover(self, tab_key, entering):
        if tab_key == self.active_tab:
            return
        th = get_theme(self.app.cfg.get("theme", "dark"))
        btn = self.tab_buttons[tab_key]
        if entering:
            btn.configure(bg=th["pill_hover"], fg=th["text_main"])
        else:
            btn.configure(bg=th["tab_track_bg"], fg=th["tab_fg"])

    def switch_tab(self, tab_key):
        if tab_key not in self.pages:
            return
        self.active_tab = tab_key
        for k, frame in self.pages.items():
            frame.pack_forget()
        self.pages[tab_key].pack(fill="both", expand=True)

        # 搜索框仅在数据表格页展示，设置页隐藏
        if tab_key == "settings":
            self.search_box.pack_forget()
            self.load_storage_config_async()
            self._sync_widget_pref_buttons()
            self._sync_autostart_buttons()
        else:
            if not self.search_box.winfo_ismapped():
                self.search_box.pack(side="left", padx=(0, 8), before=self.btn_refresh)

        self._style_tab_buttons()

    def _style_tab_buttons(self):
        th = get_theme(self.app.cfg.get("theme", "dark"))
        for k, btn in self.tab_buttons.items():
            if k == self.active_tab:
                btn.configure(bg=th["tab_sel_bg"], fg=th["tab_sel_fg"])
            else:
                btn.configure(bg=th["tab_track_bg"], fg=th["tab_fg"])

    def _sync_widget_pref_buttons(self):
        layout_txt = "单行胶囊" if self.app.cfg.get("layout", "horizontal") == "horizontal" else "双行卡片"
        top_txt = "开" if self.app.cfg.get("topmost", True) else "关"
        lock_txt = "开" if self.app.cfg.get("locked", False) else "关"
        self.btn_pref_layout.configure(text=f"悬浮窗形态: {layout_txt}")
        self.btn_pref_topmost.configure(text=f"悬浮窗置顶: {top_txt}")
        self.btn_pref_lock.configure(text=f"位置锁定: {lock_txt}")

    def _toggle_widget_layout_from_settings(self):
        self.app.toggle_layout()
        self._sync_widget_pref_buttons()

    def _toggle_widget_topmost_from_settings(self):
        self.app.toggle_topmost()
        self._sync_widget_pref_buttons()

    def _toggle_widget_lock_from_settings(self):
        self.app.toggle_locked()
        self._sync_widget_pref_buttons()

    def show_theme_menu(self):
        th = get_theme(self.app.cfg.get("theme", "dark"))
        menu = tk.Menu(
            self.root, tearoff=0,
            bg=th["card_bg"], fg=th["text_main"],
            activebackground=th["accent"], activeforeground="#ffffff",
            font=("Microsoft YaHei UI", 9)
        )
        cur_t = self.app.cfg.get("theme", "dark")
        for t_key in THEME_ORDER:
            t_info = THEMES[t_key]
            prefix = "● " if t_key == cur_t else "   "
            menu.add_command(
                label=f"{prefix}{t_info['name']}",
                command=lambda k=t_key: self.app.set_theme(k)
            )
        x = self.btn_theme.winfo_rootx()
        y = self.btn_theme.winfo_rooty() + self.btn_theme.winfo_height() + 4
        menu.tk_popup(x, y)

    def apply_theme(self):
        """将当前所选主题实时应用到监控中心窗口与 Windows 11 原生标题栏"""
        if not self.root.winfo_exists():
            return
        t_key = self.app.cfg.get("theme", "dark")
        th = get_theme(t_key)

        apply_win11_dwm(self.root, th, is_capsule=False)
        self.root.configure(bg=th["win_bg"])

        # Header
        self.header_wrap.configure(bg=th["border_subtle"])
        self.header.configure(bg=th["header_bg"])
        self.header_sep.configure(bg=th["border_subtle"])
        self.title_box.configure(bg=th["header_bg"])
        self.title_text_box.configure(bg=th["header_bg"])
        self.title_top_row.configure(bg=th["header_bg"])
        self._draw_logo(th)
        self.title_lbl.configure(bg=th["header_bg"], fg=th["text_main"])
        self.badge_lbl.configure(bg=th["badge_bg"], fg=th["badge_fg"])
        self.conn_pill.configure(bg=th["pill_bg"], fg=th["c_down"])
        self.btn_box.configure(bg=th["header_bg"])

        if self.is_pinned:
            self.btn_pin.set_palette(th["accent_tint"], th["pill_hover"], th["accent_fg"], border_color=th["accent_fg"])
        else:
            self.btn_pin.set_palette(th["pill_bg"], th["pill_hover"], th["text_sub"], th["text_main"], border_color=th["border"])

        self.btn_theme.configure(text=f"风格: {th['short']} ▾")
        self.btn_theme.set_palette(th["pill_bg"], th["pill_hover"], th["text_main"], border_color=th["border"])
        self.btn_storage_shortcut.set_palette(th["pill_bg"], th["pill_hover"], th["text_main"], border_color=th["border"])
        self.btn_browser.set_palette(th["accent"], th["accent_hover"], "#ffffff", "#ffffff")

        # KPI Cards
        self.kpi_frame.configure(bg=th["win_bg"])

        # Card 1: Total Usage
        c1 = self.card_td
        c1.configure(bg=th["card_bg"], highlightbackground=th["border"])
        c1.top_bar.configure(bg=th["c_today_bar"])
        c1.inner.configure(bg=th["card_bg"])
        c1.lbl_title.configure(bg=th["card_bg"], fg=th["text_sub"])
        c1.lbl_val.configure(bg=th["card_bg"], fg=th["c_today"])
        c1.sub_row.configure(bg=th["card_bg"])
        c1.lbl_dl.configure(bg=th["c_down_fill"], fg=th["c_down"])
        c1.lbl_ul.configure(bg=th["c_up_fill"], fg=th["c_up"])

        # Card 2: Route Split
        c2 = self.card_split
        c2.configure(bg=th["card_bg"], highlightbackground=th["border"])
        c2.top_bar.configure(bg=th["c_proxy_bar"])
        c2.inner.configure(bg=th["card_bg"])
        c2.hdr.configure(bg=th["card_bg"])
        c2.lbl_title.configure(bg=th["card_bg"], fg=th["text_sub"])
        c2.lbl_ratio_badge.configure(bg=th["accent_tint"], fg=th["c_proxy"])
        c2.split_bar.set_colors(th["card_bg"], th["bar_track"], th["c_proxy_bar"], th["c_direct_bar"])
        c2.row_p.configure(bg=th["card_bg"])
        c2.lbl_p_dot.configure(bg=th["card_bg"], fg=th["c_proxy"])
        c2.lbl_p_name.configure(bg=th["card_bg"], fg=th["text_sub"])
        c2.lbl_p_val.configure(bg=th["card_bg"], fg=th["text_main"])
        c2.row_d.configure(bg=th["card_bg"])
        c2.lbl_d_dot.configure(bg=th["card_bg"], fg=th["c_direct"])
        c2.lbl_d_name.configure(bg=th["card_bg"], fg=th["text_sub"])
        c2.lbl_d_val.configure(bg=th["card_bg"], fg=th["text_main"])

        # Card 3 & 4: Realtime Down / Up + Sparklines
        for sc, val_c, fill_c in (
            (self.card_dl, th["c_down"], th["c_down_fill"]),
            (self.card_ul, th["c_up"], th["c_up_fill"]),
        ):
            sc.configure(bg=th["card_bg"], highlightbackground=th["border"])
            sc.top_bar.configure(bg=val_c)
            sc.inner.configure(bg=th["card_bg"])
            sc.lbl_title.configure(bg=th["card_bg"], fg=th["text_sub"])
            sc.lbl_val.configure(bg=th["card_bg"], fg=val_c)
            sc.lbl_sub.configure(bg=th["card_bg"], fg=th["text_muted"])
            sc.spark.set_colors(th["card_bg"], val_c, fill_c, th["border_subtle"])

        # Nav bar & Search
        self.nav_bar.configure(bg=th["win_bg"])
        self.tab_track.configure(bg=th["tab_track_bg"], highlightbackground=th["border"])
        self._style_tab_buttons()

        self.tools_right.configure(bg=th["win_bg"])
        self.search_box.configure(bg=th["input_bg"], highlightbackground=th["border"])
        self.lbl_search_ico.configure(bg=th["input_bg"], fg=th["text_muted"])
        self.search_entry.configure(bg=th["input_bg"], fg=th["text_main"], insertbackground=th["text_main"])
        self.btn_clear_search.configure(bg=th["input_bg"], fg=th["text_muted"])
        self.btn_refresh.set_palette(th["pill_bg"], th["pill_hover"], th["text_main"], border_color=th["border"])

        # Content shell & Treeview & Flat Scrollbar
        self.content_shell.configure(bg=th["win_bg"])
        self.content_card.configure(bg=th["card_bg"], highlightbackground=th["border"])
        for p in self.pages.values():
            p.configure(bg=th["card_bg"])

        self.style.configure(
            "Modern.Treeview",
            background=th["tree_bg"],
            foreground=th["tree_fg"],
            fieldbackground=th["tree_bg"],
            borderwidth=0,
            relief="flat",
            rowheight=32,
            font=("Consolas", 9)
        )
        self.style.layout("Modern.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        self.style.configure(
            "Modern.Treeview.Heading",
            background=th["tree_head_bg"],
            foreground=th["tree_head_fg"],
            font=("Microsoft YaHei UI", 9, "bold"),
            padding=[8, 8],
            relief="flat",
            borderwidth=0
        )
        self.style.map(
            "Modern.Treeview",
            background=[("selected", th["accent_tint"])],
            foreground=[("selected", th["accent_fg"])]
        )
        self.style.map(
            "Modern.Treeview.Heading",
            background=[("active", th["pill_hover"])]
        )
        self.style.configure(
            "Modern.Vertical.TScrollbar",
            gripcount=0,
            background=th["scroll_thumb"],
            darkcolor=th["scroll_thumb"],
            lightcolor=th["scroll_thumb"],
            troughcolor=th["tree_bg"],
            bordercolor=th["tree_bg"],
            arrowcolor=th["text_muted"],
            relief="flat",
            width=10
        )
        self.style.map(
            "Modern.Vertical.TScrollbar",
            background=[("active", th["scroll_hover"]), ("pressed", th["accent"])]
        )

        self.table_rank.set_theme(th)
        self.table_nodes.set_theme(th)
        self.tree_rt.tag_configure("odd", background=th["tree_bg"], foreground=th["tree_fg"])
        self.tree_rt.tag_configure("even", background=th["tree_even_bg"], foreground=th["tree_fg"])

        # Settings page styling
        self.settings_canvas.configure(bg=th["card_bg"])
        self.settings_inner.configure(bg=th["card_bg"])
        self.st_sec_title.configure(bg=th["card_bg"], fg=th["text_main"])
        self.st_sec_desc.configure(bg=th["card_bg"], fg=th["text_muted"])
        self.st_info_box.configure(bg=th["card_alt_bg"], highlightbackground=th["border"])
        self.st_info_top.configure(bg=th["card_alt_bg"])
        self.lbl_st_cur_tag.configure(bg=th["card_alt_bg"], fg=th["text_sub"])
        self.lbl_st_cur_path.configure(bg=th["card_alt_bg"], fg=th["accent_fg"])
        self.lbl_st_cur_size.configure(bg=th["pill_bg"], fg=th["text_main"])
        self.btn_open_dir.set_palette(th["pill_bg"], th["pill_hover"], th["text_main"], border_color=th["border"])

        self.st_input_row.configure(bg=th["card_bg"])
        self.st_entry_wrap.configure(bg=th["input_bg"], highlightbackground=th["border"])
        self.st_entry.configure(bg=th["input_bg"], fg=th["text_main"], insertbackground=th["text_main"])
        self.btn_browse_file.set_palette(th["pill_bg"], th["pill_hover"], th["text_main"], border_color=th["border"])
        self.btn_browse_dir.set_palette(th["pill_bg"], th["pill_hover"], th["text_main"], border_color=th["border"])

        self.st_radio_row.configure(bg=th["card_bg"])
        for rb in (self.rb_migrate, self.rb_switch):
            rb.configure(
                bg=th["card_bg"], fg=th["text_sub"],
                selectcolor=th["input_bg"],
                activebackground=th["card_bg"], activeforeground=th["text_main"]
            )

        self.st_action_row.configure(bg=th["card_bg"])
        self.btn_save_storage.set_palette(th["accent"], th["accent_hover"], "#ffffff", "#ffffff")
        self.btn_reset_storage.set_palette(th["pill_bg"], th["pill_hover"], th["text_main"], border_color=th["border"])
        self.btn_vacuum_db.set_palette(th["pill_bg"], th["pill_hover"], th["text_main"], border_color=th["border"])
        self.lbl_st_feedback.configure(bg=th["card_bg"])
        self.st_divider.configure(bg=th["border_subtle"])

        # Startup & autostart section styling
        self.startup_sec_title.configure(bg=th["card_bg"], fg=th["text_main"])
        self.startup_sec_desc.configure(bg=th["card_bg"], fg=th["text_muted"])
        self.startup_box.configure(bg=th["card_alt_bg"], highlightbackground=th["border"])
        self.startup_btn_row.configure(bg=th["card_alt_bg"])
        self.lbl_startup_feedback.configure(bg=th["card_alt_bg"], fg=th["text_muted"])
        self.startup_divider.configure(bg=th["border_subtle"])
        self._sync_autostart_buttons()

        self.th_sec_title.configure(bg=th["card_bg"], fg=th["text_main"])
        self.theme_grid.configure(bg=th["card_bg"])
        for k, tc in self.theme_cards.items():
            is_sel = (k == t_key)
            card_bg = th["accent_tint"] if is_sel else th["card_alt_bg"]
            brd_c = th["accent_fg"] if is_sel else th["border"]
            tc.configure(bg=card_bg, highlightbackground=brd_c)
            tc.dot.configure(bg=card_bg)
            tc.lbl.configure(bg=card_bg, fg=th["accent_fg"] if is_sel else th["text_main"])

        self.widget_pref_row.configure(bg=th["card_bg"])
        self.lbl_wpref.configure(bg=th["card_bg"], fg=th["text_sub"])
        for b in (self.btn_pref_layout, self.btn_pref_topmost, self.btn_pref_lock):
            b.set_palette(th["pill_bg"], th["pill_hover"], th["text_main"], border_color=th["border"])
        self._sync_widget_pref_buttons()

        # Footer
        self.footer_wrap.configure(bg=th["header_bg"])
        self.footer_sep.configure(bg=th["border_subtle"])
        self.footer.configure(bg=th["header_bg"])
        self.lbl_status.configure(bg=th["header_bg"], fg=th["c_down"])
        self.lbl_footer_db.configure(bg=th["pill_bg"], fg=th["text_sub"])

    def toggle_pin(self):
        self.is_pinned = not self.is_pinned
        self.root.is_pinned = self.is_pinned
        self.root.attributes("-topmost", self.is_pinned)
        self.btn_pin.configure(text="置顶: 开" if self.is_pinned else "置顶: 关")
        self.apply_theme()

    def _manual_refresh(self):
        self.app.trigger_refresh()
        self.load_storage_config_async()

    # --- 存储配置页交互 ---
    def load_storage_config_async(self):
        def worker():
            try:
                status, data = backend_api_request("GET", "/api/config/storage", timeout=4.0)
                if status == 200 and isinstance(data, dict) and self.root.winfo_exists():
                    self.root.after(0, lambda d=data: self._apply_storage_info(d, sync_input=not self._storage_loaded))
            except Exception:
                pass
        threading.Thread(target=worker, daemon=True).start()

    def _apply_storage_info(self, info, sync_input=False):
        if not self.root.winfo_exists() or not info:
            return
        self._storage_info = info
        self._storage_loaded = True
        db_file = info.get("db_file", "-")
        size_str = format_bytes(info.get("size_bytes", 0))
        self.lbl_st_cur_path.configure(text=db_file)
        self.lbl_st_cur_size.configure(text=f"{size_str} · WAL")
        short_p = db_file if len(db_file) <= 44 else "..." + db_file[-41:]
        self.lbl_footer_db.configure(text=f"存储: {short_p} ({size_str}) ▸")
        if sync_input or not self.storage_path_var.get().strip():
            self.storage_path_var.set(db_file)
        if isinstance(info.get("autostart"), dict):
            self.app.autostart_info.update(info["autostart"])
            self._sync_autostart_buttons()

    def _sync_autostart_buttons(self):
        if not self.root.winfo_exists():
            return
        th = get_theme(self.app.cfg.get("theme", "dark"))
        info = self.app.autostart_info or {}
        auto_on = bool(info.get("autostart_enabled", False))
        widget_on = bool(info.get("launch_with_widget", True))

        self.btn_autostart_enabled.configure(
            text=("● 开机自动启动: 已开启" if auto_on else "○ 开机自动启动: 已关闭")
        )
        if auto_on:
            self.btn_autostart_enabled.set_palette(
                th["accent_tint"], th["pill_hover"], th["accent_fg"], border_color=th["accent_fg"]
            )
        else:
            self.btn_autostart_enabled.set_palette(
                th["pill_bg"], th["pill_hover"], th["text_sub"], th["text_main"], border_color=th["border"]
            )

        self.btn_launch_with_widget.configure(
            text=("● 启动时显示悬浮窗: 已开启" if widget_on else "○ 启动时显示悬浮窗: 已关闭")
        )
        if widget_on:
            self.btn_launch_with_widget.set_palette(
                th["accent_tint"], th["pill_hover"], th["accent_fg"], border_color=th["accent_fg"]
            )
        else:
            self.btn_launch_with_widget.set_palette(
                th["pill_bg"], th["pill_hover"], th["text_sub"], th["text_main"], border_color=th["border"]
            )

    def _set_startup_feedback(self, msg, is_error=False):
        if not self.root.winfo_exists():
            return
        th = get_theme(self.app.cfg.get("theme", "dark"))
        self.lbl_startup_feedback.configure(text=msg, fg=th["c_danger"] if is_error else th["c_down"])

    def on_toggle_autostart(self, field):
        cur_val = bool((self.app.autostart_info or {}).get(field, False if field == "autostart_enabled" else True))
        target_val = not cur_val
        self.btn_autostart_enabled.set_disabled(True)
        self.btn_launch_with_widget.set_disabled(True)
        self._set_startup_feedback("正在更新启动配置，请稍候...")

        def worker():
            try:
                status, data = backend_api_request(
                    "POST", "/api/config/autostart",
                    payload={field: target_val},
                    timeout=12.0
                )
                def done():
                    if not self.root.winfo_exists():
                        return
                    self.btn_autostart_enabled.set_disabled(False)
                    self.btn_launch_with_widget.set_disabled(False)
                    if status == 200 and isinstance(data, dict) and data.get("status") == "ok":
                        self.app.autostart_info.update({
                            "autostart_enabled": bool(data.get("autostart_enabled", False)),
                            "launch_with_widget": bool(data.get("launch_with_widget", True)),
                        })
                        self._sync_autostart_buttons()
                        self._set_startup_feedback("✓ " + (data.get("message") or "启动配置已更新"))
                    else:
                        msg = (data.get("message") if isinstance(data, dict) else None) or f"更新失败 (HTTP {status})"
                        self._sync_autostart_buttons()
                        self._set_startup_feedback(msg, is_error=True)
                self.root.after(0, done)
            except Exception as e:
                def err_done(err=e):
                    if not self.root.winfo_exists():
                        return
                    self.btn_autostart_enabled.set_disabled(False)
                    self.btn_launch_with_widget.set_disabled(False)
                    self._sync_autostart_buttons()
                    self._set_startup_feedback(f"更新失败: {err}", is_error=True)
                self.root.after(0, err_done)

        threading.Thread(target=worker, daemon=True).start()

    def _set_storage_feedback(self, msg, is_error=False):
        if not self.root.winfo_exists():
            return
        th = get_theme(self.app.cfg.get("theme", "dark"))
        self.lbl_st_feedback.configure(text=msg, fg=th["c_danger"] if is_error else th["c_down"])

    def on_browse_db_file(self):
        cur = self.storage_path_var.get().strip() or self._storage_info.get("db_file", "")
        init_dir = os.path.dirname(cur) if cur and os.path.exists(os.path.dirname(cur)) else BASE_DIR
        chosen = filedialog.asksaveasfilename(
            parent=self.root,
            title="选择或新建流量数据库存储文件",
            initialdir=init_dir,
            initialfile=os.path.basename(cur) if cur else "traffic_history.db",
            defaultextension=".db",
            filetypes=[("SQLite 数据库", "*.db *.sqlite *.sqlite3"), ("所有文件", "*.*")]
        )
        if chosen:
            self.storage_path_var.set(os.path.normpath(chosen))

    def on_browse_db_dir(self):
        cur = self.storage_path_var.get().strip() or self._storage_info.get("db_file", "")
        init_dir = os.path.dirname(cur) if cur and os.path.exists(os.path.dirname(cur)) else BASE_DIR
        chosen_dir = filedialog.askdirectory(
            parent=self.root,
            title="选择流量数据库存放目录",
            initialdir=init_dir
        )
        if chosen_dir:
            self.storage_path_var.set(os.path.normpath(os.path.join(chosen_dir, "traffic_history.db")))

    def on_reset_default_storage(self):
        default_p = self._storage_info.get("default_db_file") or os.path.abspath(nm_config.default_db_file())
        self.storage_path_var.set(default_p)
        self._set_storage_feedback("已填入默认路径，点击「保存并热切换路径」生效")

    def on_open_storage_dir(self):
        cur = self._storage_info.get("db_file") or self.storage_path_var.get().strip()
        if cur:
            open_path_in_explorer(cur)

    def on_save_storage_path(self):
        target = self.storage_path_var.get().strip()
        if not target:
            self._set_storage_feedback("请先输入或选择有效的本地存储文件路径", is_error=True)
            return
        migrate = (self.migrate_mode_var.get() == "migrate")
        self.btn_save_storage.set_disabled(True)
        self.btn_save_storage.configure(text="正在迁移并切换...")
        self._set_storage_feedback("正在安全刷盘并切换数据库路径，请稍候...")

        def worker():
            try:
                status, data = backend_api_request(
                    "POST", "/api/config/storage",
                    payload={"db_file": target, "migrate": migrate},
                    timeout=90.0
                )
                def done():
                    if not self.root.winfo_exists():
                        return
                    self.btn_save_storage.set_disabled(False)
                    self.btn_save_storage.configure(text="保存并热切换路径")
                    if status == 200 and data.get("status") == "ok":
                        self._apply_storage_info(data, sync_input=True)
                        self._set_storage_feedback(data.get("message") or "存储路径切换成功")
                        self.app.trigger_refresh()
                    else:
                        self._set_storage_feedback(data.get("message") or f"切换失败 (HTTP {status})", is_error=True)
                self.root.after(0, done)
            except Exception as e:
                def err_done(err=e):
                    if not self.root.winfo_exists():
                        return
                    self.btn_save_storage.set_disabled(False)
                    self.btn_save_storage.configure(text="保存并热切换路径")
                    self._set_storage_feedback(f"请求失败: {err}", is_error=True)
                self.root.after(0, err_done)

        threading.Thread(target=worker, daemon=True).start()

    def on_vacuum_db(self):
        self.btn_vacuum_db.set_disabled(True)
        self.btn_vacuum_db.configure(text="正在压缩优化...")
        self._set_storage_feedback("正在执行 SQLite VACUUM 碎片整理，请稍候...")

        def worker():
            try:
                status, data = backend_api_request("POST", "/api/db/vacuum", payload={}, timeout=90.0)
                def done():
                    if not self.root.winfo_exists():
                        return
                    self.btn_vacuum_db.set_disabled(False)
                    self.btn_vacuum_db.configure(text="压缩优化数据库 (VACUUM)")
                    if status == 200 and data.get("status") == "ok":
                        self._apply_storage_info(data, sync_input=False)
                        before_s = format_bytes(data.get("before_bytes", 0))
                        after_s = format_bytes(data.get("after_bytes", 0))
                        saved_s = format_bytes(data.get("saved_bytes", 0))
                        self._set_storage_feedback(f"数据库压缩完成：{before_s} → {after_s}（释放 {saved_s}）")
                    else:
                        self._set_storage_feedback(data.get("message") or "压缩失败", is_error=True)
                self.root.after(0, done)
            except Exception as e:
                def err_done(err=e):
                    if not self.root.winfo_exists():
                        return
                    self.btn_vacuum_db.set_disabled(False)
                    self.btn_vacuum_db.configure(text="压缩优化数据库 (VACUUM)")
                    self._set_storage_feedback(f"压缩请求失败: {err}", is_error=True)
                self.root.after(0, err_done)

        threading.Thread(target=worker, daemon=True).start()

    @staticmethod
    def _sync_treeview(tree, rows):
        """原位增量更新 Treeview 行数据，消除滚动复位与画面闪烁"""
        existing = tree.get_children()
        n_exist = len(existing)
        n_new = len(rows)

        for i in range(min(n_exist, n_new)):
            tag = "even" if i % 2 == 1 else "odd"
            tree.item(existing[i], values=rows[i], tags=(tag,))

        if n_new > n_exist:
            for i in range(n_exist, n_new):
                tag = "even" if i % 2 == 1 else "odd"
                tree.insert("", "end", values=rows[i], tags=(tag,))
        elif n_exist > n_new:
            for iid in existing[n_new:]:
                tree.delete(iid)

    def open_web_dashboard(self):
        if not self.is_pinned:
            try:
                self.root.attributes("-topmost", False)
            except Exception:
                pass
        t_key = self.app.cfg.get("theme", "dark")
        open_url_on_default_desktop(nm_config.dashboard_url(t_key))

    def _refresh_tables_only(self):
        if not self.root.winfo_exists():
            return
        with self.app.data_lock:
            d = self.app.latest_data.copy()
        self._render_tables(d)

    def _render_tables(self, d):
        kw = self.search_var.get().strip().lower()
        rtd = d.get("route_today") or {}
        p_info = rtd.get("proxy") or {}
        d_info = rtd.get("direct") or {}
        p_tot = p_info.get("total", 0)
        d_tot = d_info.get("total", 0)
        rt_sum = (p_tot + d_tot) or 1

        # 1. 今日消耗排行表（带真像素级双色圆角进度条与奖牌徽章）
        ranking = d.get("ranking", [])
        rank_rows = []
        for r in ranking[:50]:
            pname = str(r.get("process_name", "-"))
            if kw and kw not in pname.lower():
                continue
            pb = r.get("proxy", 0) or 0
            db = r.get("direct", 0) or 0
            rt_s = pb + db
            p_ratio = (pb / rt_s) if rt_s > 0 else None
            rank_rows.append({
                "_key": pname,
                "rank": r.get("rank", "-"),
                "proc": pname,
                "total": format_bytes(r.get("total", 0)),
                "proxy": format_bytes(pb) if pb > 0 else "—",
                "direct": format_bytes(db) if db > 0 else "—",
                "down": format_bytes(r.get("download", 0)),
                "up": format_bytes(r.get("upload", 0)),
                "pct": {"pct": r.get("pct", 0), "proxy_ratio": p_ratio}
            })
        self.table_rank.set_rows(rank_rows)

        # 2. 代理节点与分流明细表
        th = get_theme(self.app.cfg.get("theme", "dark"))
        nodes_list = rtd.get("nodes") or []
        all_routes = []
        if d_tot > 0:
            all_routes.append({
                "node": "DIRECT (本地直连出站)",
                "type": "直连",
                "total": d_tot,
                "download": d_info.get("download", 0),
                "upload": d_info.get("upload", 0)
            })
        for n_item in nodes_list:
            all_routes.append({
                "node": str(n_item.get("node", "未知节点")),
                "type": "代理",
                "total": n_item.get("total", 0),
                "download": n_item.get("download", 0),
                "upload": n_item.get("upload", 0)
            })
        all_routes.sort(key=lambda x: x["total"], reverse=True)
        node_rows = []
        for idx, item in enumerate(all_routes, 1):
            pct_val = (item["total"] / rt_sum * 100) if (p_tot + d_tot) > 0 else 0
            bar_c = th["c_proxy_bar"] if item["type"] == "代理" else th["c_direct_bar"]
            node_rows.append({
                "_key": item["node"],
                "rank": idx,
                "node": item["node"],
                "type": item["type"],
                "total": format_bytes(item["total"]),
                "down": format_bytes(item["download"]),
                "up": format_bytes(item["upload"]),
                "pct": {"pct": pct_val, "color": bar_c}
            })
        self.table_nodes.set_rows(node_rows)

        # 3. 实时活跃进程表
        proc_speeds = d.get("process_speeds", {})
        active_list = sorted(proc_speeds.items(), key=lambda x: (x[1].get("down", 0) + x[1].get("up", 0)), reverse=True)
        rt_rows = []
        for proc, s in active_list:
            if kw and kw not in str(proc).lower():
                continue
            rt_type = s.get("route", "direct")
            node_str = s.get("node", "DIRECT")
            if rt_type == "proxy":
                route_disp = f"代理 · {node_str}"
            elif rt_type == "mixed":
                route_disp = f"混合 · {node_str}"
            else:
                route_disp = "直连 (DIRECT)"
            rt_rows.append((proc, route_disp, format_speed(s.get("down", 0)), format_speed(s.get("up", 0))))
        if not rt_rows:
            rt_rows.append(("当前暂无高频传输进程" if not kw else f"未匹配到活跃进程 \"{kw}\"", "-", "0 B/s", "0 B/s"))
        self._sync_treeview(self.tree_rt, rt_rows)

    def update_content(self):
        if not self.root.winfo_exists():
            return

        with self.app.data_lock:
            d = self.app.latest_data.copy()
            hist_dl = list(self.app.history_down)
            hist_ul = list(self.app.history_up)

        th = get_theme(self.app.cfg.get("theme", "dark"))
        rtd = d.get("route_today") or {}
        p_info = rtd.get("proxy") or {}
        d_info = rtd.get("direct") or {}
        p_tot = p_info.get("total", 0)
        d_tot = d_info.get("total", 0)
        rt_sum = (p_tot + d_tot) or 1
        p_pct = p_tot / rt_sum * 100 if (p_tot + d_tot) > 0 else 0.0
        d_pct = d_tot / rt_sum * 100 if (p_tot + d_tot) > 0 else 0.0

        st_info = d.get("storage")
        if isinstance(st_info, dict) and st_info.get("db_file"):
            self._apply_storage_info(st_info, sync_input=not self._storage_loaded)

        if d.get("connected"):
            self.conn_pill.configure(text="● 运行中", fg=th["c_down"])

            # Card 1: 今日总用量
            self.card_td.lbl_val.configure(text=format_bytes(d["today_total"]))
            self.card_td.lbl_dl.configure(text=f"↓ {format_bytes_short(d['today_dl'])}")
            self.card_td.lbl_ul.configure(text=f"↑ {format_bytes_short(d['today_ul'])}")

            # Card 2: 分流卡片
            self.card_split.lbl_ratio_badge.configure(text=f"{p_pct:.1f}% 代理")
            self.card_split.split_bar.set_ratio(p_pct, d_pct)
            self.card_split.lbl_p_val.configure(text=f"{format_bytes(p_tot)} ({p_pct:.1f}%)")
            self.card_split.lbl_d_val.configure(text=f"{format_bytes(d_tot)} ({d_pct:.1f}%)")

            # Card 3 & 4: 实时速度与波形
            self.card_dl.lbl_val.configure(text=f"↓ {format_speed(d['down_speed'])}")
            self.card_dl.lbl_sub.configure(
                text=f"代 {format_speed(d.get('proxy_down_speed', 0))} · 直 {format_speed(d.get('direct_down_speed', 0))}"
            )
            self.card_dl.spark.update_values(hist_dl)

            self.card_ul.lbl_val.configure(text=f"↑ {format_speed(d['up_speed'])}")
            self.card_ul.lbl_sub.configure(
                text=f"代 {format_speed(d.get('proxy_up_speed', 0))} · 直 {format_speed(d.get('direct_up_speed', 0))}"
            )
            self.card_ul.spark.update_values(hist_ul)

            p_spd = format_speed(d.get("proxy_speed", 0))
            d_spd = format_speed(d.get("direct_speed", 0))
            collector = d.get("collector") or {}
            if collector.get("state", "ok") != "ok":
                self.conn_pill.configure(text="● 采集异常", fg=th["c_today"])
                self.lbl_status.configure(
                    text=f"● {collector.get('message', '采集异常')}",
                    fg=th["c_today"]
                )
            elif collector.get("last_write_error"):
                self.conn_pill.configure(text="● 写入待重试", fg=th["c_today"])
                self.lbl_status.configure(
                    text=f"● 数据库写入失败，{collector.get('pending_rows', 0)} 组数据待重试：{collector['last_write_error']}",
                    fg=th["c_today"]
                )
            else:
                self.conn_pill.configure(text="● 运行中", fg=th["c_down"])
                self.lbl_status.configure(
                    text=f"● 服务连接正常  ·  实时代理 {p_spd}  ·  实时直连 {d_spd}",
                    fg=th["c_down"]
                )
        else:
            self.conn_pill.configure(text="● 连接中", fg=th["c_today"])
            self.card_td.lbl_val.configure(text="连接中...")
            self.card_dl.lbl_val.configure(text="↓ 0 B/s")
            self.card_ul.lbl_val.configure(text="↑ 0 B/s")
            self.lbl_status.configure(text="● 正在连接后台监控服务...", fg=th["c_today"])

        self._render_tables(d)
        self.root.after(1000, self.update_content)

    def on_close(self):
        try:
            self.root.destroy()
        except Exception:
            pass
        self.app.detail_window = None


class MiniWidgetApp:
    def __init__(self, auto_open_detail=True):
        self.cfg = load_config()
        self.autostart_info = read_local_autostart_fallback()
        try:
            self._cfg_mtime = os.path.getmtime(CONFIG_FILE) if os.path.exists(CONFIG_FILE) else 0
        except Exception:
            self._cfg_mtime = 0
        self.root = tk.Tk()
        self.root.title("NetMonitor Mini")

        self.root.overrideredirect(True)
        self.apply_topmost()
        self.apply_alpha()

        if os.path.exists(ICON_FILE):
            try:
                self.root.iconbitmap(ICON_FILE)
            except Exception:
                pass

        self.detail_window = None

        self.drag_offset_x = 0
        self.drag_offset_y = 0
        self.press_x = 0
        self.press_y = 0
        self.press_win_x = 0
        self.press_win_y = 0
        self.has_dragged = False
        self.is_dragging = False
        self.last_click_time = 0
        self.last_trigger_time = 0

        self.latest_data = {
            "down_speed": 0.0,
            "up_speed": 0.0,
            "proxy_down_speed": 0.0,
            "proxy_up_speed": 0.0,
            "direct_down_speed": 0.0,
            "direct_up_speed": 0.0,
            "proxy_speed": 0.0,
            "direct_speed": 0.0,
            "today_total": 0,
            "today_dl": 0,
            "today_ul": 0,
            "route_today": None,
            "process_speeds": {},
            "ranking": [],
            "storage": None,
            "collector": {},
            "connected": False
        }
        self.history_down = collections.deque([0.0] * 36, maxlen=36)
        self.history_up = collections.deque([0.0] * 36, maxlen=36)

        self.data_lock = threading.Lock()
        self.running = True
        self.consecutive_fails = 0
        self._ever_connected = False
        self._http_conn = None
        self._http_conn_lock = threading.Lock()
        self._last_err_log_time = 0

        self.tooltip = Tooltip(self)

        th = get_theme(self.cfg.get("theme", "dark"))
        self.canvas = tk.Canvas(
            self.root,
            bg=th["card_bg"],
            highlightthickness=1,
            highlightbackground=th["border"],
            bd=0
        )
        self.canvas.pack(fill="both", expand=True)

        self.init_ui_elements()
        self.apply_theme_to_widget()
        self.apply_layout(self.cfg.get("layout", "horizontal"), initial=True)
        apply_win11_dwm(self.root, th, is_capsule=True)

        self.bind_events()
        self.start_ipc_server()
        try:
            nm_windows.write_pid(nm_config.WIDGET_PID)
        except OSError:
            pass

        self.fetch_thread = threading.Thread(target=self.background_fetch_loop, daemon=True)
        self.fetch_thread.start()

        self.update_gui_loop()
        self.refresh_autostart_async()
        if auto_open_detail:
            self.root.after(300, self.open_or_focus_detail_window)

    def start_ipc_server(self):
        """本地 IPC 监听：端口冲突（如 10013）时自动顺延备用端口并写入 widget_runtime.json"""
        def ipc_loop():
            srv = None
            bound_port = None
            candidates = [IPC_PORT] + [p for p in nm_config.IPC_FALLBACK_PORTS if p != IPC_PORT] + [0]
            for port in candidates:
                cand = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                if not nm_config.IS_WINDOWS:
                    cand.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                try:
                    cand.bind(("127.0.0.1", port))
                    cand.listen(5)
                    srv = cand
                    bound_port = srv.getsockname()[1]
                    break
                except OSError:
                    try:
                        cand.close()
                    except OSError:
                        pass
            if srv is None:
                log_event("无法绑定任何本地 IPC 端口，单实例唤醒功能将不可用")
                return

            self.ipc_srv = srv
            self.ipc_port = bound_port
            if bound_port != IPC_PORT:
                log_event(f"默认 IPC 端口 {IPC_PORT} 不可用，已自动顺延至备用端口 {bound_port}")
            try:
                nm_config.write_runtime_state(
                    nm_config.WIDGET_RUNTIME, {"pid": os.getpid(), "ipc_port": bound_port}
                )
            except OSError:
                pass

            while self.running:
                try:
                    conn, _ = srv.accept()
                    conn.settimeout(1.0)
                    data = conn.recv(1024)
                    try:
                        conn.sendall(b"NM_OK\n")
                    except OSError:
                        pass
                    conn.close()
                    if b"EXIT" in data:
                        log_event("IPC 接收到 EXIT 退出指令，正在安全关闭悬浮窗")
                        self.root.after(0, self.close_widget)
                        break
                    if b"WAKE_DETAIL" in data:
                        log_event("IPC 接收到 WAKE_DETAIL 唤醒指令，正在置顶悬浮窗并调出详情窗口")
                        def wake_all():
                            try:
                                self.root.deiconify()
                                self.apply_topmost()
                                self.root.lift()
                            except Exception:
                                pass
                            self.open_or_focus_detail_window()
                        self.root.after(0, wake_all)
                except Exception:
                    break

        t = threading.Thread(target=ipc_loop, daemon=True)
        t.start()

    def apply_topmost(self):
        is_top = self.cfg.get("topmost", True)
        self.root.attributes("-topmost", is_top)

    def apply_alpha(self):
        alpha = float(self.cfg.get("alpha", 0.95))
        try:
            self.root.attributes("-alpha", alpha)
        except Exception:
            pass

    def init_ui_elements(self):
        """初始化悬浮窗固定槽位文本对象（累计用量在前，实时速度在后，零抖动）"""
        c = self.canvas
        self.bg_usage_zone = c.create_rectangle(0, 0, 0, 0, outline="")
        self.top_glow_usage = c.create_line(0, 0, 0, 0, width=1)
        self.top_glow_speed = c.create_line(0, 0, 0, 0, width=1)

        self.item_dot = c.create_oval(0, 0, 0, 0, outline="")
        self.item_td_lbl = c.create_text(0, 0, text="今日", font=("Microsoft YaHei UI", 8, "bold"), anchor="w")
        self.item_td_val = c.create_text(0, 0, text="0.00 MB", font=("Consolas", 9, "bold"), anchor="e")

        self.item_sep1 = c.create_line(0, 0, 0, 0, width=1)

        self.item_dl_icon = c.create_text(0, 0, text="↓", font=("Segoe UI", 9, "bold"), anchor="w")
        self.item_dl_val = c.create_text(0, 0, text="0 B/s", font=("Consolas", 9, "bold"), anchor="e")

        self.item_sep2 = c.create_line(0, 0, 0, 0, width=1)

        self.item_ul_icon = c.create_text(0, 0, text="↑", font=("Segoe UI", 9, "bold"), anchor="w")
        self.item_ul_val = c.create_text(0, 0, text="0 B/s", font=("Consolas", 9, "bold"), anchor="e")

    def apply_theme_to_widget(self):
        th = get_theme(self.cfg.get("theme", "dark"))
        c = self.canvas
        c.config(bg=th["card_bg"], highlightbackground=th["border"])
        c.itemconfigure(self.bg_usage_zone, fill=th["usage_zone_bg"])
        c.itemconfigure(self.top_glow_usage, fill=th["c_today_bar"])
        c.itemconfigure(self.top_glow_speed, fill=th["c_up"])
        c.itemconfigure(self.item_td_lbl, fill=th["text_sub"])
        c.itemconfigure(self.item_td_val, fill=th["c_today"])
        c.itemconfigure(self.item_sep1, fill=th["sep_main"])
        c.itemconfigure(self.item_sep2, fill=th["sep_sub"])
        c.itemconfigure(self.item_dl_icon, fill=th["c_down"])
        c.itemconfigure(self.item_dl_val, fill=th["c_speed_val"])
        c.itemconfigure(self.item_ul_icon, fill=th["c_up"])
        c.itemconfigure(self.item_ul_val, fill=th["c_speed_val"])

    def set_theme(self, theme_key):
        if theme_key not in THEMES:
            return
        self.cfg["theme"] = theme_key
        save_config(self.cfg)
        try:
            self._cfg_mtime = os.path.getmtime(CONFIG_FILE)
        except Exception:
            pass
        self.apply_theme_to_widget()
        if self.detail_window and self.detail_window.root.winfo_exists():
            self.detail_window.apply_theme()

    def apply_layout(self, layout_name, initial=False):
        self.cfg["layout"] = layout_name
        height_mode = self.cfg.get("height_mode", "compact")
        c = self.canvas

        if layout_name == "card":
            if height_mode == "standard":
                w, h = 236, 48
                y1, y2 = 13, 36
                sep_y = 24
            else:
                w, h = 232, 44
                y1, y2 = 11, 33
                sep_y = 22

            c.coords(self.bg_usage_zone, 0, 0, w, sep_y)
            c.coords(self.top_glow_usage, 0, 0, w, 0)
            c.coords(self.top_glow_speed, 0, 0, 0, 0)

            c.coords(self.item_dot, 10, y1 - 3, 16, y1 + 3)
            c.coords(self.item_td_lbl, 22, y1)
            c.itemconfigure(self.item_td_lbl, text="今日用量")
            c.coords(self.item_td_val, w - 10, y1)

            c.coords(self.item_sep1, 0, sep_y, w, sep_y)

            mid_x = w // 2
            c.coords(self.item_dl_icon, 10, y2)
            c.coords(self.item_dl_val, mid_x - 8, y2)
            c.coords(self.item_sep2, mid_x, sep_y + 4, mid_x, h - 4)
            c.coords(self.item_ul_icon, mid_x + 8, y2)
            c.coords(self.item_ul_val, w - 10, y2)
        else:
            layout_name = "horizontal"
            self.cfg["layout"] = "horizontal"
            if height_mode == "standard":
                w, h = 348, 28
                y_mid = 14
            else:
                w, h = 342, 24
                y_mid = 12

            s1_end = 124
            s2_end = 233

            c.coords(self.bg_usage_zone, 0, 0, s1_end, h)
            c.coords(self.top_glow_usage, 0, 0, s1_end, 0)
            c.coords(self.top_glow_speed, s1_end + 1, 0, w, 0)

            c.coords(self.item_dot, 8, y_mid - 3, 14, y_mid + 3)
            c.coords(self.item_td_lbl, 19, y_mid)
            c.itemconfigure(self.item_td_lbl, text="今日")
            c.coords(self.item_td_val, s1_end - 8, y_mid)

            c.coords(self.item_sep1, s1_end, 0, s1_end, h)

            c.coords(self.item_dl_icon, s1_end + 8, y_mid)
            c.coords(self.item_dl_val, s2_end - 8, y_mid)

            c.coords(self.item_sep2, s2_end, 4, s2_end, h - 4)

            c.coords(self.item_ul_icon, s2_end + 8, y_mid)
            c.coords(self.item_ul_val, w - 8, y_mid)

        c.config(width=w, height=h)
        self.current_w = w
        self.current_h = h

        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()

        cur_x = self.cfg.get("x")
        cur_y = self.cfg.get("y")

        if cur_x is None:
            cur_x = screen_w - w - 80
            self.cfg["x"] = cur_x
        if cur_y is None:
            cur_y = 80
            self.cfg["y"] = cur_y

        cur_x = max(0, min(screen_w - w, cur_x))
        cur_y = max(0, min(screen_h - h, cur_y))

        self.root.geometry(f"{w}x{h}+{cur_x}+{cur_y}")
        save_config(self.cfg)

    def bind_events(self):
        c = self.canvas
        c.bind("<Button-1>", self.on_mouse_down)
        c.bind("<B1-Motion>", self.on_mouse_drag)
        c.bind("<ButtonRelease-1>", self.on_mouse_up)
        c.bind("<Double-Button-1>", self.on_double_click_handler)
        c.bind("<Double-1>", self.on_double_click_handler)
        c.bind("<Button-3>", self.show_context_menu)

        self.root.bind("<Double-Button-1>", self.on_double_click_handler)
        self.root.bind("<Double-1>", self.on_double_click_handler)

        c.bind("<Enter>", self.on_mouse_enter)
        c.bind("<Leave>", self.on_mouse_leave)

    def on_mouse_down(self, event):
        self.press_x = event.x_root
        self.press_y = event.y_root
        self.press_win_x = self.root.winfo_x()
        self.press_win_y = self.root.winfo_y()
        self.has_dragged = False
        self.is_dragging = True

    def on_mouse_drag(self, event):
        if self.cfg.get("locked", False) or not self.is_dragging:
            return

        dx = event.x_root - self.press_x
        dy = event.y_root - self.press_y

        if not self.has_dragged:
            if abs(dx) + abs(dy) >= 6:
                self.has_dragged = True
                self.tooltip.hide()
            else:
                return

        new_x = self.press_win_x + dx
        new_y = self.press_win_y + dy

        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        w = getattr(self, "current_w", self.root.winfo_width())
        h = getattr(self, "current_h", self.root.winfo_height())
        new_x = max(0, min(sw - w, new_x))
        new_y = max(0, min(sh - h, new_y))

        self.root.geometry(f"+{new_x}+{new_y}")

    def on_mouse_up(self, event):
        self.is_dragging = False
        if self.has_dragged:
            self.cfg["x"] = self.root.winfo_x()
            self.cfg["y"] = self.root.winfo_y()
            save_config(self.cfg)
        else:
            now = time.time()
            diff = now - self.last_click_time
            if 0.05 < diff < 0.42:
                self.last_click_time = 0
                log_event(f"on_mouse_up: 手动双击判定触发 (间隔 {diff:.3f}s)")
                self.on_double_click_handler()
                return
            self.last_click_time = now

    def on_double_click_handler(self, event=None):
        now = time.time()
        if now - self.last_trigger_time < 0.35:
            return
        self.last_trigger_time = now
        log_event("on_double_click_handler 触发")

        th = get_theme(self.cfg.get("theme", "dark"))
        try:
            self.canvas.config(highlightbackground=th["border_hover"])
            self.root.after(250, lambda: self.canvas.config(highlightbackground=th["border"]) if self.root.winfo_exists() else None)
        except Exception:
            pass

        self.open_or_focus_detail_window()

    def open_or_focus_detail_window(self, initial_tab="rank"):
        log_event(f"open_or_focus_detail_window 触发 (tab={initial_tab})")
        try:
            if self.detail_window and self.detail_window.root.winfo_exists():
                log_event("DetailWindow 窗口已存在，置顶激活至前台")
                if initial_tab:
                    self.detail_window.switch_tab(initial_tab)
                bring_window_to_foreground(self.detail_window.root, getattr(self.detail_window, "is_pinned", False))
            else:
                log_event("创建全新 DetailWindow 窗口")
                self.detail_window = DetailWindow(self, initial_tab=initial_tab)
        except Exception as e:
            import traceback
            log_event(f"open_or_focus_detail_window 异常: {e}\n{traceback.format_exc()}")

    def on_mouse_enter(self, event):
        th = get_theme(self.cfg.get("theme", "dark"))
        if not self.cfg.get("locked", False):
            self.canvas.config(cursor="fleur", highlightbackground=th["border_hover"])
        else:
            self.canvas.config(cursor="arrow", highlightbackground=th["border_hover"])

        def get_tooltip_text():
            with self.data_lock:
                d = self.latest_data.copy()
            if not d["connected"]:
                return "NetMonitor 服务连接中...\n(正在自动拉起并校验本地监控服务)"

            route_lines = ""
            rtd = d.get("route_today")
            if rtd:
                p_tot = rtd.get("proxy", {}).get("total", 0)
                d_tot = rtd.get("direct", {}).get("total", 0)
                s = (p_tot + d_tot) or 1
                route_lines = (
                    f"  走代理用量   :  {format_bytes(p_tot)}  ({p_tot / s * 100:.1f}%)\n"
                    f"  走直连用量   :  {format_bytes(d_tot)}  ({d_tot / s * 100:.1f}%)\n"
                )
            return (
                f"NetMonitor 流量监控 · {th['short']}\n"
                f"──────────────────────────\n"
                f"  今日总用量   :  {format_bytes(d['today_total'])}\n"
                f"    ├─ 下载量  :  {format_bytes(d['today_dl'])}\n"
                f"    └─ 上传量  :  {format_bytes(d['today_ul'])}\n"
                f"{route_lines}"
                f"──────────────────────────\n"
                f"  实时下行     :  {format_speed(d['down_speed'])}\n"
                f"  实时上行     :  {format_speed(d['up_speed'])}\n"
                f"  代理 / 直连  :  {format_speed(d.get('proxy_speed', 0))} / {format_speed(d.get('direct_speed', 0))}\n"
                f"──────────────────────────\n"
                f"双击：打开桌面监控中心  │  右键：主题与存储设置"
            )
        self.tooltip.schedule(get_tooltip_text, event)

    def on_mouse_leave(self, event):
        th = get_theme(self.cfg.get("theme", "dark"))
        self.canvas.config(cursor="", highlightbackground=th["border"])
        self.tooltip.hide()

    def show_context_menu(self, event):
        self.tooltip.hide()
        th = get_theme(self.cfg.get("theme", "dark"))
        menu = tk.Menu(
            self.root, tearoff=0,
            bg=th["card_bg"], fg=th["text_main"],
            activebackground=th["accent"], activeforeground="#ffffff",
            font=("Microsoft YaHei UI", 9)
        )

        menu.add_command(label="打开桌面监控中心 (APP)", command=lambda: self.open_or_focus_detail_window("rank"))
        menu.add_command(label="本地存储路径与系统设置...", command=lambda: self.open_or_focus_detail_window("settings"))
        menu.add_command(
            label="打开网页版高级看板 ↗",
            command=lambda: open_url_on_default_desktop(nm_config.dashboard_url(self.cfg.get("theme", "dark")))
        )
        menu.add_separator()

        theme_menu = tk.Menu(
            menu, tearoff=0,
            bg=th["card_bg"], fg=th["text_main"],
            activebackground=th["accent"], activeforeground="#ffffff",
            font=("Microsoft YaHei UI", 9)
        )
        cur_t = self.cfg.get("theme", "dark")
        for t_key in THEME_ORDER:
            t_info = THEMES[t_key]
            prefix = "● " if t_key == cur_t else "   "
            theme_menu.add_command(
                label=f"{prefix}{t_info['name']}",
                command=lambda k=t_key: self.set_theme(k)
            )
        menu.add_cascade(label=f"界面主题风格 ({th['short']})", menu=theme_menu)

        # 开机启动与悬浮窗偏好子菜单（即时读取本地状态，零卡顿）
        self.autostart_info.update(read_local_autostart_fallback())
        startup_menu = tk.Menu(
            menu, tearoff=0,
            bg=th["card_bg"], fg=th["text_main"],
            activebackground=th["accent"], activeforeground="#ffffff",
            font=("Microsoft YaHei UI", 9)
        )
        auto_on = bool(self.autostart_info.get("autostart_enabled", False))
        widget_on = bool(self.autostart_info.get("launch_with_widget", True))
        startup_menu.add_command(
            label=("✓ Windows 开机自动启动" if auto_on else "   Windows 开机自动启动"),
            command=lambda: self.toggle_autostart_field("autostart_enabled")
        )
        startup_menu.add_command(
            label=("✓ 启动时显示桌面悬浮窗" if widget_on else "   启动时显示桌面悬浮窗"),
            command=lambda: self.toggle_autostart_field("launch_with_widget")
        )
        menu.add_cascade(label="开机自启与启动设置", menu=startup_menu)

        top_text = "✓ 悬浮窗始终置顶" if self.cfg.get("topmost", True) else "   悬浮窗始终置顶"
        menu.add_command(label=top_text, command=self.toggle_topmost)

        lock_text = "✓ 锁定悬浮窗位置" if self.cfg.get("locked", False) else "   锁定悬浮窗位置"
        menu.add_command(label=lock_text, command=self.toggle_locked)

        style_text = "切换为双行卡片模式" if self.cfg.get("layout", "horizontal") == "horizontal" else "切换为单行胶囊模式"
        menu.add_command(label=style_text, command=self.toggle_layout)

        h_menu = tk.Menu(
            menu, tearoff=0,
            bg=th["card_bg"], fg=th["text_main"],
            activebackground=th["accent"], activeforeground="#ffffff",
            font=("Microsoft YaHei UI", 9)
        )
        cur_hm = self.cfg.get("height_mode", "compact")
        lbl_compact = "✓ 极窄精简 (24px)" if cur_hm == "compact" else "   极窄精简 (24px)"
        lbl_standard = "✓ 标准舒适 (28px)" if cur_hm == "standard" else "   标准舒适 (28px)"
        h_menu.add_command(label=lbl_compact, command=lambda: self.set_height_mode("compact"))
        h_menu.add_command(label=lbl_standard, command=lambda: self.set_height_mode("standard"))
        menu.add_cascade(label="悬浮窗厚度规格", menu=h_menu)

        alpha_menu = tk.Menu(
            menu, tearoff=0,
            bg=th["card_bg"], fg=th["text_main"],
            activebackground=th["accent"], activeforeground="#ffffff",
            font=("Microsoft YaHei UI", 9)
        )
        for val, lbl in [(1.0, "100% 不透明"), (0.95, "95% 标准"), (0.85, "85% 微透"), (0.7, "70% 半透")]:
            alpha_menu.add_command(label=lbl, command=lambda v=val: self.set_alpha(v))
        menu.add_cascade(label="悬浮窗透明度", menu=alpha_menu)

        menu.add_separator()
        menu.add_command(label="立即刷新数据", command=self.trigger_refresh)
        menu.add_command(label="关闭悬浮窗", command=self.close_widget)
        menu.add_command(label="彻底退出全部服务", command=self.exit_all)

        menu.tk_popup(event.x_root, event.y_root)

    def toggle_topmost(self):
        cur = self.cfg.get("topmost", True)
        self.cfg["topmost"] = not cur
        self.apply_topmost()
        save_config(self.cfg)

    def toggle_layout(self):
        new_layout = "card" if self.cfg.get("layout", "horizontal") == "horizontal" else "horizontal"
        self.apply_layout(new_layout)

    def set_height_mode(self, mode):
        self.cfg["height_mode"] = mode
        self.apply_layout(self.cfg.get("layout", "horizontal"))
        save_config(self.cfg)

    def toggle_locked(self):
        cur = self.cfg.get("locked", False)
        self.cfg["locked"] = not cur
        if self.cfg["locked"]:
            self.canvas.config(cursor="arrow")
        else:
            self.canvas.config(cursor="fleur")
        save_config(self.cfg)

    def set_alpha(self, val):
        self.cfg["alpha"] = val
        self.apply_alpha()
        save_config(self.cfg)

    def refresh_autostart_async(self):
        def worker():
            try:
                status, data = backend_api_request("GET", "/api/config/autostart", timeout=3.0)
                if status == 200 and isinstance(data, dict):
                    self.autostart_info.update({
                        "autostart_enabled": bool(data.get("autostart_enabled", False)),
                        "launch_with_widget": bool(data.get("launch_with_widget", True)),
                    })
                    if self.detail_window and self.detail_window.root.winfo_exists():
                        self.root.after(0, self.detail_window._sync_autostart_buttons)
            except Exception:
                pass
        threading.Thread(target=worker, daemon=True).start()

    def toggle_autostart_field(self, field):
        cur_val = bool(self.autostart_info.get(field, False if field == "autostart_enabled" else True))
        target_val = not cur_val

        def worker():
            try:
                status, data = backend_api_request(
                    "POST", "/api/config/autostart",
                    payload={field: target_val},
                    timeout=12.0
                )
                if status == 200 and isinstance(data, dict) and data.get("status") == "ok":
                    self.autostart_info.update({
                        "autostart_enabled": bool(data.get("autostart_enabled", False)),
                        "launch_with_widget": bool(data.get("launch_with_widget", True)),
                    })
                    msg = data.get("message") or "启动配置已更新"
                    log_event(f"右键菜单切换启动设置成功: {msg}")
                    def sync_ui():
                        if self.detail_window and self.detail_window.root.winfo_exists():
                            self.detail_window._sync_autostart_buttons()
                            self.detail_window._set_startup_feedback("✓ " + msg)
                    self.root.after(0, sync_ui)
            except Exception as e:
                log_event(f"右键菜单切换启动设置失败: {e}")

        threading.Thread(target=worker, daemon=True).start()

    def trigger_refresh(self):
        threading.Thread(target=self.fetch_stats_once, daemon=True).start()

    def close_widget(self):
        self.running = False
        self._close_http_conn()
        nm_windows.remove_pid(nm_config.WIDGET_PID)
        nm_config.remove_runtime_state(nm_config.WIDGET_RUNTIME)
        if self.detail_window and self.detail_window.root.winfo_exists():
            try:
                self.detail_window.root.destroy()
            except Exception:
                pass
        self.root.destroy()
        sys.exit(0)

    def exit_all(self):
        self.running = False
        try:
            for msg in nm_windows.stop_monitor():
                log_event(msg)
        except Exception as e:
            log_event(f"停止后台服务失败: {e}")
        self.close_widget()

    def _close_http_conn(self):
        with self._http_conn_lock:
            if self._http_conn is not None:
                try:
                    self._http_conn.close()
                except Exception:
                    pass
                self._http_conn = None

    def _http_get_json(self, host, port, path, timeout=1.8):
        """使用 HTTP/1.1 Keep-Alive 持久连接直连本地服务（绕过系统代理、避免每秒消耗短端口）"""
        with self._http_conn_lock:
            for attempt in range(2):
                if self._http_conn is None or self._http_conn.host != host or self._http_conn.port != port:
                    if self._http_conn is not None:
                        try:
                            self._http_conn.close()
                        except Exception:
                            pass
                    self._http_conn = http.client.HTTPConnection(host, port, timeout=timeout)
                try:
                    self._http_conn.request("GET", path, headers={
                        "User-Agent": "NetMonitorMini/2.0",
                        "Connection": "keep-alive"
                    })
                    resp = self._http_conn.getresponse()
                    raw = resp.read()
                    if resp.status == 200:
                        return json.loads(raw.decode("utf-8"))
                    raise RuntimeError(f"HTTP {resp.status}")
                except (http.client.HTTPException, ConnectionResetError, ConnectionAbortedError, BrokenPipeError, OSError):
                    try:
                        self._http_conn.close()
                    except Exception:
                        pass
                    self._http_conn = None
                    if attempt == 0:
                        continue
                    raise

    def fetch_stats_once(self):
        try:
            data = None
            last_err = None
            endpoints = get_active_api_endpoints()

            if self._http_conn is None:
                open_ports = set()
                for h, p, _ in endpoints:
                    if (h, p) not in open_ports and is_tcp_port_open(h, p, timeout=0.35):
                        open_ports.add((h, p))
                        break
                if not open_ports:
                    h0, p0, _ = endpoints[0]
                    raise ConnectionRefusedError(f"端口 {h0}:{p0} 未监听")

            for host, port, path in endpoints:
                try:
                    data = self._http_get_json(host, port, path, timeout=1.8)
                    if data:
                        break
                except Exception as e:
                    last_err = e
                    continue

            if not data:
                raise last_err or RuntimeError("无法连接到监控数据接口")

            rt = data.get("realtime", {})
            today = data.get("overview", {}).get("today", {})
            dl_spd = rt.get("current_down_speed", 0.0)
            ul_spd = rt.get("current_up_speed", 0.0)

            with self.data_lock:
                self.latest_data["down_speed"] = dl_spd
                self.latest_data["up_speed"] = ul_spd
                self.latest_data["proxy_down_speed"] = rt.get("proxy_down_speed", 0.0)
                self.latest_data["proxy_up_speed"] = rt.get("proxy_up_speed", 0.0)
                self.latest_data["direct_down_speed"] = rt.get("direct_down_speed", 0.0)
                self.latest_data["direct_up_speed"] = rt.get("direct_up_speed", 0.0)
                self.latest_data["proxy_speed"] = self.latest_data["proxy_down_speed"] + self.latest_data["proxy_up_speed"]
                self.latest_data["direct_speed"] = self.latest_data["direct_down_speed"] + self.latest_data["direct_up_speed"]
                self.latest_data["today_total"] = today.get("total", 0)
                self.latest_data["today_dl"] = today.get("download", 0)
                self.latest_data["today_ul"] = today.get("upload", 0)
                self.latest_data["process_speeds"] = rt.get("process_speeds", {})
                self.latest_data["ranking"] = data.get("ranking", [])
                self.latest_data["route_today"] = data.get("overview", {}).get("route_today")
                if "storage" in data:
                    self.latest_data["storage"] = data.get("storage")
                self.latest_data["collector"] = data.get("collector") or {}
                self.latest_data["connected"] = True
                self._ever_connected = True
                self.consecutive_fails = 0
                self.history_down.append(dl_spd)
                self.history_up.append(ul_spd)
        except Exception as e:
            need_launch = False
            need_heal = False
            with self.data_lock:
                self.consecutive_fails += 1
                fails = self.consecutive_fails
                if fails >= 3 or not self._ever_connected:
                    self.latest_data["connected"] = False
                if not self._ever_connected and fails >= 1:
                    need_launch = True
                elif fails >= 5:
                    need_launch = True
                    need_heal = True
                elif fails >= 3:
                    need_launch = True

            now_ts = time.time()
            if now_ts - self._last_err_log_time >= 10.0:
                self._last_err_log_time = now_ts
                log_event(f"获取监控数据失败 (连续第 {fails} 次): {type(e).__name__}: {e}")

            if need_launch:
                launch_backend_if_needed(force_heal=need_heal)

    def background_fetch_loop(self):
        while self.running:
            self.fetch_stats_once()
            time.sleep(1.0 if self.latest_data.get("connected") else 0.4)

    def update_gui_loop(self):
        if not self.running:
            return

        # 检测配置文件是否被网页端同步修改了主题风格
        try:
            if os.path.exists(CONFIG_FILE):
                mtime = os.path.getmtime(CONFIG_FILE)
                if mtime != getattr(self, "_cfg_mtime", 0):
                    self._cfg_mtime = mtime
                    ext_cfg = load_config()
                    ext_theme = ext_cfg.get("theme", "dark")
                    if ext_theme in THEMES and ext_theme != self.cfg.get("theme"):
                        self.cfg["theme"] = ext_theme
                        self.apply_theme_to_widget()
                        if self.detail_window and self.detail_window.root.winfo_exists():
                            self.detail_window.apply_theme()
                    self.autostart_info.update(read_local_autostart_fallback())
                    if self.detail_window and self.detail_window.root.winfo_exists():
                        self.detail_window._sync_autostart_buttons()
        except Exception:
            pass

        with self.data_lock:
            d = self.latest_data.copy()

        th = get_theme(self.cfg.get("theme", "dark"))
        c = self.canvas
        if d["connected"]:
            td_str = format_bytes(d["today_total"])
            dl_str = format_speed(d["down_speed"])
            ul_str = format_speed(d["up_speed"])
            collector_ok = (d.get("collector") or {}).get("state", "ok") == "ok"
            c.itemconfigure(self.item_dot, fill=th["c_down"] if collector_ok else th["c_today"])
        else:
            td_str = "连接中..."
            dl_str = "0 B/s"
            ul_str = "0 B/s"
            c.itemconfigure(self.item_dot, fill=th["c_today"])

        c.itemconfigure(self.item_td_val, text=td_str)
        c.itemconfigure(self.item_dl_val, text=dl_str)
        c.itemconfigure(self.item_ul_val, text=ul_str)

        self.root.after(500, self.update_gui_loop)

    def run(self):
        self.root.mainloop()


def check_or_wake_existing(silent_check=False):
    """检测是否已有悬浮窗实例在运行（自动读取 widget_runtime.json 并校验 NM_OK 握手）。
    silent_check=False 时发送 WAKE_DETAIL 唤醒并弹出详情窗口；
    silent_check=True（--no-detail 静默开机启动模式）时仅检测已有实例存在并静默退出。
    """
    ports = []
    for p in (nm_config.active_ipc_port(), IPC_PORT):
        if p and p not in ports:
            ports.append(p)
    for port in ports:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(0.5)
            s.connect(("127.0.0.1", port))
            cmd = b"PING\n" if silent_check else b"WAKE_DETAIL\n"
            s.sendall(cmd)
            ack = s.recv(32)
            s.close()
            if b"NM_OK" in ack:
                if silent_check:
                    log_event(f"静默模式检测到 {port} 端口已有悬浮窗实例运行，本进程静默退出")
                else:
                    log_event(f"成功连接到已有实例({port})，已发送 WAKE_DETAIL 唤醒指令")
                return True
        except Exception:
            continue
    log_event(f"未检测到已有悬浮窗实例（候选端口 {ports}），本进程将作为主悬浮窗启动")
    return False


if __name__ == "__main__":
    no_detail = ("--no-detail" in sys.argv) or ("--silent" in sys.argv)
    log_event(f"mini_widget 启动，参数: {sys.argv} (no_detail={no_detail})")
    if check_or_wake_existing(silent_check=no_detail):
        log_event("已有主实例正在运行，当前启动器进程正常退出")
        sys.exit(0)

    try:
        app = MiniWidgetApp(auto_open_detail=(not no_detail))
        app.run()
    except Exception as e:
        import traceback
        log_event(f"MiniWidgetApp 异常退出: {e}\n{traceback.format_exc()}")
        raise
