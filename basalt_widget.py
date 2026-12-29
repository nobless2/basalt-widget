#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Basalt — виджет нагрузки для рабочего стола.

Показывает:
  • скорость Decode / Prefill (токенов/с) и кэш KV;
  • загрузку GPU и CPU (утилизация, VRAM, температура, power);
  • «соты» — карту экспертов MoE (576 ячеек): цвет = где живёт эксперт
    (VRAM / peer GPU / CPU / SSD), яркость = как активно его маршрутизируют.

Источник данных: SSE-поток панели Basalt  <HOST>/api/state/stream
Запуск:  python basalt_widget.py     (или basalt_widget.bat)
"""

import json
import math
import os
import subprocess
import sys
import socket
import ctypes
import threading
import time
import urllib.request
import winreg
import tkinter as tk
import tkinter.font as tkfont

HOST = os.environ.get("BASEL_HOST", "192.168.220.46")
PORT = os.environ.get("BASEL_PORT", "8080")
BASE_URL = f"http://{HOST}:{PORT}"
SSE_PATH = "/api/state/stream"

BASALT_DIR = os.environ.get("BASALT_DIR", r"D:\AI")
BASALT_EXE = os.environ.get("BASALT_EXE", os.path.join(BASALT_DIR, r"basalt\basalt-v0.11.0-windows-x64\bin\basalt.exe"))
BASALT_CONFIG = os.environ.get("BASALT_CONFIG", os.path.join(BASALT_DIR, "basalt_config.json"))
BASALT_LOG = os.environ.get("BASALT_LOG", os.path.join(BASALT_DIR, "basalt_server.log"))

# в собранном exe (PyInstaller onefile) __file__ указывает во временный
# каталог распаковки, поэтому настройки храним рядом с самим .exe
if getattr(sys, "frozen", False):
    _APP_DIR = os.path.dirname(sys.executable)
else:
    _APP_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(_APP_DIR, ".basalt_widget.json")

# порт «single instance» локального экземпляра: новый экземпляр при старте
# подключается к старому, просит выйти и ждёт освобождения порта
LOCK_HOST, LOCK_PORT = "127.0.0.1", 47631


def acquire_single_instance():
    """Вернуть lock-сокет или None, если старый экземпляр не выходил долго.

    Важно: на Windows с SO_REUSEADDR второй bind на уже listen-порт проходит
    БЕЗ ошибки (порт «угоняется»), поэтому сначала подключаемся и просим
    старый экземпляр выйти, и только если слушателя нет — занимаем порт сами.
    """
    for _ in range(12):                                   # ждём до ~6 секунд
        # 1) живой старый экземпляр? просим закрыться и даём время выйти
        try:
            c = socket.create_connection((LOCK_HOST, LOCK_PORT), timeout=1)
            c.sendall(b"quit")
            c.close()
            time.sleep(0.5)
            continue
        except OSError:
            pass
        # 2) слушателя нет — занимаем порт сами
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((LOCK_HOST, LOCK_PORT))
            s.listen(1)
            return s
        except OSError:
            s.close()
        time.sleep(0.5)
    return None

# ---- палитра «сот» и элементов интерфейса — как на панели Basalt ----
BG      = "#090B0D"   # фон окна (basalt-950)
PANEL   = "#12161A"   # фон панелей (basalt-800)
FG      = "#e6edf3"   # основной текст
FG_DIM  = "#7E8993"   # приглушённый текст (basalt-300 затемнённый)
ACCENT  = "#F2662B"   # акцент (ember)

TIER_COLORS = {        # tier из experts_map — цвета ячеек панели (app.css)
    0: "#C2CAD0",      # VRAM  — серебряный (--t-vram)
    1: "#9A86E0",      # peer GPU — фиолетовый (--t-peer)
    2: "#5E6A75",      # CPU   — сланцевый (--t-cpu)
    3: "#E9C341",      # SSD   — серный (--warn)
}
TIER_NAMES = {0: "VRAM", 1: "GPU", 2: "CPU", 3: "SSD"}
TIER_DEFAULT = "#12161A"   # пустая ячейка: тёмная, как неактивные соты панели
STROKE_CELL = "#56616C"    # обводка ячеек панели (basalt-500)

# ember-шкала тепла панели (HEAT из console-kit / --heat)
HEAT_STOPS = [(0.0, (0x2A, 0x33, 0x3C)), (0.30, (0x5A, 0x2A, 0x1E)), (0.48, (0xB8, 0x40, 0x1A)),
              (0.64, (0xF2, 0x66, 0x2B)), (0.82, (0xFF, 0xB5, 0x47)), (1.0, (0xFF, 0xF1, 0xD6))]

# ------------------------------------------------- язык интерфейса (RU / EN)

I18N = {
    "ru": {
        "title": "Basalt",
        "connecting": "подключение…",
        "tok_label": "ток/с decode",
        "prefill": "prefill {v:.0f} т/с",
        "prefill_none": "prefill —",
        "slots": "слоты {a}/{t} · очередь {q}",
        "watt": "Вт",
        "gb": "ГБ",
        "hw_none": "железо: —",
        "no_history": "нет истории",
        "spark": "{v:.0f} т/с · 60 с",
        "hot": "горячие: {n}",
        "over_windows": "Поверх окон",
        "hide_desktop": "Спрятать на рабочий стол",
        "autostart": "Автозапуск с Windows",
        "language": "Язык",
        "opacity": "Прозрачность фона",
        "close": "Закрыть",
        "tray_show": "Показать виджет",
        "tray_hide": "Скрыть виджет",
        "quit": "Выход",
        "tip_offline": "Basalt — нет связи",
        "tip_loading": "Basalt — загрузка…",
        "tip_paused": "Basalt — пауза",
        "tip_idle": "Basalt — простой",
        "tip_decode": "Basalt — decode {v:.0f} ток/с",
        "btn_start": "▶ Запустить",
        "btn_stop": "■ Остановить",
        "btn_starting": "… Запуск",
        "btn_stopping": "… Стоп",
        "btn_pause": "⏸ Пауза",
        "btn_resume": "▶ Продолжить",
        "paused_state": "пауза",
    },
    "en": {
        "title": "Basalt",
        "connecting": "connecting…",
        "tok_label": "tok/s decode",
        "prefill": "prefill {v:.0f} t/s",
        "prefill_none": "prefill —",
        "slots": "slots {a}/{t} · queue {q}",
        "watt": "W",
        "gb": "GB",
        "hw_none": "hardware: —",
        "no_history": "no history",
        "spark": "{v:.0f} t/s · 60 s",
        "hot": "hot: {n}",
        "over_windows": "Always on top",
        "hide_desktop": "Pin to desktop",
        "autostart": "Start with Windows",
        "language": "Language",
        "opacity": "Background opacity",
        "close": "Close",
        "tray_show": "Show widget",
        "tray_hide": "Hide widget",
        "quit": "Quit",
        "tip_offline": "Basalt — offline",
        "tip_loading": "Basalt — loading…",
        "tip_paused": "Basalt — paused",
        "tip_idle": "Basalt — idle",
        "tip_decode": "Basalt — decode {v:.0f} tok/s",
        "btn_start": "▶ Start",
        "btn_stop": "■ Stop",
        "btn_starting": "… Starting",
        "btn_stopping": "… Stopping",
        "btn_pause": "⏸ Pause",
        "btn_resume": "▶ Resume",
        "paused_state": "paused",
    },
}

CELLS = 576            # количество ячеек сот (из experts_map)
COLS  = 24             # ширина сетки сот (24 × 24 = 576)
RAD   = 7.0            # радиус гексагона
DX    = RAD * math.sqrt(3)         # шаг по X в строке
DY    = RAD * 1.5                  # шаг между строками
WIDGET_W = int(14 + COLS * DX + DX / 2 + 12)   # окно впритык к сотам (~319 px)
WIDGET_H = 454                                     # высота с панелью кнопок управления
BG_ALPHA = 0.5                                     # прозрачность фона по умолчанию (0–1)
HOLE = "#010101"                                   # «дырка» контента: цветовой ключ — полностью прозрачный пиксель
ALPHA_LEVELS = (1.0, 0.75, 0.5, 0.25, 0.0)         # внутренняя НЕПРОЗРАЧНОСТЬ слоёв; в меню показывается инверсия (прозрачность): 0 % = фон видим, 100 % = фон невидим


# ------------------------------------------------- слой рабочего стола (z-пиннинг)

# На этой сборке Windows 11 дочерние окна Progman/WorkerW/SHELLDLL_DefView не
# отрисовываются вовсе (проверено), поэтому «встраивание» через SetParent не
# работает. Рабочий способ — обычный топ-level окно, закреплённое в Z-порядке
# прямо над Progman: оно видно на обоях и поверх иконок, но BELOW всех окон
# программ (проверено: зелёный/синий тесты). Tk при этом рисует как обычно —
# перепарентинг не нужен.

SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE = 0x0001, 0x0002, 0x0004, 0x0010
GW_HWNDNEXT = 2

def wrapper_hwnd(win):
    """Внешнее окно-обёртка Tk (TkTopLevel) — именно оно участвует в Z-порядке
    и рисует содержимое. winfo_id() даёт внутреннее окно (TkChild)."""
    user32 = ctypes.windll.user32
    inner = win.winfo_id()
    w = user32.GetParent(inner)
    return w if w else inner


WS_EX_NOACTIVATE = 0x08000000
GWL_EXSTYLE = -20


def set_noactivate(win):
    """Запрещаем окну активироваться и подниматься Z-порядком при клике.
    Нужно фоновому слою: иначе клик по «дырке» контента поднимает фон поверх
    информации, и при 100 % непрозрачности виджет становится чёрным.
    ВАЖНО: Tk после update() пересоздаёт окно-обёртку и стиль слетает —
    функция идемпотентна и вызывается сторожем каждый тик."""
    user32 = ctypes.windll.user32
    hwnd = wrapper_hwnd(win)
    ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE) & 0xFFFFFFFF
    if not (ex & WS_EX_NOACTIVATE):
        user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE)


HWND_BOTTOM = 1


def pin_desktop(win, bgwin=None, move=None):
    """Ставит окно (пару «фон+контент») в слой рабочего стола: контент — у пола
    рабочего стола, фон — ещё ниже (сразу над Progman). Над обоями и иконками,
    под всеми окнами программ. move=(x, y) — заодно переместить.

    Экспериментально (topmost_factor_test / final_seq_test / floor_scan_test):
    - окно, созданное topmost и потом «брошенное» (Tk -topmost False), ломает якорь
      SetWindowPos(X, Progman) ТОЛЬКО у фона (у него -alpha => layered-окно);
      у контента якорь к Progman после flip работает;
    - фон после flip якорится только через SetWindowPos(bgh, HWND_BOTTOM) — садится
      прямо над Progman, контент вытесняется ровно над него; первый вызов иногда
      no-oped — нужен повтор;
    - между контентом и фоном могут оказаться НЕВИДИМЫЕ служебные окна (IME/MSCTFIME,
      рождаются из update()) — они невидимы и на Z-вид не влияют, поэтому сторож
      проверяет не соседство, а относительный порядок (is_pinned_desktop)."""
    user32 = ctypes.windll.user32
    try:
        progman = user32.FindWindowW("Progman", None)
        if not progman:
            return False
        hwnd = wrapper_hwnd(win)
        bgh = wrapper_hwnd(bgwin) if bgwin is not None else None
        win.attributes("-topmost", False)
        if bgh:
            bgwin.attributes("-topmost", False)
        if move:
            x, y = move
            f1 = SWP_NOSIZE | SWP_NOACTIVATE
            f2 = SWP_NOSIZE | SWP_NOACTIVATE
        else:
            x = y = 0
            f1 = SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
            f2 = SWP_NOSIZE | SWP_NOMOVE
        # 1) контент — прямо над Progman (после flip якорь к Progman у него жив)
        user32.SetWindowPos(hwnd, progman, x, y, 0, 0, f1)
        if bgh:
            # 2) фон — в самый низ (сядет прямо над Progman, контент останется выше).
            # Первый вызов иногда молча игнорируется — повторяем, пока фон не сядет
            # над Progman (максимум 3 попытки).
            for _ in range(3):
                user32.SetWindowPos(bgh, HWND_BOTTOM, x, y, 0, 0, f2)
                if user32.GetWindow(bgh, GW_HWNDNEXT) == progman:
                    break
        return True
    except Exception:
        return False


def unpin_desktop(win, bgwin=None):
    """Возвращает окно из слоя рабочего стола: обычные окна поверх остальных,
    контент — прямо над фоном."""
    user32 = ctypes.windll.user32
    try:
        win.attributes("-topmost", True)
        hwnd = wrapper_hwnd(win)
        if bgwin is not None:
            bgwin.attributes("-topmost", True)
            # контент — на верх полосы; фон якорим к контенту: на этой сборке
            # SP(X, обычное Y) кладёт X ПРЯМО ПОД Y (проверено zexp7) — т.е. фон под контент.
            user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0,   # HWND_TOP
                                SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
            user32.SetWindowPos(wrapper_hwnd(bgwin), hwnd, 0, 0, 0, 0,
                                SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
        else:
            user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0,   # HWND_TOP
                                SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
        return True
    except Exception:
        return False


def is_pinned_desktop(win, bgwin=None, max_steps=40):
    """Проверка «пара окон по-прежнему стоит в слое рабочего стола» (для сторожа).

    СТРОГОЕ соседство (контент->фон->Progman) здесь неприменимо: между контентом и
    фоном садятся невидимые служебные окна IME/MSCTFIME (рождаются из update()),
    из-за чего старый сторож вёл бесконечный перепин. Поэтому проверяем Reliable
    порядок одним проходом вниз по Z-порядку от контента: фон должен встретиться
    НИЖЕ контента в пределах max_steps шагов. Это одновременно значит:
    - фон не поднялся поверх контента (иначе при обходе вниз он не встретится);
    - оба окна у пола рабочего стола (иначе фон окажется в сотнях шагов ниже —
      контент поднялся, либо фон уехал вверх)."""
    user32 = ctypes.windll.user32
    try:
        progman = user32.FindWindowW("Progman", None)
        if not progman:
            return False
        hwnd = wrapper_hwnd(win)
        if bgwin is not None:
            bgh = wrapper_hwnd(bgwin)
            h = user32.GetWindow(hwnd, GW_HWNDNEXT)   # окно прямо ниже контента
            for _ in range(max_steps):
                if not h:
                    return False                      # дошли до конца списка — фона нет ниже
                if h == bgh:
                    return True                       # фон ниже контента, рядом — слой десктопа
                h = user32.GetWindow(h, GW_HWNDNEXT)
            return False                              # фон слишком далеко — кто-то уехал
        return user32.GetWindow(hwnd, GW_HWNDNEXT) == progman
    except Exception:
        return False


GW_HWNDPREV = 3


def is_pair_ordered(win, bgwin):
    """Контент не ниже фона: идём вверх по Z-порядку от контент-окна; если встречаем
    фон раньше конца списка — фон поднялся поверх информации (для сторожа в float-режиме)."""
    user32 = ctypes.windll.user32
    try:
        bgh = wrapper_hwnd(bgwin)
        h = wrapper_hwnd(win)
        for _ in range(64):
            h = user32.GetWindow(h, GW_HWNDPREV)
            if not h:
                return True
            if h == bgh:
                return False
        return True
    except Exception:
        return True


# ------------------------------------------- иконка и контекстное меню трея

TRAY_CLASS = "BasaltWidgetTray"
TRAY_MSG = 0x8000 + 7          # наше сообщение в служебное окно троя
TRAY_ID = 1
WM_RBUTTONUP, WM_LBUTTONDBLCLK = 0x0205, 0x0203
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
SW_HIDE, SW_SHOW = 0, 5
TPM_RETURNCMD, TPM_NONOTIFY = 0x0100, 0x0080
MF_STRING, MF_SEPARATOR = 0x0000, 0x0800
TRAY_CMD_SHOW, TRAY_CMD_QUIT, TRAY_CMD_AUTO = 101, 102, 103
TRAY_CMD_LANG_RU, TRAY_CMD_LANG_EN = 104, 105
TRAY_CMD_ALPHA = 106          # TRAY_CMD_ALPHA + индекс уровня из ALPHA_LEVELS
MF_POPUP = 0x0010

# DefWindowProc для служебного окна трея: без него CreateWindowExW падает,
# потому что WM_NCCREATE обязан вернуть TRUE (иначе окно не создаётся).
_DefWndProc = ctypes.windll.user32.DefWindowProcW
_DefWndProc.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_longlong, ctypes.c_longlong]
_DefWndProc.restype = ctypes.c_longlong


def _icon_render(size, ss=4):
    """Рендерит один кадр иконки size×size: соты из favicon.svg панели Basalt —
    7 pointy-top гексагонов (центральный ember-градиент + 6 серых вокруг),
    фон прозрачный. Возвращает список bytes BGRA снизу вверх (как в BMP ICO).
    Геометрия — из viewBox 64×64 favicon.svg (координаты уже в нём)."""
    # гексагоны-соты: (cx, cy, цвет) — тёмный вариант палитры (трей на тёмном фоне)
    GR = ((0x7C, 0x88, 0x93), (0x6B, 0x77, 0x82), (0x8E, 0x9A, 0xA5))
    cells = [
        (32.00, 32.00, None),              # центр — ember-градиент (см. ниже)
        (53.67, 32.00, GR[0]),             # право
        (42.83, 50.77, GR[1]),             # право-низ
        (21.17, 50.77, GR[0]),             # лево-низ
        (10.33, 32.00, GR[1]),             # лево
        (21.17, 13.24, GR[2]),             # лево-верх
        (42.83, 13.24, GR[0]),             # право-верх
    ]
    HR = 11.9                              # радиус гексагона сот (в единицах viewBox)
    # ember-градиент центрального гекса: #FFC566 → #F2662B → #C9461C по диагонали bbox
    g0 = (0xFF, 0xC5, 0x66); g1 = (0xF2, 0x66, 0x2B); g2 = (0xC9, 0x46, 0x1C)
    bx0, bx1, by0, by1 = 21.69, 42.31, 20.10, 43.90

    def ember_at(x, y):
        u = (x - bx0) / (bx1 - bx0); v = (y - by0) / (by1 - by0)
        t = max(0.0, min(1.0, (u + v) / 2.0))
        a, b, f = (g0, g1, t / 0.55) if t <= 0.55 else (g1, g2, (t - 0.55) / 0.45)
        return tuple(int(a[k] + (b[k] - a[k]) * f) for k in range(3))

    u = size / 64.0                        # viewBox 64 → пиксели иконки
    apoth = HR * math.sqrt(3) / 2          # апофема гексагона сот (в единицах viewBox)

    def hex_color(px_v, py_v):
        """Цвет точки в координатах viewBox или None (прозрачно)."""
        for cx, cy, col in cells:
            x = px_v - cx; y = py_v - cy
            for ang in (0.0, math.pi / 3, 2 * math.pi / 3):     # 3 пары сторон pointy-top
                if abs(x * math.cos(ang) + y * math.sin(ang)) > apoth:
                    break
            else:
                return col if col is not None else ember_at(px_v, py_v)
        return None

    rows = []
    for j in range(size - 1, -1, -1):      # BMP-строки идут снизу вверх
        row = bytearray()
        for i in range(size):
            acc = [0, 0, 0, 0]             # r, g, b, a — суперсэмплинг ss×ss
            for sy in range(ss):
                for sx in range(ss):
                    c = hex_color((i + (sx + 0.5) / ss) / u, (j + (sy + 0.5) / ss) / u)
                    if c is not None:
                        acc[0] += c[0]; acc[1] += c[1]; acc[2] += c[2]; acc[3] += 255
            n = ss * ss
            row += bytes((acc[2] // n, acc[1] // n, acc[0] // n, acc[3] // n))
        rows.append(bytes(row))
    return rows


def make_tray_icon():
    """Рендерит .ico с сотами из favicon.svg панели Basalt (центральный гекс с
    ember-градиентом + 6 серых вокруг) в размерах 16/24/32/48 и возвращает путь.
    Прозрачный фон, тёмная палитра (трей на тёмном фоне).
    Чистый stdlib: ICO = заголовок + на каждый размер BMP с 32-битным BGRA и alpha."""
    import struct, tempfile
    imgs = []
    for s in (16, 24, 32, 48):
        rows = _icon_render(s, ss=4 if s <= 32 else 3)
        body = b"".join(rows)
        and_mask = b"\x00" * s * (((s + 31) // 32) * 4)   # 1 bpp, строки выровнены до 32 бит
        bmp = struct.pack("<IiiHHIIiiII", 40, s, s * 2, 1, 32, 0, len(body), 0, 0, 0, 0) + body + and_mask
        imgs.append((s, bmp))
    ico = struct.pack("<HHH", 0, 1, len(imgs))
    offset = 6 + 16 * len(imgs)
    for s, bmp in imgs:
        ico += struct.pack("<BBBBHHII", s, s, 0, 0, 1, 32, len(bmp), offset)
        offset += len(bmp)
    for s, bmp in imgs:          # сначала весь каталог, потом изображения
        ico += bmp
    path = os.path.join(tempfile.gettempdir(), "basalt_tray.ico")
    with open(path, "wb") as f:
        f.write(ico)
    return path


class MSG(ctypes.Structure):
    _fields_ = [("hwnd", ctypes.c_void_p), ("message", ctypes.c_uint),
                ("wParam", ctypes.c_size_t), ("lParam", ctypes.c_longlong),
                ("time", ctypes.c_uint), ("pt_x", ctypes.c_long), ("pt_y", ctypes.c_long)]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("hWnd", ctypes.c_void_p), ("uID", ctypes.c_uint),
                ("uFlags", ctypes.c_uint), ("uCallbackMessage", ctypes.c_uint),
                ("hIcon", ctypes.c_void_p), ("szTip", ctypes.c_wchar * 128),
                ("dwState", ctypes.c_uint), ("dwStateMask", ctypes.c_uint),
                ("szInfo", ctypes.c_wchar * 256), ("uTimeout", ctypes.c_uint),
                ("szInfoTitle", ctypes.c_wchar * 64), ("dwInfoFlags", ctypes.c_uint),
                ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", ctypes.c_void_p)]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("style", ctypes.c_uint),
                ("lpfnWndProc", ctypes.c_void_p), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", ctypes.c_void_p),
                ("hIcon", ctypes.c_void_p), ("hCursor", ctypes.c_void_p),
                ("hbrBackground", ctypes.c_void_p), ("lpszMenuName", ctypes.c_wchar_p),
                ("lpszClassName", ctypes.c_wchar_p), ("hIconSm", ctypes.c_void_p)]


def setup_tray(widget):
    """Создаёт message-only окно, иконку в трее и возвращает (hwnd, hIcon, nid).
    Клики по иконке приходят сообщением TRAY_MSG в wndproc виджета."""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    # прототипы: указатели — 64-битные, иначе hwnd «обрежется» до 32 бит
    P = ctypes.c_void_p
    kernel32.GetModuleHandleW.restype = P
    user32.RegisterClassExW.argtypes = [P]; user32.RegisterClassExW.restype = ctypes.c_uint
    user32.CreateWindowExW.argtypes = [ctypes.c_ulong, ctypes.c_wchar_p, ctypes.c_wchar_p,
                                       ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_int, P, P, P, P]
    user32.CreateWindowExW.restype = P
    user32.LoadImageW.argtypes = [P, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_uint]
    user32.LoadImageW.restype = P
    user32.LoadIconW.argtypes = [P, ctypes.c_wchar_p]; user32.LoadIconW.restype = P
    shell32 = ctypes.windll.shell32
    shell32.Shell_NotifyIconW.argtypes = [ctypes.c_uint, P]; shell32.Shell_NotifyIconW.restype = ctypes.c_bool
    user32.DestroyWindow.argtypes = [P]; user32.DestroyWindow.restype = ctypes.c_bool
    user32.ShowWindow.argtypes = [P, ctypes.c_int]; user32.ShowWindow.restype = ctypes.c_bool
    user32.CreatePopupMenu.restype = P
    user32.AppendMenuW.argtypes = [P, ctypes.c_uint, ctypes.c_ulonglong, ctypes.c_wchar_p]
    user32.AppendMenuW.restype = ctypes.c_bool
    user32.GetCursorPos.argtypes = [P]; user32.GetCursorPos.restype = ctypes.c_bool
    user32.SetForegroundWindow.argtypes = [P]; user32.SetForegroundWindow.restype = ctypes.c_bool
    user32.TrackPopupMenu.argtypes = [P, ctypes.c_uint, ctypes.c_int, ctypes.c_int,
                                      ctypes.c_uint, P, P]
    user32.TrackPopupMenu.restype = ctypes.c_int
    user32.DestroyMenu.argtypes = [P]; user32.DestroyMenu.restype = ctypes.c_bool
    user32.PeekMessageW.argtypes = [P, P, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint]
    user32.PeekMessageW.restype = ctypes.c_bool
    user32.DispatchMessageW.argtypes = [P]; user32.DispatchMessageW.restype = ctypes.c_long

    hinst = kernel32.GetModuleHandleW(None)
    widget._tray_proc = ctypes.WINFUNCTYPE(
        ctypes.c_long, ctypes.c_void_p, ctypes.c_uint, ctypes.c_longlong, ctypes.c_longlong)(
        widget._on_tray_message)

    cls = WNDCLASSEXW()
    cls.cbSize = ctypes.sizeof(WNDCLASSEXW)
    cls.lpfnWndProc = ctypes.cast(widget._tray_proc, ctypes.c_void_p)
    cls.hInstance = hinst
    cls.lpszClassName = TRAY_CLASS
    user32.RegisterClassExW(ctypes.byref(cls))

    # порядок аргументов CreateWindowExW: ... parent(9), hMenu(10), hInstance(11), lpParam(12)
    hwnd = user32.CreateWindowExW(0, TRAY_CLASS, "BasaltTray", 0, 0, 0, 0, 0,
                                  ctypes.c_void_p(-3), None, hinst, None)   # HWND_MESSAGE
    if not hwnd:                              # запасной вариант: скрытое окно
        hwnd = user32.CreateWindowExW(0x00000080, TRAY_CLASS, "BasaltTray", 0,
                                      0, 0, 0, 0, None, None, hinst, None)
    if not hwnd:
        return None

    hicon = user32.LoadImageW(0, make_tray_icon(), 1, 0, 0, 0x00008010)  # IMAGE_ICON, LR_LOADFROMFILE|DEFAULTSIZE
    if not hicon:
        hicon = user32.LoadIconW(0, ctypes.c_wchar_p(32512))  # IDI_APPLICATION — на всякий случай

    nid = NOTIFYICONDATAW()
    nid.cbSize = ctypes.sizeof(nid)
    nid.hWnd = hwnd
    nid.uID = TRAY_ID
    nid.uFlags = 0x1 | 0x2 | 0x4               # NIF_MESSAGE | NIF_ICON | NIF_TIP
    nid.uCallbackMessage = TRAY_MSG
    nid.hIcon = hicon
    nid.szTip = "Basalt — виджет нагрузки"
    if not shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
        user32.DestroyWindow(hwnd)
        return None

    widget._tray_hwnd = hwnd
    widget._tray_icon = hicon
    widget._tray_nid = nid
    widget._tray_cls = cls                     # держим ссылки от сборщика мусора
    return hwnd

# ---------------------------------------------------------------- данные

class Feed(threading.Thread):
    """Читает SSE-поток панели в фоне и кладёт последний снапшот в общий slot."""

    def __init__(self, on_state, on_conn):
        super().__init__(daemon=True)
        self.on_state = on_state     # вызов из потока GUI-потока: (state_dict)
        self.on_conn = on_conn       # (connected: bool)
        self.stop_evt = threading.Event()
        self.wake_evt = threading.Event()
        self.last_rx = 0.0

    def wake(self):
        self.wake_evt.set()

    def run(self):
        url = BASE_URL + SSE_PATH
        backoff = 1.0
        while not self.stop_evt.is_set():
            try:
                req = urllib.request.Request(url, headers={"Accept": "text/event-stream"})
                with urllib.request.urlopen(req, timeout=25) as r:
                    backoff = 1.0
                    self.on_conn(True)
                    buf = ""
                    data_lines = []
                    while not self.stop_evt.is_set():
                        chunk = r.read(1)          # по байтам: SSE-потоки бывают маленькими
                        if not chunk:
                            break
                        ch = chunk.decode("utf-8", "replace")
                        if ch == "\n":
                            line = buf
                            buf = ""
                            if line.startswith("data:"):
                                data_lines.append(line[5:].strip())
                            elif line == "":
                                if data_lines:
                                    payload = "\n".join(data_lines)
                                    data_lines = []
                                    try:
                                        obj = json.loads(payload)
                                    except Exception:
                                        continue
                                    self.last_rx = time.time()
                                    self.on_state(obj)
                        else:
                            buf += ch
            except Exception:
                pass
            try:
                self.on_conn(False)
            except Exception:
                pass            # не даём сбою обработчика убить поток чтения SSE
            if not self.stop_evt.is_set():
                self.wake_evt.wait(backoff)
                self.wake_evt.clear()
                backoff = min(backoff * 2, 10.0)

    def halt(self):
        self.stop_evt.set()
        self.wake_evt.set()


# ---------------------------------------------------------------- виджет

def mix(a, b, t):
    """Смешивает цвета: t=0 → a, t=1 → b."""
    t = max(0.0, min(1.0, t))
    r1, g1, b1 = int(a[1:3], 16), int(a[3:5], 16), int(a[5:7], 16)
    r2, g2, b2 = int(b[1:3], 16), int(b[3:5], 16), int(b[5:7], 16)
    return f"#{int(r1 + (r2 - r1) * t):02x}{int(g1 + (g2 - g1) * t):02x}{int(b1 + (b2 - b1) * t):02x}"


def heat_at(t):
    """Ember-шкала тепла панели (HEAT из console-kit): холодный → угольно-красный → ember → кремовый."""
    t = max(0.0, min(1.0, t))
    for i in range(1, len(HEAT_STOPS)):
        p0, c0 = HEAT_STOPS[i - 1]
        p1, c1 = HEAT_STOPS[i]
        if t <= p1:
            f = 0.0 if p1 == p0 else (t - p0) / (p1 - p0)
            return "#%02x%02x%02x" % tuple(int(c0[k] + (c1[k] - c0[k]) * f) for k in range(3))
    return "#%02x%02x%02x" % HEAT_STOPS[-1][1]


def _d(x):
    """Словарь или пустой: кривые данные сервера (null/список/строка) не роняют отрисовку."""
    return x if isinstance(x, dict) else {}


def _l(x):
    """Список или пустой."""
    return x if isinstance(x, (list, tuple)) else []


def _f(x):
    """Безопасный float: не-число/NaN/inf → None."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


