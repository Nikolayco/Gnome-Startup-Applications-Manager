# GNOME Startup Applications Manager

🌍 **[Türkçe](README.tr.md) | English | [Русский](README.ru.md) | [Български](README.bg.md)**

---

> I was looking for a single application that could both manage GNOME startup applications **and** work as a proper task scheduler — running scripts at specific intervals, on boot, or at a set time. I couldn’t find anything that did both well, so I built it myself.

![GNOME Startup Applications Manager Screenshot](images/image1.png)

---

A modern **GTK 4 + Libadwaita** manager for startup applications with a full-fledged **Task Scheduler** backed by `systemd --user` and an integrated **Logs Viewer**. Built entirely in Python — zero external PyPI dependencies — and natively compatible with **GNOME (Wayland & X11)** as well as **Linux Mint Cinnamon (Mint 21 & Mint 22)**.

The application **automatically detects your system language** and displays in Turkish, English, Russian, or Bulgarian, adapting seamlessly to GNOME's Light and Dark themes.

---

## ✨ Features

### Startup Manager
- **Native GTK 4 + Libadwaita UI** — modern GNOME design with automatic dark/light mode and single-instance activation
- **Real Application Icons** — renders reverse-DNS themed icons (`org.gnome.*`), Flatpak icons, and custom icon file paths
- **Live Status & Full Process-Tree Resource Usage** — real-time recursive CPU (%) and RAM (MB/GB) tracking across child/worker processes
- **Multi-Select** — start, stop, or delete multiple apps simultaneously
- **Safe Process Stopping** — graceful `SIGTERM` with escalation fallback via verified PID files; never kills unrelated processes
- **Non-Destructive System Overrides** — toggling system entries preserves `OnlyShowIn`, `AutostartCondition`, and `X-GNOME-Autostart-Phase`; allows resetting user overrides or root deletion via Polkit (`pkexec`)
- **Terminal Mode (Wayland & X11)** — supports `gnome-terminal`, `ptyxis`, `kgx`, `xfce4-terminal`, `x-terminal-emulator`, and `xterm`
- **Startup Delay & Inline Mini Script Editor** — configure per-app delay in seconds or write inline Bash scripts directly

### Task Scheduler (Cron Alternative)
- **Interval** — reliably run every N seconds / minutes / hours / days / weeks (`OnActiveSec` + `OnUnitActiveSec`)
- **Calendar** — everyday, weekday selector (`Mon`–`Sun`), specific calendar date, or full `systemd` `OnCalendar` expressions (validated via `systemd-analyze`)
- **Boot & Login** — run at system boot (background without login via Lingering) or session startup
- **Safe Editing & Specifier Escaping** — supports `%` commands (e.g. `date +%Y-%m-%d`) and automatically rolls back unit files if validation fails
- **Manual Trigger** — “Run Now” button to test tasks immediately
- **Lingering Support** — one-click `loginctl enable-linger` from Settings

### Logs & System Integration
- **Integrated Logs Viewer** — inspect bounded timestamped stdout/stderr logs and `systemd` user journal entries per app or task
- **System Tray (AppIndicator & Linux Mint XApp)** — optional background tray icon & Quick Launch menu supporting both `AyatanaAppIndicator3` and Mint's native `XApp.StatusIcon`
- **GNOME & Linux Mint Cinnamon Ready (Wayland & X11)** — proper desktop app ID (`io.github.nikolayco.StartupManager`), `StartupWMClass`, `Mint-Y-Dark` theme synchronization, `X-Cinnamon` autostart keys, and pure-GTK 4 fallback when `libadwaita` is absent
- **Safe Uninstallation** — unwrapping mechanism ensures your own startup entries continue working standalone even if you uninstall the manager
- **Multi-language** — Turkish 🇹🇷, English 🇬🇧, Russian 🇷🇺, Bulgarian 🇧🇬

---

## ⌨️ Keyboard Shortcuts

| Shortcut | Function |
|----------|----------|
| `Ctrl + N` | Add a new startup application / scheduled task |
| `Ctrl + E` | Edit selected item |
| `Ctrl + S` | Start selected application / run selected task |
| `Ctrl + K` | Stop selected application |
| `Ctrl + L` | View logs for selected item |
| `Ctrl + F` | Focus the search box |
| `F5` | Refresh status and lists |
| `Delete` | Delete selected item(s) |

---

## 🚀 Installation

```bash
([ -d Gnome-Startup-Applications-Manager ] && git -C Gnome-Startup-Applications-Manager pull || git clone https://github.com/Nikolayco/Gnome-Startup-Applications-Manager.git); cd Gnome-Startup-Applications-Manager && bash install.sh
```

This installs `baslangic-yoneticisi` to `~/.local/bin` and adds it to your **GNOME App Grid** automatically.

**CLI Options:** `baslangic-yoneticisi [--tray] [--version] [--help]`

**Requirements:** Python 3.8+, GTK 4 (`gir1.2-gtk-4.0`), `systemd` *(`install.sh` automatically installs `gir1.2-gtk-4.0`, `gir1.2-adw-1`, and tray bindings when missing; Linux Mint `gir1.2-xapp-1.0` is supported natively)*

---

## 🗑️ Uninstallation

```bash
([ -d Gnome-Startup-Applications-Manager ] && git -C Gnome-Startup-Applications-Manager pull || git clone https://github.com/Nikolayco/Gnome-Startup-Applications-Manager.git); cd Gnome-Startup-Applications-Manager && bash uninstall.sh
```

> **Note:** Your own `.desktop` autostart entries are NOT deleted — any wrapped entries are cleanly restored to standalone commands so they continue launching normally.

---

*Developed by Nikolayco*
