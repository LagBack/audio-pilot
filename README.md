# AudioPilot — Per-App Audio Router for Windows

> **⚠️ Disclaimer:** This project is a work in progress and is not yet complete. There are known issues and it may not function properly in all scenarios. Use at your own risk. Contributions are welcome!

Route audio from individual applications to different output devices (e.g., Spotify → kitchen Bluetooth speaker, everything else → headphones).

## Quick Start

```bash
pip install -r requirements.txt
python main.py
```

## Features

- **Auto-detects** all connected audio output devices and running audio-playing apps
- **Simple drag-and-drop UI** — pick any app row, select the target speaker from the dropdown
- **Per-app routing** — each app's audio goes to whichever device you choose
- **Persistent** — your routing rules are saved to config/registry and applied on every launch
- **Auto-refresh** every 5 seconds for new/ended apps

## How It Works

1. Lists all active render (output) endpoints on your Windows machine
2. Discovers every app that currently has an active audio session
3. Lets you assign any session to any device
4. Uses the Windows `SetPersistedDefaultAudioEndpoint` API (same as EarTrumpet/SoundVolumeView) to persist per-process routing

## Files

| File | Purpose |
|------|---------|
| `main.py` | Entry point |
| `ui.py` | ttkbootstrap desktop GUI |
| `device_manager.py` | Enumerates render endpoints via pycaw |
| `session_manager.py` | Discovers active audio sessions + process info |
| `router.py` | Per-process routing (registry + config) |
| `config.py` | JSON persistence (`%APPDATA%\audiopilot\routes.json`) |

## Requirements

- Windows 10/11
- Python 3.10+
