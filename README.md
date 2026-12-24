<div align="center">

# Basalt Widget

**Live system-load widget for your Windows desktop** — token speed, hardware stats and an MoE expert honeycomb, all in one frameless panel.

[English](#english) · [Русский](#русский)

</div>

---

## English

### What it is

Basalt Widget is a lightweight desktop widget for monitoring a [Basalt](https://github.com/nobless2) inference panel. It shows live LLM inference metrics and hardware state directly on your desktop, styled with the same dark "ember" palette as the panel itself.

### Features

- **Token speed** — decode / prefill speed (tokens/s) with a 60-second sparkline and KV-cache state.
- **Hardware stats** — GPU and CPU utilization, VRAM, temperature and power draw.
- **MoE honeycomb** — a 576-cell map of mixture-of-experts routing:
  - color = where the expert lives (VRAM / peer GPU / CPU / SSD);
  - brightness = how actively the expert is being routed to;
  - a "hot experts" counter on top.
- **Desktop pinning** — the widget can be pinned *into* the desktop layer (behind all windows, like part of the wallpaper) or floated *above* windows. Toggle it in the context menu.
- **Background transparency** — the background fades (menu shows the transparency level: 0 % = fully visible, 100 % = fully transparent), while text, charts and the honeycomb stay fully opaque and readable at any setting.
- **System tray** — show/hide, autostart with Windows, language switch, opacity.
- **Drag & drop** — move the widget by dragging anywhere on it; position is remembered.
- **Single instance** — launching the widget again gracefully exits the old copy.

### Data source

The widget subscribes to the SSE stream of the Basalt panel:

```
http://<HOST>:<PORT>/api/state/stream
```

Default host/port can be overridden with environment variables:

| Variable      | Default          | Description       |
|---------------|------------------|-------------------|
| `BASEL_HOST`  | `192.168.220.46` | Panel host        |
| `BASEL_PORT`  | `8080`           | Panel port        |

### Requirements

- Windows 10/11
- Python 3 with `tkinter` (standard library only — **no pip packages required**)

### Run

```bash
python basalt_widget.py
```

or double-click `Запуск Базальт.bat` (starts the widget without a console window).

### Controls

Right-click the widget (or the tray icon) for the menu:

- **Over windows / Hide on desktop** — toggle Z-order mode;
- **Autostart with Windows** — register/unregister in `HKCU\...\Run`;
- **Language** — Русский / English;
- **Background opacity** — 0 / 25 / 50 / 75 / 100 %;
- **Close**.

Left-click and drag anywhere — move the widget.

### Settings file

`.basalt_widget.json` (created automatically, kept out of git) stores window position, Z-mode, language and opacity.

---

## Русский

### Что это

Basalt Widget — лёгкий виджет для мониторинга панели инференса [Basalt](https://github.com/nobless2). Он показывает метрики LLM-инференса и состояние железа прямо на рабочем столе в тёмной «угольной» палитре панели.

### Возможности

- **Скорость токенов** — decode / prefill (токенов/с), спарклайн за 60 секунд и состояние KV-кэша.
- **Железо** — загрузка GPU и CPU, VRAM, температура и энергопотребление.
- **Соты MoE** — карта маршрутизации экспертов Mixture-of-Experts (576 ячеек):
  - цвет = где живёт эксперт (VRAM / peer GPU / CPU / SSD);
  - яркость = насколько активно эксперт используется;
  - счётчик «горячих» экспертов сверху.
- **Прикрепление к рабочему столу** — виджет можно спрятать *в слой рабочего стола* (позади всех окон, как часть обоев) или держать *поверх окон*. Переключается в контекстном меню.
- **Прозрачность фона** — фон можно затемнить (в меню показывается уровень прозрачности: 0 % = фон видим, 100 % = фон полностью прозрачный), при этом текст, графики и соты остаются полностью непрозрачными и читаемыми.
- **Системный трей** — показать/скрыть, автозапуск с Windows, язык, прозрачность.
- **Перетаскивание** — виджет двигается перетаскиванием в любой точке; позиция запоминается.
- **Один экземпляр** — повторный запуск корректно завершает старую копию.

### Источник данных

Виджет подписывается на SSE-поток панели Basalt:

```
http://<HOST>:<PORT>/api/state/stream
```

Адрес по умолчанию переопределяется переменными окружения:

| Переменная    | Значение          | Описание        |
|---------------|-------------------|-----------------|
| `BASEL_HOST`  | `192.168.220.46`  | Хост панели     |
| `BASEL_PORT`  | `8080`            | Порт панели     |

### Требования

- Windows 10/11
- Python 3 с `tkinter` (только стандартная библиотека — **pip-пакеты не нужны**)

### Запуск

```bash
python basalt_widget.py
```

или двойной клик по `Запуск Базальт.bat` (запуск без окна консоли).

### Управление

Правый клик по виджету (или по иконке в трее) открывает меню:

- **Поверх окон / Спрятать на рабочий стол** — переключение Z-порядка;
- **Автозапуск с Windows** — запись/удаление в `HKCU\...\Run`;
- **Язык** — Русский / English;
- **Прозрачность фона** — 0 / 25 / 50 / 75 / 100 %;
- **Закрыть**.

Перетаскивание левой кнопкой мыши в любой точке — перемещение виджета.

### Файл настроек

`.basalt_widget.json` (создаётся автоматически, в git не попадает) хранит позицию окна, Z-режим, язык и прозрачность.