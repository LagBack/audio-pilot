"""AudioPilot GUI — ttkbootstrap desktop application.

Main window layout:
  Header   - title + [Refresh] [Apply All] [Clear All] buttons
  Left panel (70%) : scrollable list of active sessions with device dropdowns
  Right panel (30%): available output devices with default marker
  Status bar       : session count, pending changes, last update time

Each session row shows: process name + volume %, and a device Combobox.
Changing a dropdown stages the routing; 'Apply All' commits all changes.
"""

from __future__ import annotations

import logging
import tkinter as tk
from typing import Any

import ttkbootstrap as tb
from ttkbootstrap.scrolled import ScrolledFrame

logger = logging.getLogger(__name__)


class SessionRow:
    """A single row in the sessions panel with name + device dropdown."""

    def __init__(self, master: tk.Frame, process_name: str):
        self.process_name = process_name
        self.guid: str = ""  # Set by App when binding callbacks

        # Container frame for the row
        self.frame = tb.Frame(master, bootstyle="light")
        self.frame.pack(fill=tk.X, padx=4, pady=(0, 1))

        # Left: process name label
        display_name = process_name
        if display_name.lower().endswith(".exe"):
            display_name = display_name[:-4]
        display_name = display_name[0].upper() + display_name[1:]

        self.name_label = tb.Label(
            self.frame,
            text=display_name,
            font=("Segoe UI", 10),
            bootstyle="default",
        )
        self.name_label.pack(side=tk.LEFT, padx=(4, 0))

        # Small volume status
        self.volume_var = tb.StringVar(value="100%")
        self.vol_label = tb.Label(
            self.frame,
            textvariable=self.volume_var,
            font=("Segoe UI", 9),
            foreground="#6c757d",
        )
        self.vol_label.pack(side=tk.LEFT, padx=(8, 0))

        # Right: device dropdown
        self.device_combo = tb.Combobox(
            self.frame,
            width=28,
            state="readonly",
            bootstyle="light",
        )
        self.device_combo.pack(side=tk.RIGHT, padx=(4, 0), fill=tk.X, expand=True)

    def set_devices(self, device_names: list[str]) -> None:
        """Populate the device dropdown with available devices."""
        self.device_combo["values"] = device_names
        if not self.device_combo.get() and device_names:
            self.device_combo.set(device_names[0])

    @property
    def device_name(self) -> str:
        return self.device_combo.get()

    def set_volume(self, pct: int) -> None:
        self.volume_var.set(f"{pct}%")


