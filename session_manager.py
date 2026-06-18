"""Active audio session discovery via pycaw / Windows Core Audio API.

Enumerates all active audio sessions across render endpoints and resolves
process information (name, icon path, window title) via psutil and pywin32.
"""

from __future__ import annotations

import ctypes
import logging
import warnings
from dataclasses import dataclass

warnings.filterwarnings("ignore", category=DeprecationWarning)
warnings.filterwarnings("ignore", message="Exception.*", category=UserWarning)
warnings.filterwarnings("ignore", message="COMError attempting to get property", category=UserWarning)

try:
    from pycaw.pycaw import AudioUtilities
except ImportError:
    AudioUtilities = None  # type: ignore

import psutil

logger = logging.getLogger(__name__)


def _is_render_device(device_id: str) -> bool:
    """Check if a device ID represents a render (output) endpoint.

    Render endpoints on Windows have IDs matching {0.0.0.PID}.{GUID}.
    Capture endpoints use {0.0.1.PID}.{GUID} (third segment = 1).
    We filter by the third segment being '0'.
    """
    if not device_id or not device_id.startswith("{"):
        return False
    inner = device_id[1:]
    parts = inner.split(".")
    if len(parts) < 3:
        return False
    return parts[1] == "0" and parts[2] == "0"


# Local IMMDevice COM interface for IAudioSessionManager2 activation.
try:
    import comtypes

    class _IMMDevice(comtypes.IUnknown):  # type: ignore[name-defined]
        """Windows Core Audio IMMDevice interface."""
        _iid_ = comtypes.GUID("{D666063F-1587-4E43-81F1-B948E807366F}")

    IMMDevice = _IMMDevice  # type: ignore[misc, assignment]
except ImportError:
    IMMDevice = None  # type: ignore[misc, assignment]


@dataclass(frozen=True)
class AudioSessionInfo:
    """Information about a single active audio session."""
    pid: int
    process_name: str
    window_title: str
    current_volume: float        # 0.0 – 1.0
    device_id: str
    device_name: str
    session_guid: str
    is_muted: bool

    def label(self) -> str:
        """Display label for the UI (e.g. 'Spotify')."""
        name = self.process_name
        if name.lower().endswith(".exe"):
            name = name[:-4]
        return name.capitalize()


def get_active_audio_sessions(devices: list) -> list[AudioSessionInfo]:  # noqa: ANN001
    """Enumerate all active audio sessions across the given devices.

    For each device, activates its IAudioSessionManager2 via COM and enumerates
    sessions directly on that endpoint — this gives accurate per-device assignment
    instead of assigning every session to the default device.

    Args:
        devices: List of AudioDevice objects from device_manager.

    Returns:
        List of AudioSessionInfo, one per active (non-system) session.
    """
    if AudioUtilities is None:
        logger.warning("pycaw not available — no session enumeration")
        return []

    results: list[AudioSessionInfo] = []
    device_map = {d.device_id: d.friendly_name for d in devices}
    default_device = devices[0] if devices else None

    # ── Build a mapping of which sessions live on which output endpoint ────
    session_to_device = _map_sessions_to_devices(devices)

    try:
        sessions = AudioUtilities.GetAllSessions()
    except Exception as exc:
        logger.error("Failed to enumerate sessions: %s", exc)
        return []

    for session in sessions:
        try:
            # Skip system sounds
            if _is_system_session(session):
                continue

            pid = session.ProcessId
            if pid is None or pid == 0:
                continue

            process_name = _resolve_process_name(pid)
            if not process_name:
                process_name = f"Unknown (PID {pid})"

            window_title = _get_window_title(pid)
            current_volume = _get_session_volume(session)
            session_guid = _get_session_guid(session)
            is_muted = bool(_get_session_mute(session))

            # Use the mapped device; fall back to default if no mapping found.
            assigned_device = session_to_device.get(
                session_guid, default_device if default_device else None
            )

            results.append(AudioSessionInfo(
                pid=pid,
                process_name=process_name,
                window_title=window_title,
                current_volume=current_volume,
                device_id=assigned_device.device_id if assigned_device else "",
                device_name=assigned_device.friendly_name
                if assigned_device
                else "Default",
                session_guid=session_guid,
                is_muted=is_muted,
            ))
        except Exception as exc:
            logger.debug("Skipping inaccessible session: %s", exc)

    return results


# ── Helpers ───────────────────────────────────────────────────────────


def _is_system_session(session) -> bool:  # noqa: ANN001
    """Return True if this is a system sound session (skip it)."""
    try:
        return session.IsSystemSoundsSession()
    except Exception:
        return False


def _resolve_process_name(pid: int) -> str | None:
    """Resolve a PID to its process name string (e.g. 'spotify.exe')."""
    try:
        proc = psutil.Process(pid)
        return proc.name()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return None


def _get_window_title(pid: int) -> str:
    """Get the main window title for a process. Returns '' if unavailable."""
    try:
        import win32gui

        def _walker(hwnd, results):
            if win32gui.IsWindowVisible(hwnd):
                title = win32gui.GetWindowText(hwnd)
                _, win_pid = win32gui.GetWindowThreadProcessId(hwnd)  # type: ignore[arg-type]
                if win_pid == pid and title:
                    results.append(title)
                    return False  # stop enumeration
            return True

        found: list[str] = []
        win32gui.EnumWindows(_walker, found)
        return found[0] if found else ""
    except Exception:
        return ""


