"""Audio device enumeration via pycaw / Windows Core Audio API.

Discovers all active render (output) endpoints and their properties.
All COM calls run in the main tkinter thread which is already CoInitialize'd.
"""

from __future__ import annotations

import logging
import warnings
from dataclasses import dataclass, field

warnings.filterwarnings("ignore", category=DeprecationWarning)
warnings.filterwarnings("ignore", message="Exception.*", category=UserWarning)
# Suppress COM errors from virtual/dummy devices during enumeration.
warnings.filterwarnings("ignore", message="COMError attempting to get property", category=UserWarning)

try:
    from pycaw.pycaw import (
        AudioUtilities,
        IAudioEndpointVolume,
        DEVICE_STATE,
        AudioDeviceState,
    )
except ImportError:
    AudioUtilities = None  # type: ignore
    IAudioEndpointVolume = None  # type: ignore
    DEVICE_STATE = None  # type: ignore
    AudioDeviceState = None  # type: ignore

# Bitmask for devices that are actually connected and usable.
# A device is "active" if it has the ACTIVE flag set.
_DEVICE_ACTIVE_MASK = DEVICE_STATE.ACTIVE.value if DEVICE_STATE else None

# Disabled bit – if set, the device was explicitly disabled by user/admin.
_DEVICE_DISABLED_MASK = DEVICE_STATE.DISABLED.value if DEVICE_STATE else None

# Unpresent/unplugged bits – if both are clear, device has no hardware presence.
_DEVICE_UNPRESENTE_MASK = (DEVICE_STATE.NOTPRESENT.value | DEVICE_STATE.UNPLUGGED.value) if DEVICE_STATE else None

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AudioDevice:
    """A single output audio endpoint device."""
    device_id: str
    friendly_name: str
    is_default: bool = False
    volume_range_db: tuple[float, float] | None = None


# ── IMMDevice COM interface for querying device state ──────────────────

try:
    import comtypes

    class IMMDevice(comtypes.IUnknown):  # type: ignore[name-defined]
        """Windows Core Audio IMMDevice interface.

       IID: {D666063F-1587-4E43-81F1-B948E807366F}
        Methods: QueryInterface, AddRef, Release, GetId, GetState
        """
        _iid_ = comtypes.GUID("{D666063F-1587-4E43-81F1-B948E807366F}")  # type: ignore[attr-defined]

    _HAS_IMMDEVICE = True
except ImportError:
    _HAS_IMMDEVICE = False
    IMMDevice = None  # type: ignore[misc, assignment]


def _is_render_device(device_id: str) -> bool:
    """Check if a device ID represents a render (output) endpoint.

    Render endpoints on Windows have IDs matching {0.0.0.PID}.{GUID}.
    Capture endpoints use {0.0.1.PID}.{GUID} (third segment = 1).
    We filter by the third segment being '0'.
    """
    if not device_id or not device_id.startswith("{"):
        return False
    # Parse {A.B.C.D}.{GUID} → check B == '0' and C == '0'
    inner = device_id[1:]  # Remove leading '{'
    parts = inner.split(".")  # ['0', '0', '0', 'PID'] + possibly more
    if len(parts) < 3:
        return False
    return parts[1] == "0" and parts[2] == "0"


