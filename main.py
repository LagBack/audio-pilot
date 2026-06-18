#!/usr/bin/env python3
"""AudioPilot — Per-app audio router for Windows.

Routes individual applications' audio to different output devices
(earbuds, Bluetooth speaker, etc.) via a simple GUI.

Usage:
    python main.py
"""

from __future__ import annotations

import logging
import sys

# Suppress pycaw COM garbage collection warnings
logging.getLogger("pycaw").setLevel(logging.WARNING)


def setup_logging() -> None:
    """Configure structured logging."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[logging.StreamHandler(sys.stdout)],
    )


def main() -> None:
    """Entry point — create the app and start the event loop."""
    setup_logging()

    from ui import AudioPilotApp
    app = AudioPilotApp()
    app.run()


if __name__ == "__main__":
    main()