# ------------------------------------------------- автозапуск с Windows

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "BasaltWidget"


def _autostart_cmd():
    """Команда автозапуска: в exe — сам exe, иначе pythonw + путь к виджету."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if not os.path.exists(pyw):
        pyw = exe
    return f'"{pyw}" "{os.path.abspath(__file__)}"'


def autostart_enabled():
    """Включён ли автозапуск (есть ли наш ключ в HKCU\\...\\Run)."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, RUN_NAME)
            return True
    except OSError:
        return False


def set_autostart(on):
    """Ставит/убирает виджет из автозапуска Windows."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, _autostart_cmd())
            else:
                try:
                    winreg.DeleteValue(k, RUN_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False


class Widget:
    def __init__(self):
        # закрываем старые экземпляры: держим локальный лок-порт
        self._lock = acquire_single_instance()
        if self._lock is None:
            print("виджет не запущен: старый экземпляр не отвечает", file=sys.stderr)
            sys.exit(1)
        threading.Thread(target=self._lock_loop, daemon=True).start()

        self.root = tk.Tk()
        self.root.overrideredirect(True)          # без рамок рамки Windows
        self.root.attributes("-topmost", True)
        self.root.configure(bg=BG)

        # геометрия: запоминаем позицию, режим (рабочий стол / поверх окон), язык и прозрачность
        geo, self.mode, self.lang, self.alpha = self._load_geo()
        self.pos = geo
        self.root.geometry(f"+{geo[0]}+{geo[1]}")

        # Двухслойный вид: нижнее окно — сплошной фон BG на всю площадь виджета, его
        # прозрачность задаёт -alpha (ползунок гасит ТОЛЬКО фон). Верхнее окно — контент
        # (текст, графики, соты): цвет «дырки» HOLE вырезается цветовым ключом, поэтому
        # информация остаётся полностью непрозрачной при любом alpha.
        self.root.attributes("-transparentcolor", HOLE)
        self.bgwin = tk.Toplevel(self.root)
        self.bgwin.overrideredirect(True)
        self.bgwin.attributes("-topmost", True)
        self.bgwin.attributes("-alpha", self.alpha)
        self.bgwin.configure(bg=BG)
        self.bgwin.geometry(f"+{geo[0]}+{geo[1]}")
        # фон не должен подниматься поверх контента при клике (иначе при 100 % всё чёрное)
        set_noactivate(self.bgwin)

        self.state = None
        self.connected = False
        self.drag = (0, 0)
        self._server_proc = None
        self._srv_busy = None          # None | "starting" | "stopping" | "pausing"
        self._btn_rects = {}           # {"power": (x1, y1, x2, y2), "pause": (x1, y1, x2, y2)}
        self._hover_btn = None
        self._pressed_btn = None
        self.heat = 0.0            # «тепло» глобальное: для ключа перерисовки
        self.cell_heat = [0.0] * CELLS   # тепло каждой соты (как XA.heat панели: τ подъёма 0.25 с, спада 1.4 с)
        self._heat_t = time.time()

        self._build_ui()

        # режим отображения: по умолчанию — в слое рабочего стола; если выбран «поверх окон» — не пинним
        self.root.update_idletasks()
        self.on_desktop = False
        if self.mode == "desktop":
            self.on_desktop = pin_desktop(self.root, self.bgwin)
            if not self.on_desktop:
                self.root.attributes("-topmost", True)
                self._order_pair()
        else:
            self._order_pair()
        self.root.after(200, self._reposition)

        self.feed = Feed(self._on_state, self._on_conn)
        self.feed.start()

        # иконка в системном трее: двойной ЛКМ — показать/скрыть, ПКМ — меню
        self.visible = True
        self._tray_tip = None
        self.tray_hwnd = setup_tray(self)
        if self.tray_hwnd:
            self.root.after(80, self._pump_tray)

        # обновление: тик 500 мс, окно перерисовываем только при изменении
        self._last_key = None
        self.root.after(500, self._tick)
        self.root.protocol("WM_DELETE_WINDOW", self._quit)

    # ---- сохранение позиции, режима и языка ----
    def _load_geo(self):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                d = json.load(f)
                lang = d.get("lang", "ru")
                alpha = min(1.0, max(ALPHA_LEVELS[-1], float(d.get("alpha", BG_ALPHA))))
                return (d.get("x", 60), d.get("y", 60)), d.get("mode", "desktop"), \
                       lang if lang in I18N else "ru", alpha
        except Exception:
            return (60, 60), "desktop", "ru", BG_ALPHA

    def _save_geo(self):
        try:
            x, y = getattr(self, "pos", self._load_geo()[0])
            with open(STATE_FILE, "w", encoding="utf-8") as f:
                json.dump({"x": int(x), "y": int(y), "mode": getattr(self, "mode", "desktop"),
                           "lang": getattr(self, "lang", "ru"),
                           "alpha": round(getattr(self, "alpha", BG_ALPHA), 2)}, f)
        except Exception:
            pass

    def _set_alpha(self, alpha):
        """Прозрачность ФОНА: меняет только нижний слой, контент (текст, графики,
        соты) остаётся непрозрачным. Значение сохраняется в .basalt_widget.json."""
        alpha = min(1.0, max(ALPHA_LEVELS[-1], float(alpha)))
        self.alpha = alpha
        try:
            self.bgwin.attributes("-alpha", alpha)
        except Exception:
            pass
        if not getattr(self, "on_desktop", False):
            self._order_pair()      # страховка: фон должен остаться под контентом
        self._save_geo()

    def _order_pair(self):
        """Контентное окно — прямо над фоновым (когда не пинним к Progman)."""
        try:
            user32 = ctypes.windll.user32
            rh = wrapper_hwnd(self.root)
            # контент на верх; фон — якорем к контенту (SP(X, обычное Y) кладёт X под Y, zexp7)
            user32.SetWindowPos(rh, 0, 0, 0, 0, 0,   # HWND_TOP
                                SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
            user32.SetWindowPos(wrapper_hwnd(self.bgwin), rh, 0, 0, 0, 0,
                                SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
        except Exception:
            pass

    def t(self, key, **kw):
        """Строка интерфейса на текущем языке; {p} — подстановка через kw."""
        s = I18N.get(getattr(self, "lang", "ru"), I18N["ru"]).get(key, key)
        return s.format(**kw) if kw else s

    def _set_lang(self, lang):
        """Переключает язык интерфейса (сохраняется в .basalt_widget.json)."""
        if lang not in I18N or lang == getattr(self, "lang", None):
            return
        self.lang = lang
        self._save_geo()
        self._last_key = None          # следующий тик перерисует окно

    def _quit(self):
        if getattr(self, "_quitting", False):
            return
        self._quitting = True
        self._save_geo()
        self.feed.halt()
        try:
            self._lock.close()          # освобождаем порт для нового экземпляра
        except Exception:
            pass
        try:                            # убираем иконку из трея
            if getattr(self, "tray_hwnd", None):
                ctypes.windll.shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._tray_nid))
                ctypes.windll.user32.DestroyWindow(self.tray_hwnd)
        except Exception:
            pass
        self.root.destroy()

    # ---- трей: приём сообщений, меню, показать/скрыть ----
    def _on_tray_message(self, hwnd, msg, wparam, lparam):
        """WndProc служебного окна: ЛКМ-двойной — показать/скрыть, ПКМ — меню.
        Всё прочее (в т.ч. WM_NCCREATE при создании окна) — стандартной обработке
        DefWindowProc, иначе CreateWindowExW вернёт FALSE и иконка не появится."""
        if msg == TRAY_MSG:
            mouse = int(lparam) & 0xFFFF
            if mouse == WM_RBUTTONUP:
                self._tray_menu()
            elif mouse == WM_LBUTTONDBLCLK:
                self.root.after(0, self._toggle_visible)
            return 0
        return _DefWndProc(hwnd, msg, wparam, lparam)

    def _pump_tray(self):
        """Главный цикл Tk не диспатчит сообщения нашему окну — забираем их сами."""
        if not getattr(self, "tray_hwnd", None) or getattr(self, "_quitting", False):
            return
        try:
            user32 = ctypes.windll.user32
            m = MSG()
            while user32.PeekMessageW(ctypes.byref(m), self.tray_hwnd, TRAY_MSG, TRAY_MSG, 1):
                user32.DispatchMessageW(ctypes.byref(m))
        except Exception:
            pass
        self.root.after(80, self._pump_tray)

    def _tray_menu(self):
        try:
            user32 = ctypes.windll.user32
            hmenu = user32.CreatePopupMenu()
            user32.AppendMenuW(hmenu, MF_STRING, TRAY_CMD_SHOW,
                               self.t("tray_hide") if self.visible else self.t("tray_show"))
            user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(hmenu, MF_STRING | (0x8 if autostart_enabled() else 0),
                               TRAY_CMD_AUTO,
                               ("✓ " if autostart_enabled() else "") + self.t("autostart"))
            # подменю языка
            sub = user32.CreatePopupMenu()
            user32.AppendMenuW(sub, MF_STRING | (0x8 if self.lang == "ru" else 0),
                               TRAY_CMD_LANG_RU, "Русский")
            user32.AppendMenuW(sub, MF_STRING | (0x8 if self.lang == "en" else 0),
                               TRAY_CMD_LANG_EN, "English")
            user32.AppendMenuW(hmenu, MF_POPUP, sub, self.t("language"))
            # подменю прозрачности фона (контент и соты остаются непрозрачными);
            # в меню показываем ПРОЗРАЧНОСТЬ — инверсию внутренней непрозрачности alpha
            sub_a = user32.CreatePopupMenu()
            for i, lv in enumerate(ALPHA_LEVELS):
                mark = 0x8 if abs(self.alpha - lv) < 0.01 else 0
                user32.AppendMenuW(sub_a, MF_STRING | mark, TRAY_CMD_ALPHA + i,
                                   f"{int(round((1.0 - lv) * 100))} %")
            user32.AppendMenuW(hmenu, MF_POPUP, sub_a, self.t("opacity"))
            user32.AppendMenuW(hmenu, MF_STRING, TRAY_CMD_QUIT, self.t("quit"))
            pt = POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(self.root.winfo_id())
            cmd = user32.TrackPopupMenu(hmenu, TPM_RETURNCMD | TPM_NONOTIFY,
                                        pt.x, pt.y, 0, self.tray_hwnd, None)
            user32.DestroyMenu(hmenu)
            user32.DestroyMenu(sub)
            user32.DestroyMenu(sub_a)
            if cmd == TRAY_CMD_SHOW:
                self.root.after(0, self._toggle_visible)
            elif cmd == TRAY_CMD_AUTO:
                set_autostart(not autostart_enabled())
            elif cmd == TRAY_CMD_LANG_RU:
                self.root.after(0, lambda: self._set_lang("ru"))
            elif cmd == TRAY_CMD_LANG_EN:
                self.root.after(0, lambda: self._set_lang("en"))
            elif TRAY_CMD_ALPHA <= cmd < TRAY_CMD_ALPHA + len(ALPHA_LEVELS):
                lv = ALPHA_LEVELS[cmd - TRAY_CMD_ALPHA]
                self.root.after(0, lambda lv=lv: self._set_alpha(lv))
            elif cmd == TRAY_CMD_QUIT:
                self.root.after(0, self._quit)
        except Exception:
            pass

    def _toggle_visible(self):
        """Показать/скрыть окно виджета (двойной клик по иконке трея или пункт меню)."""
        self.visible = not self.visible
        try:
            user32 = ctypes.windll.user32
            for win in (self.root, self.bgwin):
                hwnd = wrapper_hwnd(win)
                if self.visible:
                    user32.ShowWindow(hwnd, SW_SHOW)
                else:
                    user32.ShowWindow(hwnd, SW_HIDE)
            if self.visible:
                if not getattr(self, "on_desktop", False):
                    self.root.deiconify()
                    self.bgwin.deiconify()
                    self.root.after(100, self._reposition)
                    self._order_pair()
                else:
                    pin_desktop(self.root, self.bgwin)
        except Exception:
            pass

    def _update_tray_tip(self):
        """Подсказка трея: текущая скорость decode / простой / нет связи."""
        if not getattr(self, "tray_hwnd", None):
            return
        tip = self.t("tip_offline")
        if self.connected and self.state:
            if self.state.get("paused"):
                tip = self.t("tip_paused")
            else:
                t = _f(_d(self.state.get("live")).get("tok_s"))
                tip = self.t("tip_decode", v=t) if t else self.t("tip_idle")
        elif self.connected:
            tip = self.t("tip_loading")
        if tip != self._tray_tip:
            self._tray_tip = tip
            try:
                self._tray_nid.szTip = tip
                self._tray_nid.uFlags = 0x4                    # NIF_TIP
                ctypes.windll.shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self._tray_nid))
            except Exception:
                pass

    def _lock_loop(self):
        """Слушаем лок-порт: по команде 'quit' от нового экземпляра закрываемся."""
        while True:
            try:
                conn, _ = self._lock.accept()
            except OSError:
                return
            with conn:
                try:
                    data = conn.recv(16)
                except OSError:
                    data = b""
                if data.strip() == b"quit":
                    self.root.after(0, self._quit)

    # ---- события потока данных ----
    def _on_state(self, obj):
        if not isinstance(obj, dict):
            return                      # сервер прислал не словарь — игнорируем, отрисовку не роняем
        self.state = obj
        # GUI-thread safety: tkinter не потокобезопасен, кладём в очередь через after
        self.root.after(0, self._mark_dirty)

    def _on_conn(self, ok):
        self.connected = ok
        if ok and self._srv_busy == "starting":
            self._srv_busy = None
        elif not ok:
            self.state = None
            if self._srv_busy == "stopping":
                self._srv_busy = None
        self.root.after(0, self._mark_dirty)

    def _mark_dirty(self):
        self._last_key = None

    def _tick(self):
        # Цепочка тиков обязана пережить ЛЮБОЙ сбой данных: если _tick_work кинет
        # исключение (кривой снапшот сервера и т.п.), перепланирование всё равно
        # происходит, а _last_key=None принудит перерисовку на следующем тике —
        # иначе холст оставался бы пустым навсегда (сторож Z-порядка тоже умер бы).
        try:
            self._tick_work()
        except Exception:
            self._last_key = None
        self.root.after(500, self._tick)

    def _tick_work(self):
        # сторож Z-порядка: если что-то «вытолкало» окно из слоя рабочего стола — пинним обратно;
        # в float-режиме проверяем, что фон не поднялся поверх контента
        if getattr(self, "on_desktop", False):
            if not is_pinned_desktop(self.root, self.bgwin):
                pin_desktop(self.root, self.bgwin, move=getattr(self, "pos", None))
        elif not is_pair_ordered(self.root, self.bgwin):
            self._order_pair()
        # Tk пересоздаёт окно-обёртку после update() и WS_EX_NOACTIVATE слетает —
        # фон снова поднимается при клике. Восстанавливаем стиль каждый тик.
        set_noactivate(self.bgwin)

        # ---- тепло ячеек сот — ровно как actFeed/actFrame панели ----
        # цель = (rate - base) / scale из «routed»: base = 30-й перцентиль, scale = 97-й минус base;
        # растёт быстро (τ=0.25 с), остывает медленно (τ=1.4 с)
        now = time.time()
        dt = max(0.0, now - self._heat_t)
        self._heat_t = now
        em = _d((self.state or {}).get("experts_map"))
        rates = _l(em.get("routed"))
        nums = [_f(v) for v in rates] if len(rates) == CELLS else []
        if len(nums) == CELLS and all(n is not None for n in nums):
            allr = sorted(nums)
            base_r = allr[int(len(allr) * 0.3)]
            scale_r = max(1.0, allr[min(len(allr) - 1, int(len(allr) * 0.97))] - base_r)
            for i in range(CELLS):
                rv = nums[i] if nums[i] > 0 else 0.0
                tgt = max(0.0, min(1.0, (rv - base_r) / scale_r))
                prev = self.cell_heat[i]
                tau = 0.25 if tgt > prev else 1.4     # греемся быстро, остываем медленно
                self.cell_heat[i] = prev + (tgt - prev) * (1 - math.exp(-dt / tau))
        self.heat = max(self.cell_heat) if self.cell_heat else 0.0

        # перерисовываем только если данные изменились или тепло заметно поменялось
        # (квант даёт плавный фейд при остывании и тишину в полном покое)
        hq = min(48, int(self.heat * 24)) if self.heat > 0.004 else 0
        paused = self._is_paused()
        running = self._server_running()
        key = None
        if self.state is not None:
            try:
                key = (self.connected, running, paused, self._srv_busy, self._hover_btn, hq,
                       json.dumps(em.get("tier"), separators=(",", ":")) if em.get("tier") else None,
                       json.dumps(em.get("recent"), separators=(",", ":"))[:200] if em.get("recent") else None)
            except Exception:
                key = (self.connected, running, paused, self._srv_busy, self._hover_btn, hq)
        else:
            key = (self.connected, running, paused, self._srv_busy, self._hover_btn, hq)
        if key != self._last_key:
            self._last_key = key
            self._redraw()
        self._update_tray_tip()

    # ---------------------------------------------------------------- построение UI

    def _build_ui(self):
        # контент-слой: фон — цвет «дырки» HOLE, он вырезается цветовым ключом,
        # поэтому текст и соты рисуются полностью непрозрачными
        self.canvas = tk.Canvas(self.root, width=WIDGET_W, height=WIDGET_H, bg=HOLE,
                                highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)

        # фоновый слой: сплошной цвет BG на всю площадь виджета (под ВСЕМИ элементами),
        # его прозрачность задаёт -alpha у окна bgwin
        self.bg_canvas = tk.Canvas(self.bgwin, width=WIDGET_W, height=WIDGET_H, bg=BG,
                                   highlightthickness=0)
        self.bg_canvas.pack(fill="both", expand=True)
        # в «дырках» контента клик проходит сквозь — обрабатываем его на фоновом окне
        self.bg_canvas.bind("<ButtonPress-1>", self._drag_start)
        self.bg_canvas.bind("<B1-Motion>", self._drag_move)
        self.bg_canvas.bind("<ButtonRelease-1>", self._drag_up)
        self.bg_canvas.bind("<Button-3>", self._menu)

        f_title = tkfont.Font(family="Segoe UI", size=11, weight="bold")
        f_big   = tkfont.Font(family="Segoe UI", size=20, weight="bold")
        f_mid   = tkfont.Font(family="Segoe UI", size=10)
        f_small = tkfont.Font(family="Segoe UI", size=8)
        self.f_title, self.f_big, self.f_mid, self.f_small = f_title, f_big, f_mid, f_small

        # перетаскивание окна и клики по кнопкам управления
        self.canvas.bind("<ButtonPress-1>", self._drag_start)
        self.canvas.bind("<B1-Motion>", self._drag_move)
        self.canvas.bind("<ButtonRelease-1>", self._drag_up)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", self._on_leave)
        self.canvas.bind("<Button-3>", self._menu)
        self._menu_win = tk.Menu(self.root, tearoff=0)
        self._auto_var = tk.IntVar()
        self._lang_var = tk.StringVar(value=getattr(self, "lang", "ru"))
        self._alpha_var = tk.DoubleVar(value=getattr(self, "alpha", BG_ALPHA))

    def _hit_btn(self, x, y):
        for name, (x1, y1, x2, y2) in self._btn_rects.items():
            if x1 <= x <= x2 and y1 <= y <= y2:
                return name
        return None

    def _on_motion(self, e):
        hit = self._hit_btn(e.x, e.y)
        if hit == "pause" and not self.connected:
            hit = None
        if hit != self._hover_btn:
            self._hover_btn = hit
            self.canvas.configure(cursor="hand2" if hit else "")
            self._mark_dirty()

    def _on_leave(self, _e):
        if self._hover_btn is not None:
            self._hover_btn = None
            self.canvas.configure(cursor="")
            self._mark_dirty()

    def _drag_start(self, e):
        hit = self._hit_btn(e.x, e.y)
        if hit is not None:
            self._pressed_btn = hit
            return
        self._pressed_btn = None
        self.drag = (e.x, e.y)

    def _drag_move(self, e):
        if self._pressed_btn is not None:
            return
        if getattr(self, "on_desktop", False):
            # слой рабочего стола: перемещаем через SetWindowPos (координаты экрана),
            # сохраняя привязку к Progman в Z-порядке
            try:
                user32 = ctypes.windll.user32
                progman = user32.FindWindowW("Progman", None)
                self.pos = (self.root.winfo_pointerx() - self.drag[0],
                            self.root.winfo_pointery() - self.drag[1])
                x, y = self.pos
                # Оба окна уже стоят у пола слоя (pin_desktop) — просто переносим их
                # БЕЗ смены Z-порядка (SWP_NOZORDER): относительный порядок
                # контент->фон сохраняется сам собой. Якорить заново не нужно:
                # у фона после «flip» якорь к Progman сломан (см. pin_desktop).
                f = SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE
                user32.SetWindowPos(wrapper_hwnd(self.root), progman, x, y, 0, 0, f)
                user32.SetWindowPos(wrapper_hwnd(self.bgwin), progman, x, y, 0, 0, f)
            except Exception:
                pass
        else:
            x = self.root.winfo_x() + e.x - self.drag[0]
            y = self.root.winfo_y() + e.y - self.drag[1]
            self.pos = (x, y)
            self.root.geometry(f"+{x}+{y}")
            self.bgwin.geometry(f"+{x}+{y}")

    def _drag_up(self, e):
        if self._pressed_btn is not None:
            btn = self._pressed_btn
            self._pressed_btn = None
            if self._hit_btn(e.x, e.y) == btn:
                if btn == "power":
                    self._toggle_server()
                elif btn == "pause":
                    self._toggle_pause()
            return
        self._save_geo()

    # ---------------------------------------------------------------- управление сервером

    def _is_paused(self):
        return bool((self.state or {}).get("paused"))

    def _server_running(self):
        return self.connected or (self._server_proc is not None and self._server_proc.poll() is None)

    def _toggle_server(self):
        if self._srv_busy is not None:
            return
        if self._server_running():
            self._srv_busy = "stopping"
            self._mark_dirty()
            proc = self._server_proc

            def stop_worker():
                no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                try:
                    if proc is not None and proc.poll() is None:
                        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                                       creationflags=no_win, capture_output=True, timeout=10)
                except Exception:
                    pass
                try:
                    ps_cmd = (
                        "Get-CimInstance Win32_Process | "
                        "Where-Object { $_.Name -eq 'basalt.exe' -or "
                        "($_.Name -eq 'python.exe' -and $_.CommandLine -match 'serve\\.server') } | "
                        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
                    )
                    subprocess.run(["powershell", "-NoProfile", "-Command", ps_cmd],
                                   creationflags=no_win, capture_output=True, timeout=10)
                except Exception:
                    pass
                def done():
                    self._server_proc = None
                    self.connected = False
                    self.state = None
                    if self._srv_busy == "stopping":
                        self._srv_busy = None
                    self._mark_dirty()
                self.root.after(0, done)

            threading.Thread(target=stop_worker, daemon=True).start()
        else:
            self._srv_busy = "starting"
            self._mark_dirty()

            def start_worker():
                no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                new_grp = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                try:
                    log_dir = os.path.dirname(BASALT_LOG)
                    if log_dir:
                        os.makedirs(log_dir, exist_ok=True)
                    with open(BASALT_LOG, "a", encoding="utf-8", errors="replace") as log_f:
                        proc = subprocess.Popen(
                            [BASALT_EXE, "serve", "--config", BASALT_CONFIG,
                             "--host", "0.0.0.0", "--reasoning-effort", "none"],
                            cwd=BASALT_DIR,
                            stdout=log_f,
                            stderr=subprocess.STDOUT,
                            creationflags=no_win | new_grp,
                        )
                    self._server_proc = proc
                    self.feed.wake()
                    deadline = time.time() + 45.0
                    while time.time() < deadline:
                        if self.connected:
                            break
                        if proc.poll() is not None:
                            break
                        time.sleep(0.3)
                except Exception:
                    pass
                def done():
                    if self._srv_busy == "starting":
                        self._srv_busy = None
                    self._mark_dirty()
                self.root.after(0, done)

            threading.Thread(target=start_worker, daemon=True).start()

    def _toggle_pause(self):
        if not self.connected or self._srv_busy is not None:
            return
        want_wake = self._is_paused()
        self._srv_busy = "pausing"
        self._mark_dirty()

        def pause_worker():
            path = "/wake" if want_wake else "/pause"
            ok = False
            try:
                req = urllib.request.Request(
                    BASE_URL + path,
                    data=b"{}",
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=10) as r:
                    ok = 200 <= r.status < 300
            except Exception:
                pass
            def done():
                if ok and isinstance(self.state, dict):
                    self.state["paused"] = not want_wake
                if self._srv_busy == "pausing":
                    self._srv_busy = None
                self._mark_dirty()
            self.root.after(0, done)

        threading.Thread(target=pause_worker, daemon=True).start()

    def _reposition(self):
        """После смены режима окно могло потерять позицию — ставим сохранённую."""
        x, y = self.pos
        try:
            if getattr(self, "on_desktop", False):
                pin_desktop(self.root, self.bgwin, move=(x, y))
            else:
                self.root.geometry(f"+{x}+{y}")
                self.bgwin.geometry(f"+{x}+{y}")
                self._order_pair()
        except Exception:
            pass

    def _toggle_desktop(self):
        """Переключает окно между слоем рабочего стола и обычным поверх окон."""
        if getattr(self, "on_desktop", False):
            if unpin_desktop(self.root, self.bgwin):
                self.on_desktop = False
                self.mode = "float"
                self.root.deiconify()
                self.bgwin.deiconify()
                self._order_pair()
        else:
            ok = pin_desktop(self.root, self.bgwin)
            if ok:
                self.on_desktop = True
                self.mode = "desktop"
            else:
                self.root.attributes("-topmost", True)
                self.bgwin.attributes("-topmost", True)
                self._order_pair()
        self.root.after(150, self._reposition)
        self._save_geo()

    def _menu(self, e):
        m = self._menu_win
        m.delete(0, "end")          # пересобираем на текущем языке
        pwr_lbl = (self.t("btn_stop") if self._server_running() else self.t("btn_start"))
        m.add_command(label=pwr_lbl, command=self._toggle_server,
                      state="disabled" if self._srv_busy else "normal")
        pau_lbl = self.t("btn_resume") if self._is_paused() else self.t("btn_pause")
        m.add_command(label=pau_lbl, command=self._toggle_pause,
                      state="normal" if (self.connected and not self._srv_busy) else "disabled")
        m.add_separator()
        m.add_command(label=self.t("hide_desktop") if self.on_desktop else self.t("over_windows"),
                      command=self._toggle_desktop)
        self._auto_var.set(1 if autostart_enabled() else 0)   # актуальное состояние
        m.add_checkbutton(label=self.t("autostart"), variable=self._auto_var,
                          command=self._toggle_autostart)
        lang = tk.Menu(m, tearoff=0)
        self._lang_var.set(self.lang)
        lang.add_radiobutton(label="Русский", variable=self._lang_var, value="ru",
                             command=lambda: self._set_lang("ru"))
        lang.add_radiobutton(label="English", variable=self._lang_var, value="en",
                             command=lambda: self._set_lang("en"))
        m.add_cascade(label=self.t("language"), menu=lang)
        # прозрачность фона: контент (текст, графики, соты) остаётся непрозрачным при любом значении;
        # в меню показываем ПРОЗРАЧНОСТЬ — инверсию внутренней непрозрачности alpha
        op = tk.Menu(m, tearoff=0)
        self._alpha_var.set(self.alpha)
        for lv in ALPHA_LEVELS:
            op.add_radiobutton(label=f"{int(round((1.0 - lv) * 100))} %", variable=self._alpha_var,
                               value=lv, command=lambda lv=lv: self._set_alpha(lv))
        m.add_cascade(label=self.t("opacity"), menu=op)
        m.add_separator()
        m.add_command(label=self.t("close"), command=self._quit)
        m.tk_popup(e.x_root, e.y_root)

    def _toggle_autostart(self):
        """Вкл/выкл автозапуска виджета с Windows (HKCU\\...\\Run)."""
        set_autostart(bool(self._auto_var.get()))

    # ---------------------------------------------------------------- отрисовка

    def _redraw(self):
        c = self.canvas
        c.delete("all")
        st = self.state
        W = WIDGET_W

        # ---- без подложек: фон под ВСЕМИ элементами даёт нижний слой (bgwin, сплошной
        # BG на всю площадь); он же и гаснет ползунком прозрачности. Подложки на контентном
        # слое перекрывали бы гаснущий фон, поэтому их нет.

        # ---- шапка ----
        y = 10
        paused = self._is_paused()
        if not self.connected:
            dot = "#D93A5B"                                 # garnet: нет связи
        elif paused:
            dot = "#E9C341"                                 # серный: на паузе
        else:
            dot = "#A3B84B"                                 # olivine: работает
        # Кружок ставим по оптическому центру заголовка: не по центру bbox (внизу которого
        # пустое место под выносные элементы), а на пол-высоты прописных выше базовой линии.
        fm = self.f_title.metrics()                          # {'ascent':…, 'descent':…, 'linespace':…}
        em_px = self.f_title.actual()["size"] / 72.0 * self.root.winfo_fpixels("1i")
        baseline = y - fm["linespace"] / 2.0 + fm["ascent"]
        dot_cy = baseline - 0.35 * em_px
        c.create_oval(12, dot_cy - 4, 20, dot_cy + 4, fill=dot, outline="")
        c.create_text(28, y, anchor="w", fill=FG, font=self.f_title, text=self.t("title"))
        if st:
            model = "qwen4"
            for m in _l(st.get("models")):
                if isinstance(m, dict) and _d(m.get("status")).get("value") == "loaded":
                    model = m.get("id", model)
            state_txt = self.t("paused_state") if paused else (_d(st.get("live")).get("state") or "—")
            state_col = "#E9C341" if paused else FG_DIM
            c.create_text(W - 12, y, anchor="e", fill=state_col, font=self.f_small,
                          text=f"{model} · {state_txt}")
        else:
            c.create_text(W - 12, y, anchor="e", fill=FG_DIM, font=self.f_small,
                          text=self.t("btn_starting") if self._srv_busy == "starting" else self.t("connecting"))

        # ---- скорость Decode ----
        y += 26
        live = _d(_d(st).get("live"))
        tok_s = _f(live.get("tok_s"))
        big = f"{tok_s:.0f}" if tok_s else "—"
        c.create_text(12, y, anchor="w", fill=FG, font=self.f_big, text=big)
        c.create_text(70, y + 14, anchor="w", fill=FG_DIM, font=self.f_small, text=self.t("tok_label"))
        # prefill
        pre = _f(live.get("prefill_tok_s_mean"))
        c.create_text(W - 12, y + 6, anchor="e", fill=FG_DIM, font=self.f_mid,
                      text=self.t("prefill", v=pre) if pre else self.t("prefill_none"))
        # очередь
        slots = _d(live.get("slots"))
        q = live.get("queued") or 0
        act = slots.get("active")
        tot = slots.get("total")
        if act is not None:
            c.create_text(W - 12, y + 22, anchor="e", fill=FG_DIM, font=self.f_small,
                          text=self.t("slots", a=act, t=tot, q=q))

        # ---- спарклайн истории decode ----
        y += 34
        hist = _l(_d((st or {}).get("history")).get("tok_s"))
        self._sparkline(c, 12, y, W - 24, 26, hist[-60:], FG_DIM, "#F2662B")

        # ---- железо ----
        y += 34
        hw = _d((st or {}).get("hardware"))
        gpus = _l(hw.get("gpus"))
        g = _d(gpus[0]) if gpus else {}
        name = ""
        hs = _d((st or {}).get("hardware_static"))
        for gg in _l(hs.get("gpus")):
            name = _d(gg).get("name", "")
            break
        util = g.get("util")
        temp = g.get("temp")
        pwr  = _f(g.get("power")); plim = _f(g.get("power_limit"))
        mu, mt = _f(g.get("mem_used")), _f(g.get("mem_total"))
        bits = []
        if name: bits.append(name.replace("NVIDIA GeForce ", "").replace("NVIDIA ", ""))
        if util is not None: bits.append(f"GPU {util}%")
        if temp is not None: bits.append(f"{temp}°C")
        if pwr is not None and plim: bits.append(f"{pwr:.0f}/{plim:.0f} {self.t('watt')}")
        c.create_text(12, y, anchor="w", fill=FG_DIM, font=self.f_small,
                      text=" · ".join(bits) if bits else self.t("hw_none"))
        cpu = _f(hw.get("cpu"))
        if cpu is not None:
            c.create_text(W - 12, y, anchor="e", fill=FG_DIM, font=self.f_small, text=f"CPU {cpu:.0f}%")
        # вторая строка железа: VRAM
        y += 14
        bits2 = []
        if mu and mt: bits2.append(f"VRAM {mu/2**30:.1f}/{mt/2**30:.1f} {self.t('gb')}")
        if bits2:
            c.create_text(12, y, anchor="w", fill=FG_DIM, font=self.f_small, text=" · ".join(bits2))

        # ---- соты: карта экспертов ----
        y += 22
        em = _d((st or {}).get("experts_map"))
        tier = _l(em.get("tier"))
        recent = _l(em.get("recent"))
        routed = _l(em.get("routed"))
        # гекс-сетка 24×24 = 576 ячеек (pointy-top), размеры — из констант окна
        rad, dx, dy = RAD, DX, DY
        # «камень» — как drawExpertMap панели: прозрачность ячейки от «recent» относительно медианы
        rec_nums = [v for v in recent if isinstance(v, (int, float))]
        med = sorted(rec_nums)[len(rec_nums) >> 1] if rec_nums else 0.0
        heat = self.cell_heat            # ember-тепло каждой соты (XA.heat панели)
        hot = sum(1 for h in heat if h > 0.5)

        for i in range(CELLS):
            row = i // COLS
            col = i % COLS
            cx = 14 + col * dx + (dx / 2 if row % 2 else 0)
            cy = y + row * dy + rad
            if cx > W - 8:
                continue
            t = tier[i] if i < len(tier) else None
            # «камень» (.map polygon): VRAM серебряный, GPU фиолетовый, fill-opacity .14..0.4;
            # CPU/SSD в режиме карты — тёмная_fill (#12161A) со сланцевой обводкой (#56616C)
            v_rec = _f(recent[i]) if i < len(recent) else None
            if v_rec is None:
                v_rec = 0.0
            op = (0.14 + 0.26 * (1 - math.exp(-(v_rec / med) / 6))) if (med and v_rec) else 0.14
            if t == 0:
                stone, outline = mix(BG, TIER_COLORS[0], op), ""
            elif t == 1:
                stone, outline = mix(BG, TIER_COLORS[1], op), ""
            else:
                stone, outline = TIER_DEFAULT, STROKE_CELL
            # ember-оверлей (actFrame): heat_at(.30 + .56·h) с прозрачностью h·1.15 поверх «камня»;
            # ячейки тише .04 панель не рисует вовсе — остаются тёмными
            h = heat[i] if i < len(heat) else 0.0
            if h >= 0.04:
                fill = mix(stone, heat_at(0.30 + 0.56 * min(1.0, h)), min(1.0, h * 1.15))
            else:
                fill = stone
            pts = self._hex_pts(cx, cy, rad - 0.6)
            c.create_polygon(pts, fill=fill, outline=outline, width=1)
            # золотое ядро у самых горячих ячеек — статичная замена panel-искр (heat_at(.9), R·.5)
            if h > 0.5:
                c.create_polygon(self._hex_pts(cx, cy, (rad - 0.6) * 0.5),
                                 fill=mix(fill, heat_at(0.9), min(1.0, (h - 0.5) * 1.6)), outline="")

        # легенда
        y += dy * math.ceil(CELLS / COLS) + 10
        lx = 14
        for t_, cname in ((0, "VRAM"), (1, "GPU"), (2, "CPU"), (3, "SSD")):
            c.create_oval(lx, y, lx + 8, y + 8, fill=TIER_COLORS[t_], outline="")
            c.create_text(lx + 12, y + 4, anchor="w", fill=FG_DIM, font=self.f_small, text=cname)
            lx += 56
        c.create_text(W - 12, y + 4, anchor="e", fill=FG_DIM, font=self.f_small,
                      text=self.t("hot", n=hot))

        # ---- кнопки управления (Запуск/Остановка и Пауза/Продолжить) ----
        y += 18
        gap = 8
        btn_w = (W - 24 - gap) / 2
        btn_h = 24
        x1, x2 = 12, 12 + btn_w
        x3, x4 = x2 + gap, W - 12
        self._btn_rects = {
            "power": (x1, y, x2, y + btn_h),
            "pause": (x3, y, x4, y + btn_h),
        }

        running = self._server_running()
        if self._srv_busy == "starting":
            pwr_txt, pwr_col, pwr_brd = self.t("btn_starting"), "#E9C341", "#5A4E22"
        elif self._srv_busy == "stopping":
            pwr_txt, pwr_col, pwr_brd = self.t("btn_stopping"), "#D93A5B", "#5C2230"
        elif running:
            pwr_txt, pwr_col, pwr_brd = self.t("btn_stop"), "#E57373", "#4A252B"
        else:
            pwr_txt, pwr_col, pwr_brd = self.t("btn_start"), "#A3B84B", "#394420"
        pwr_bg = "#1A2026" if self._hover_btn == "power" else PANEL
        c.create_rectangle(x1, y, x2, y + btn_h, fill=pwr_bg, outline=pwr_brd, width=1)
        c.create_text((x1 + x2) / 2, y + btn_h / 2, fill=pwr_col, font=self.f_small, text=pwr_txt)

        if not self.connected:
            pau_txt, pau_col, pau_brd, pau_bg = self.t("btn_pause"), "#49525B", "#232A31", PANEL
        elif paused:
            pau_txt, pau_col, pau_brd = self.t("btn_resume"), "#E9C341", "#5A4E22"
            pau_bg = "#1A2026" if self._hover_btn == "pause" else PANEL
        else:
            pau_txt, pau_col, pau_brd = self.t("btn_pause"), FG, "#2F3840"
            pau_bg = "#1A2026" if self._hover_btn == "pause" else PANEL
        c.create_rectangle(x3, y, x4, y + btn_h, fill=pau_bg, outline=pau_brd, width=1)
        c.create_text((x3 + x4) / 2, y + btn_h / 2, fill=pau_col, font=self.f_small, text=pau_txt)

    def _hex_pts(self, cx, cy, r):
        pts = []
        for a in range(6):
            ang = math.pi / 6 + a * math.pi / 3      # pointy-top
            pts.append(cx + r * math.cos(ang))
            pts.append(cy + r * math.sin(ang))
        return pts

    def _sparkline(self, c, x, y, w, h, data, dim, color):
        c.create_rectangle(x, y, x + w, y + h, fill=PANEL, outline="")
        data = [v for v in data if isinstance(v, (int, float))]
        if not data:
            c.create_text(x + w / 2, y + h / 2, fill=FG_DIM, font=self.f_small,
                          text=self.t("no_history"))
            return
        n = len(data)
        vmax = max(max(data), 1.0)
        if n == 1:      # одна точка — line не принять (нужно >=4 координат)
            px = x + w / 2
            py = y + h - (data[0] / vmax) * (h - 4) - 2
            c.create_oval(px - 1.5, py - 1.5, px + 1.5, py + 1.5,
                          fill=color, outline="")
        else:
            pts = []
            for i, v in enumerate(data):
                px = x + (i / (n - 1)) * w
                py = y + h - (v / vmax) * (h - 4) - 2
                pts.extend((px, py))
            c.create_line(pts, fill=color, width=1)
        c.create_text(x + 4, y + 2, anchor="nw", fill=dim, font=self.f_small,
                      text=self.t("spark", v=vmax))

    def run(self):
        self.root.mainloop()


def main():
    Widget().run()


if __name__ == "__main__":
    main()