def get_active_output_devices() -> list[AudioDevice]:
    """Enumerate all active render (output) endpoints.

    Returns a list of AudioDevice objects sorted by friendly name.
    Empty list means no audio devices or pycaw not installed.
    """
    if AudioUtilities is None:
        logger.warning("pycaw not available — no device enumeration")
        return []

    try:
        all_devices = AudioUtilities.GetAllDevices()
    except Exception as exc:
        logger.error("Failed to enumerate devices: %s", exc)
        return []

    # Determine which device is the system-wide default by checking EndpointVolume
    default_id = _get_default_device_id(all_devices)

    results: list[AudioDevice] = []
    for dev in all_devices:
        try:
            friendly_name = dev.FriendlyName or f"Audio Device ({dev.id[:8]})"  # type: ignore[attr-defined]
            dev_id = dev.id  # type: ignore[attr-defined]

            if not _is_render_device(dev_id):
                continue

            # Only show devices that are actually connected / active.
            # Skip disabled devices (manually disabled in Windows Sound settings)
            # and devices that aren't plugged in or started.
            device_state = _get_device_state(dev)
            if device_state is not None:
                if _DEVICE_DISABLED_MASK and (device_state & _DEVICE_DISABLED_MASK):
                    logger.debug("Skipping disabled device: %s", friendly_name)
                    continue
                # pycaw's State property doesn't reliably expose IMMDevice::GetState()
                # — it often returns 0 for all devices regardless of actual state.
                # On Windows DEVICE_STATE, value 0 means "none of the bits set" which =
                # active and ready. Only exclude if we get a concrete non-zero state
                # that is disabled, unplugged, or not-present.
                if device_state != 0:
                    if _DEVICE_ACTIVE_MASK and not (device_state & _DEVICE_ACTIVE_MASK):
                        logger.debug("Skipping inactive device: %s", friendly_name)
                        continue
                    if (_DEVICE_UNPRESENTE_MASK
                            and device_state == (_DEVICE_UNPRESENTE_MASK)):
                        logger.debug("Skipping unplugged/not-present device: %s", friendly_name)
                        continue

            is_default = (dev_id == default_id) if default_id else False
            vol_range = _get_volume_range(dev)

            results.append(AudioDevice(
                device_id=dev_id,
                friendly_name=friendly_name,
                is_default=is_default,
                volume_range_db=vol_range,
            ))
        except Exception as exc:
            # Device may have been unplugged during enumeration
            logger.debug("Skipping inaccessible device: %s", exc)

    return sorted(results, key=lambda d: d.friendly_name.lower())


def _get_default_device_id(all_devices) -> str | None:  # noqa: ANN001
    """Get the system-wide default render device ID.

    Checks each device's EndpointVolume to find one marked as default.
    Falls back to the first render device if no specific default is found.
    """
    try:
        # Try getting the default endpoint via pycaw helper
        from pycaw.pycaw import AudioUtilities as AU, EDataFlow
        dev = AU.GetDefaultAudioEndpoint(  # type: ignore[attr-defined]
            data_flow=EDataFlow.eRender.value,
            role=0,  # eConsole = default communication role
        )
        return dev.id if dev else None  # type: ignore[attr-defined]
    except Exception:
        pass

    # Fallback: first render device with a valid EndpointVolume
    for dev in all_devices:
        try:
            if not _is_render_device(dev.id):  # type: ignore[attr-defined]
                continue
            ev = dev.EndpointVolume  # type: ignore[attr-defined]
            if ev is not None:
                return dev.id  # type: ignore[attr-defined]
        except Exception:
            pass

    return None


def _get_volume_range(dev) -> tuple[float, float] | None:  # noqa: ANN001
    """Get the min/max volume range in dB for a device.

    Silently ignores COM errors from virtual/dummy devices that don't
    expose endpoint volume properties (common for display audio, etc.).
    """
    try:
        ev = dev.EndpointVolume  # type: ignore[attr-defined]
        if ev is None:
            return None
        min_db, max_db = ev.GetVolumeRange()  # type: ignore[union-attr]
        return (float(min_db), float(max_db))
    except Exception:
        return None


def _get_device_state(dev) -> int | None:  # noqa: ANN001
    """Get the device state flags via IMMDevice::GetState().

    Returns an integer bitmask of DEVICE_STATE values, or None if the API
    is unavailable (older pycaw version).
    """
    # Try QueryInterface with IMMDevice IID (requires comtypes + proper PyCoMInit).
    try:
        import comtypes

        if _HAS_IMMDEVICE and IMMDevice is not None:  # type: ignore[comparison-overlap]
            dev_ptr = getattr(dev, "_", None)  # raw COM pointer from pycaw's wrapper
            if dev_ptr is not None:
                iface_ptr = dev_ptr.QueryInterface(comtypes.IID(IMMDevice))  # type: ignore[arg-type]
                if iface_ptr is not None:
                    return iface_ptr.GetState()
    except Exception:
        pass

    # pycaw >=0.2.18 exposes .state as an AudioDeviceState enum (IntEnum).
    # Use the correct lowercase attribute name and compare via bitmask.
    if AudioDeviceState is not None:
        try:
            raw_state = getattr(dev, "state", None)  # type: ignore[attr-defined]
            if raw_state is not None and isinstance(raw_state, AudioDeviceState):
                return int(raw_state.value)
        except Exception:
            pass

    # Older pycaw / fallback: try the State property directly (if pycaw
    # proxies it through the COM interface).
    try:
        return int(getattr(dev, "State", None))  # type: ignore[attr-defined]
    except Exception:
        pass

    return None
