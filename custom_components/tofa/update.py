"""Update entity for the tofa server."""

from typing import override

from homeassistant.components.update import (
    UpdateDeviceClass,
    UpdateEntity,
    UpdateEntityFeature,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import TofaConfigEntry, TofaLibraryCoordinator
from .entity import TofaServerEntity

PARALLEL_UPDATES = 0

# In the other states `version` is not known to be newer.
NEWER_STATES = {"update_available", "downloading", "ready_to_apply", "applying"}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TofaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the update entity."""
    async_add_entities([TofaUpdate(entry, entry.runtime_data.library, "update")])


class TofaUpdate(TofaServerEntity[TofaLibraryCoordinator], UpdateEntity):
    """Shows whether the server is up to date. The API cannot install updates."""

    _attr_device_class = UpdateDeviceClass.FIRMWARE
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_supported_features = UpdateEntityFeature.RELEASE_NOTES
    _attr_title = "tofa server"

    @property
    @override
    def installed_version(self) -> str:
        return self.coordinator.data.info["version"]

    @property
    @override
    def latest_version(self) -> str:
        update = self.coordinator.data.update
        if update["state"] in NEWER_STATES and update.get("version"):
            return update["version"]
        return self.installed_version

    @override
    async def async_release_notes(self) -> str | None:
        return self.coordinator.data.update.get("release_notes")
