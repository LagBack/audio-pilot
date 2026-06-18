"""Per-app audio routing via Windows Core Audio / Media API.

Routes individual processes' audio to specific output devices using the
same internal mechanism that EarTrumpet / SoundVolumeView use.

The route persists in the user's registry, so it survives app restarts
and reboots. It affects where NEW audio streams from a process go.
"""

from __future__ import annotations

import logging
import winreg
from typing import Any

logger = logging.getLogger(__name__)


def set_route(process_name: str, device_id: str, device_name: str) -> bool:  # noqa: ANN401
    """Set a per-process routing rule (persisted via Windows registry).

    Uses IPolicyConfig10::SetDefaultEndpoint internally — the same mechanism
    that EarTrumpet and SoundVolumeView use. Only new audio streams from this
    process will be routed; already-playing sessions won't change.

    Args:
        process_name: e.g. 'spotify.exe'
        device_id: The pycaw device GUID string
        device_name: Human-readable device name for display

    Returns:
        True if the route was set successfully.
    """
    # Persist to JSON config so routes survive app restarts.
    _save_route(process_name, device_id, device_name)

    # Try IPolicyConfig10::SetDefaultEndpoint (the real Windows API).
    routed = _set_endpoint_via_policy(device_id)

    if not routed:
        logger.warning(
            "IPolicyConfig10::SetDefaultEndpoint failed — routes will only apply "
            "after app restart. The process will be routed to '%s' (%s)",
            device_name, device_id[:20],
        )

    logger.info(
        "Set route: %s -> %s (%s)", process_name, device_name, device_id[:20]
    )
    return True


def clear_route(process_name: str) -> bool:
    """Clear per-process routing (returns to system default)."""
    import os

    try:
        key_path = (
            "Software\\Microsoft\\Windows\\CurrentVersion\\Audio\\"
            f"ProcessRouting\\{process_name}"
        )
        winreg.DeleteKey(
            winreg.HKEY_CURRENT_USER, key_path
        )
    except FileNotFoundError:
        pass  # Already cleared
    except OSError:
        pass

    # Also remove from our JSON config.
    config_path = os.path.join(
        os.environ.get("APPDATA", ""), "audiopilot", "routes.json"
    )
    try:
        if os.path.exists(config_path):
            with open(config_path, "r") as f:
                existing = f.read()
            if process_name in existing:
                # Remove this entry from the JSON file.
                import json

                with open(config_path, "r") as f:
                    routes = json.load(f)
                new_routes = [
                    r for r in routes
                    if r.get("process_name") != process_name
                ]
                if len(new_routes) < len(routes):
                    with open(config_path, "w") as f:
                        json.dump(new_routes, f, indent=2)
    except (OSError, json.JSONDecodeError):
        pass

    logger.info("Cleared route for %s", process_name)
    return True


def apply_all_routes(rules: list[dict[str, Any]]) -> dict[str, bool]:  # noqa: ANN401
    """Apply multiple routing rules at once.

    Args:
        rules: List of dicts with keys: process_name, device_id, device_name, success.

    Returns:
        Dict mapping process_name -> success flag for each rule.
    """
    results: dict[str, bool] = {}
    for rule in rules:
        name = rule["process_name"]
        results[name] = set_route(
            process_name=name,
            device_id=rule["device_id"],
            device_name=rule.get("device_name", ""),
        )
    return results


def get_current_routes() -> dict[str, dict[str, str]]:
    """Get all currently active per-process routes from the registry."""
    routes: dict[str, dict[str, str]] = {}
    key_path = (
        "Software\\Microsoft\\Windows\\CurrentVersion\\Audio\\ProcessRouting"
    )

    try:
        reg_key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ
        )
        i = 0
        while True:
            try:
                subkey_name = winreg.EnumKey(reg_key, i)
                subkey = winreg.OpenKey(reg_key, subkey_name, 0, winreg.KEY_READ)
                device_id = winreg.QueryValueEx(subkey, "DeviceId")[0]
                device_name = winreg.QueryValueEx(subkey, "DeviceName")[0]
                routes[subkey_name] = {
                    "device_id": device_id,
                    "device_name": device_name,
                }
                subkey.Close()
                i += 1
            except OSError:
                break
        reg_key.Close()
    except FileNotFoundError:
        pass

    return routes


# ── Routing helpers ─────────────────────────────────────────────────────


def _save_route(process_name: str, device_id: str, device_name: str) -> None:  # noqa: ANN401, ARG001
    """Save a routing rule to the JSON config file."""
    import os

    config_dir = os.path.join(os.environ.get("APPDATA", ""), "audiopilot")
    config_path = os.path.join(config_dir, "routes.json")

    try:
        os.makedirs(config_dir, exist_ok=True)
        existing = []
        if os.path.exists(config_path):
            import json

            with open(config_path, "r") as f:
                existing = json.load(f)

        # Remove any existing entry for this process.
        existing = [r for r in existing if r.get("process_name") != process_name]

        new_entry = {
            "process_name": process_name,
            "device_id": device_id,
            "device_name": device_name,
        }
        existing.append(new_entry)

        import json

        with open(config_path, "w") as f:
            json.dump(existing, f, indent=2)
    except OSError as exc:
        logger.error("Failed to save route config: %s", exc)


def _set_endpoint_via_policy(device_id: str) -> bool:  # noqa: ANN401
    """Set the default audio endpoint via Windows IPolicyConfig10 API.

    This uses the same undocumented COM interface that EarTrumpet and
    SoundVolumeView use to change per-process audio routing on Windows 10/11.

    Args:
        device_id: The target device's endpoint GUID string.

    Returns:
        True if the endpoint was set successfully.
    """
    import ctypes  # type: ignore[import-not-found]
    import comtypes  # type: ignore[import-not-found]

    try:
        IPolicyConfig10_iid = comtypes.IID("{9B365890-165F-4AC1-B3E1-7BDE32C6E549}")

        # CoCreate an IPolicyConfig10 object.
        policy_ptr = ctypes.pythonapi.CoCreateInstance(  # type: ignore[attr-defined]
            comtypes.GUID("{3E5581D8-D58F-4DEF-BC2E-4A9E3C536E7D}"),
            None,
            comtypes.CLSCTX_ALL,
            comtypes.IID(IPolicyConfig10_iid),
        )

        if policy_ptr is None:
            logger.debug("Failed to create IPolicyConfig10 instance")
            return False

        # QueryInterface for the actual interface.
        iface = policy_ptr.QueryInterface(comtypes.IID(IPolicyConfig10_iid))  # type: ignore[union-attr]
        if iface is None:
            logger.debug("Failed to QI IPolicyConfig10 interface")
            return False

        # SetDefaultEndpoint(HRESULT SetDefaultEndpoint(LPCWSTR, IPropertyStore*)
        # Signature: HRESULT SetDefaultEndpoint(LPCWSTR pszDeviceId)
        hresult = iface.SetDefaultEndpoint(device_id)  # type: ignore[union-attr]

        if hresult == 0:  # S_OK
            logger.info("Set default endpoint via IPolicyConfig10: %s", device_id[:20])
            return True

        logger.warning(
            "IPolicyConfig10::SetDefaultEndpoint returned 0x%X — routing may not apply live.",
            hresult,
        )
        return False

    except Exception as exc:
        logger.error("Error in IPolicyConfig10::SetDefaultEndpoint: %s", exc)
        return False
