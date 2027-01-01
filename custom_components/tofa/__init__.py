"""The tofa integration."""

from homeassistant.const import CONF_URL, CONF_VERIFY_SSL, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import TofaClient
from .auth import EntryToken
from .const import DOMAIN, MANUFACTURER
from .coordinator import (
    TofaConfigEntry,
    TofaLibraryCoordinator,
    TofaMetricsCoordinator,
    TofaPlaybackCoordinator,
    TofaRuntimeData,
)
from .services import async_setup_services

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [
    Platform.BUTTON,
    Platform.MEDIA_PLAYER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.UPDATE,
]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the actions."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: TofaConfigEntry) -> bool:
    """Set up a tofa server."""
    client = TofaClient(
        async_get_clientsession(hass, verify_ssl=entry.data[CONF_VERIFY_SSL]),
        entry.data[CONF_URL],
        EntryToken(hass, entry),
    )
    library = TofaLibraryCoordinator(hass, entry, client)
    metrics = TofaMetricsCoordinator(hass, entry, client)
    playback = TofaPlaybackCoordinator(hass, entry, client, library)
    for coordinator in (library, metrics, playback):
        await coordinator.async_config_entry_first_refresh()

    server_id = entry.unique_id
    assert server_id is not None
    info = library.data.info
    # Players refer to the server's device, so it has to exist before them.
    server = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, server_id)},
        name=info.get("display_name") or "tofa",
        manufacturer=MANUFACTURER,
        model="Media server",
        sw_version=info["version"],
        configuration_url=client.url,
        entry_type=dr.DeviceEntryType.SERVICE,
    )
    entry.runtime_data = TofaRuntimeData(
        client, server_id, server.id, playback, metrics, library
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_create_background_task(hass, playback.listen(), "tofa live events")
    return True


async def async_unload_entry(hass: HomeAssistant, entry: TofaConfigEntry) -> bool:
    """Unload a tofa server."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: TofaConfigEntry, device: dr.DeviceEntry
) -> bool:
    """Allow removing a player that is not in use right now."""
    data = entry.runtime_data
    in_use = {(DOMAIN, data.server_id)} | {
        (DOMAIN, f"{data.server_id}_{device_id}")
        for device_id in data.playback.data.device_ids
    }
    return not device.identifiers & in_use
