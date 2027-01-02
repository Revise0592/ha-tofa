"""Diagnostics for the tofa integration."""

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_API_KEY, CONF_TOKEN, CONF_URL
from homeassistant.core import HomeAssistant

from .coordinator import POSITION_AT, TofaConfigEntry
from .gpu import recent_samples

TO_REDACT = {
    CONF_API_KEY,
    CONF_TOKEN,
    CONF_URL,
    "avatar_image_url",
    "avatar_ref",
    "client_ip",
    "display_name",
    "path",
    "paths",
    "profile_id",
    "profile_name",
    "relay_endpoint",
    "roots",
    "server_id",
    "stream_dir",
    "user_id",
    "username",
    "watcher",
    POSITION_AT,
}


def _gpu(metrics: dict[str, Any]) -> dict[str, Any]:
    """Return what the server said about its GPUs, as it said it."""
    hwaccel = metrics.get("hwaccel") or {}
    return {
        "cadence_secs": metrics.get("cadence_secs"),
        "gpu": metrics.get("gpu"),
        "gpus": metrics.get("gpus"),
        "gpu_sampling": metrics.get("gpu_sampling"),
        "active_backend": hwaccel.get("active_backend"),
        "samples": [
            {key: sample.get(key) for key in ("t", "transcodes", "gpu_util", "gpus")}
            for sample in recent_samples(metrics)
        ],
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: TofaConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    data = entry.runtime_data
    return async_redact_data(
        {
            "entry": dict(entry.data),
            "connected": data.playback.connected,
            "remote_push": data.playback.remote_push,
            "remote_refused": data.playback.remote_refused,
            "sessions": list(data.playback.data.sessions.values()),
            "remote_devices": list(data.playback.data.devices.values()),
            "info": data.library.data.info,
            "libraries": list(data.library.data.libraries.values()),
            "gpu": _gpu(data.metrics.data),
            "update_state": data.library.data.update["state"],
        },
        TO_REDACT,
    )