def _get_session_volume(session) -> float:
    """Get the master volume for a session as a 0.0–1.0 float."""
    try:
        simple_vol = session.SimpleAudioVolume
        if simple_vol is None:
            return 1.0
        level = simple_vol.GetMasterVolume()
        return float(level) if isinstance(level, (int, float)) else 1.0
    except Exception:
        return 1.0


def _get_session_mute(session) -> int:
    """Get the mute state for a session (0 or 1)."""
    try:
        simple_vol = session.SimpleAudioVolume
        if simple_vol is None:
            return 0
        muted = simple_vol.GetMute()
        return int(muted) if muted is not None else 0
    except Exception:
        return 0


def _get_session_guid(session) -> str:
    """Get the session instance identifier (GUID string)."""
    try:
        inst_id = getattr(session, "InstanceIdentifier", "")
        if inst_id:
            # Some sessions have a GUID bytes-like object
            if isinstance(inst_id, (bytes, bytearray)):
                return inst_id.decode("utf-8", errors="replace")
            return str(inst_id)
    except Exception:
        pass

    # Fallback: use ProcessId as unique key
    return f"pid:{session.ProcessId}" if hasattr(session, "ProcessId") else ""


def _map_sessions_to_devices(  # noqa: ANN001
    devices: list,
) -> dict[str, object]:
    """Map session GUIDs to their actual output device.

    Uses pycaw's GetAllDevices() directly (bypassing our filtered list) to
    access each endpoint's IAudioSessionManager2 — this is the only reliable
    way because pycaw handles COM initialization internally.

    Returns a dict of session_guid → AudioDevice.
    """
    mapping: dict[str, object] = {}  # session_guid → AudioDevice

    if AudioUtilities is None:
        return mapping

    try:
        import comtypes

        IAudioSessionManager2_iid = comtypes.IID(
            "{77AA99A0-1DB6-4170-B3C5-E330BF9BCBFE}"
        )

        # Create IMMDevice enumerator COM object.
        dev_enumerator = ctypes.pythonapi.CoCreateInstance(
            comtypes.GUID("{A95664D2-9614-4F35-A746-DE8DB63E0D0A}"),
            None,
            comtypes.CLSCTX_ALL,
            comtypes.IID(IMMDevice),
        )
        if dev_enumerator is None:
            return mapping

        imm = dev_enumerator.QueryInterface(comtypes.IID(IMMDevice))
        if imm is None:
            return mapping

    except Exception:
        return mapping

    # Build a lookup from device GUID → our AudioDevice object.
    guid_to_device: dict[str, object] = {d.device_id: d for d in devices}

    # Iterate each unique render endpoint (all_devices handles dedup internally).
    try:
        all_endpoints = AudioUtilities.GetAllDevices()
    except Exception:
        return mapping

    seen_guids: set[str] = set()
    for dev in all_endpoints:
        try:
            did = dev.id  # type: ignore[attr-defined]
            if did not in guid_to_device or did in seen_guids:
                continue
            # Only process render endpoints.
            if not _is_render_device(did):
                continue
            seen_guids.add(did)

            target_dev = guid_to_device[did]

            # Query IAudioSessionManager2 on this endpoint.
            try:
                iface_ptr = dev.QueryInterface(comtypes.IID(IMMDevice))  # type: ignore[attr-defined]
                if iface_ptr is None:
                    continue
            except Exception:
                continue

            audio_mgr2_ptr = imm.Activate(  # type: ignore[union-attr]
                IAudioSessionManager2_iid,
                comtypes.CLSCTX_ALL,
                None,
            )
            if audio_mgr2_ptr is None:
                continue

            try:
                audio_mgr = _wrap_com_object(audio_mgr2_ptr)
                session_enum = audio_mgr.GetSession()  # type: ignore[union-attr]
                for sess in session_enum:  # type: ignore[union-attr]
                    if _is_system_session(sess):
                        continue
                    sid = _get_session_guid(sess)
                    if sid and sid not in mapping:
                        mapping[sid] = target_dev  # First device with this endpoint
            except Exception:
                pass
        except Exception:
            continue

    return mapping


def _wrap_com_object(raw_ptr) -> object:
    """Wrap a raw COM pointer (IUnknown-derived) into a Python-callable object.

    Creates a thin wrapper that delegates method calls to the underlying COM object,
    bypassing comtypes gencache which is slow and unreliable on some systems.
    """
    try:
        import pythoncom  # type: ignore[import-not-found]
        import win32com.client  # type: ignore[import-not-found]

        obj = win32com.client.Dispatch(  # type: ignore[union-attr]
            pythoncom.IID_IUnknown, raw_ptr
        )
        return obj
    except Exception:
        pass

    # Fallback: minimal ctypes-based COM proxy.
    import ctypes  # type: ignore[import-not-found]

    class _COMWrapper(ctypes.Structure):
        """Thin wrapper that exposes methods on a raw IUnknown pointer."""

        def __init__(self, ptr):  # noqa: ANN101
            self._ptr = ptr

        def GetSession(self):  # type: ignore[no-untyped-def]
            """Get the IAudioSessionEnumerator for this manager."""
            return self._ptr.GetSession()

    try:
        return _COMWrapper(raw_ptr)
    except Exception:
        return None