class AudioPilotApp:
    """Main application window."""

    REFRESH_INTERVAL_MS = 5000

    def __init__(self) -> None:
        # Import backend modules (inside method to avoid circular issues)
        from device_manager import get_active_output_devices as _dm_get
        from session_manager import get_active_audio_sessions as _sm_get
        from router import apply_all_routes as _router_apply, clear_route as _router_clear
        from config import load_config as _cfg_load, save_config as _cfg_save

        self._dm_get = _dm_get
        self._sm_get = _sm_get
        self._router_apply = _router_apply
        self._router_clear = _router_clear
        self._cfg_load = _cfg_load
        self._cfg_save = _cfg_save

        # Application state
        self.devices: list[Any] = []     # device_manager.AudioDevice instances
        self.sessions: dict[str, SessionRow] = {}  # session_guid -> SessionRow
        self.pending_changes: dict[str, tuple[str, str]] = {}  # guid -> (device_name, device_id)

        # ── Build UI ───────────────────────────────────────────────────
        self.root = tb.Window(themename="darkly")
        self.root.title("AudioPilot - Audio Router")
        self.root.geometry("950x620")
        self.root.minsize(700, 450)

        self._build_header()
        self._build_body()
        self._build_status()

        # Initial load
        self._refresh_all()

        # Start auto-refresh loop
        self.root.after(self.REFRESH_INTERVAL_MS, self._auto_refresh)

    def _build_header(self) -> None:
        """Top toolbar with title and action buttons."""
        header = tb.Frame(self.root)
        header.pack(fill=tk.X, padx=16, pady=(12, 8))

        tb.Label(
            header,
            text="AudioPilot",
            font=("Segoe UI", 16, "bold"),
            foreground="#dee2e6",
        ).pack(side=tk.LEFT)

        btn_frame = tb.Frame(header)
        btn_frame.pack(side=tk.RIGHT)

        self.refresh_btn = tb.Button(
            btn_frame, text="Refresh", bootstyle="outline-secondary",
            command=self._on_refresh, width=10,
        )
        self.refresh_btn.pack(side=tk.LEFT, padx=(0, 6))

        self.apply_btn = tb.Button(
            btn_frame, text="Apply All", bootstyle="success",
            command=self._on_apply_all, width=12,
        )
        self.apply_btn.pack(side=tk.LEFT, padx=(0, 6))

        self.clear_btn = tb.Button(
            btn_frame, text="Clear All", bootstyle="outline-danger",
            command=self._on_clear_all, width=10,
        )
        self.clear_btn.pack(side=tk.LEFT)

        # Pending-changes badge
        self.pending_var = tb.StringVar(value="")
        self.badge = tb.Label(
            btn_frame, textvariable=self.pending_var,
            font=("Segoe UI", 9, "bold"),
            foreground="#fd7e14",
        )
        self.badge.pack(side=tk.LEFT, padx=(8, 0))

    def _build_body(self) -> None:
        """Split panes: sessions (left) + devices (right)."""
        body = tb.Frame(self.root)
        body.pack(fill=tk.BOTH, expand=True, padx=16, pady=(4, 0))

        # ── Left panel: active sessions ────────────────────────────────
        left_frame = tb.Frame(body)
        left_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 8))

        # Title bar for left panel
        tb.Label(
            left_frame,
            text="Active Sessions",
            font=("Segoe UI", 10, "bold"),
        ).pack(fill=tk.X, padx=(2, 2), pady=(4, 0))

        self._scrollable = ScrolledFrame(left_frame, bootstyle="primary")
        self._scrollable.pack(fill=tk.BOTH, expand=True)

        # Header row (static labels)
        hdr = tb.Frame(self._scrollable)
        hdr.pack(fill=tk.X, padx=4, pady=(6, 2))

        tb.Label(hdr, text="App", font=("Segoe UI", 9, "bold"), foreground="#adb5bd").pack(
            side=tk.LEFT, fill=tk.X, expand=True
        )
        tb.Label(hdr, text="Volume", font=("Segoe UI", 9, "bold"), foreground="#adb5bd").pack(
            side=tk.RIGHT, padx=(40, 0)
        )
        tb.Label(hdr, text="Device", font=("Segoe UI", 9, "bold"), foreground="#adb5bd").pack(
            side=tk.RIGHT
        )

        # ── Right panel: available devices ─────────────────────────────
        right_frame = tb.Frame(body)
        right_frame.pack(side=tk.RIGHT, fill=tk.Y, padx=(0, 0), ipadx=4)

        # Title bar for right panel
        tb.Label(
            right_frame,
            text="Devices",
            font=("Segoe UI", 10, "bold"),
        ).pack(fill=tk.X, pady=(4, 0))

        self.device_list = ScrolledFrame(right_frame, bootstyle="secondary")
        self.device_list.pack(fill=tk.BOTH, expand=True, padx=2, pady=2)

    def _build_status(self) -> None:
        """Bottom status bar."""
        self.status_var = tb.StringVar(value="Initializing...")
        status_bar = tb.Label(
            self.root,
            textvariable=self.status_var,
            bootstyle="secondary",
            relief=tk.SUNKEN,
            anchor=tk.W,
        )
        status_bar.pack(fill=tk.X, side=tk.BOTTOM, padx=16, pady=(4, 8))

    # ── Core logic ────────────────────────────────────────────────────

    def _refresh_all(self) -> None:
        """Reload devices and sessions from the system."""
        try:
            self.devices = self._dm_get()
        except Exception as exc:
            self.status_var.set(f"Device error: {exc}")
            return

        if not self.devices:
            self.status_var.set("No audio output devices found.")
            return

        # Get saved config rules for pre-selecting
        config_rules = {}
        try:
            rules = self._cfg_load()
            for r in rules:
                config_rules[r.process_name] = (r.device_id, r.device_name)
        except Exception:
            pass

        # Load sessions
        try:
            session_infos = self._sm_get(self.devices)
        except Exception as exc:
            self.status_var.set(f"Session error: {exc}")
            return

        device_names = [d.friendly_name for d in self.devices]
        id_to_name = {d.device_id: d.friendly_name for d in self.devices}

        # Build/update rows
        existing_guids = set(self.sessions.keys())
        incoming_guids = {getattr(s, "session_guid", f"pid:{s.pid}") for s in session_infos}

        # Remove ended sessions
        for guid in list(existing_guids):
            if guid not in incoming_guids:
                row = self.sessions.pop(guid)
                try:
                    row.frame.destroy()
                except tk.TclError:
                    pass
                self.pending_changes.pop(guid, None)

        # Add/update rows
        for info in session_infos:
            vol_pct = int(info.current_volume * 100)
            guid = info.session_guid

            if guid in existing_guids:
                row = self.sessions[guid]
                row.set_devices(device_names)
                row.set_volume(vol_pct)
            else:
                row = SessionRow(self._scrollable, info.process_name)
                row.guid = guid
                row.set_devices(device_names)

                # Bind the dropdown callback
                combo_ref = row.device_combo
                def make_handler(g=guid, dn=id_to_name):
                    def handler(_event=None):
                        selected = combo_ref.get()
                        did = dn.get(selected, "")
                        if selected and did:
                            self.pending_changes[g] = (selected, did)
                            count = len(self.pending_changes)
                            if count > 0:
                                self.pending_var.set(f"({count} pending)")
                                self.badge.pack(side=tk.LEFT, padx=(8, 0))
                        else:
                            self.pending_changes.pop(g, None)
                            if not self.pending_changes:
                                self.pending_var.set("")
                                self.badge.pack_forget()
                    return handler

                combo_ref.bind("<<ComboboxSelected>>", make_handler())
                self.sessions[guid] = row

            # Pre-select from config or current device
            cfg_sel = None
            if info.process_name in config_rules:
                _did, dname = config_rules[info.process_name]
                if dname in device_names:
                    cfg_sel = dname
            elif info.device_name in device_names and not row.device_combo.get():
                cfg_sel = info.device_name

            if cfg_sel:
                row.device_combo.set(cfg_sel)

        # Update pending badge
        count = len(self.pending_changes)
        if count > 0:
            self.pending_var.set(f"({count} pending)")
            self.badge.pack(side=tk.LEFT, padx=(8, 0))
        else:
            self.pending_var.set("")
            self.badge.pack_forget()

        # Update device sidebar
        self._update_device_list()

        # Status bar
        n = len(session_infos)
        rules_n = len(config_rules)
        self.status_var.set(
            f"{n} session{'s' if n != 1 else ''} active"
            + (f" | {rules_n} rule{'s' if rules_n != 1 else ''} saved" if rules_n else "")
        )

    def _update_device_list(self) -> None:
        """Rebuild the device sidebar."""
        for w in self.device_list.winfo_children():
            try:
                w.destroy()
            except tk.TclError:
                pass

        if not self.devices:
            tb.Label(
                self.device_list, text="No devices connected",
                foreground="#6c757d", font=("Segoe UI", 10),
            ).pack(pady=20)
            return

        for dev in self.devices:
            frame = tb.Frame(self.device_list)
            frame.pack(fill=tk.X, padx=4, pady=(0, 2))

            marker = "o" if dev.is_default else "o"
            color = "#20c997" if dev.is_default else "#adb5bd"
            label_text = f"[{marker}] {dev.friendly_name}"
            tb.Label(
                frame,
                text=label_text,
                font=("Segoe UI", 10),
                foreground=color,
            ).pack(side=tk.LEFT)

    # ── Button callbacks ──────────────────────────────────────────────

    def _on_refresh(self) -> None:
        self._refresh_all()

    def _on_apply_all(self) -> None:
        """Commit all pending routing changes."""
        if not self.pending_changes:
            return

        # Build routing rules from pending changes
        rules_to_apply = []
        for guid, (device_name, device_id) in self.pending_changes.items():
            row = self.sessions.get(guid)
            if row and row.process_name:
                rules_to_apply.append({
                    "process_name": row.process_name,
                    "device_id": device_id,
                    "device_name": device_name,
                    "success": True,
                })

        results = self._router_apply(rules_to_apply)  # type: ignore[arg-type]
        ok = sum(1 for v in results.values() if v)
        failed = len(results) - ok if results else 0

        # Save rules to JSON config file for persistence across restarts
        try:
            from dataclasses import dataclass, asdict
            @dataclass(frozen=True)
            class _Rule:
                process_name: str
                device_id: str
                device_name: str
                def to_dict(self): return asdict(self)

            new_rules = []
            existing = self._cfg_load()
            for r in existing:
                if r.process_name not in {rd["process_name"] for rd in rules_to_apply}:
                    new_rules.append(r)
            for rd in rules_to_apply:
                new_rules.append(_Rule(rd["process_name"], rd["device_id"], rd["device_name"]))
            self._cfg_save(new_rules)
        except Exception as exc:
            logger.error("Failed to save config: %s", exc)

        msg = f"Applied {ok}/{ok} routes OK" if not failed else f"OK: {ok}, Failed: {failed}"
        self.status_var.set(msg)

        # Clear pending and refresh
        self.pending_changes.clear()
        self.root.after(100, lambda: self._refresh_all())  # Defer to avoid callback conflict

    def _on_clear_all(self) -> None:
        """Clear all per-process routing rules."""
        import os
        config_path = os.path.join(os.environ.get("APPDATA", ""), "audiopilot", "routes.json")
        try:
            if os.path.exists(config_path):
                os.unlink(config_path)
        except OSError:
            pass

        self.pending_changes.clear()
        for guid in list(self.sessions.keys()):
            row = self.sessions[guid]
            if hasattr(row, "process_name"):
                self._router_clear(row.process_name)  # type: ignore[arg-type]

        self._refresh_all()
        self.status_var.set("All routing rules cleared")

    def _auto_refresh(self) -> None:
        """Background refresh loop."""
        self._refresh_all()
        self.root.after(self.REFRESH_INTERVAL_MS, self._auto_refresh)

    def run(self) -> None:
        """Start the application event loop."""
        self.root.mainloop()
