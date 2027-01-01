"""Scan buttons for tofa libraries."""

from typing import override

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import TofaConfigEntry, TofaLibraryCoordinator
from .entity import TofaServerEntity, call

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TofaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a button for each library, also for ones created later."""
    coordinator = entry.runtime_data.library
    known: set[str] = set()

    @callback
    def add_new() -> None:
        new = set(coordinator.data.libraries) - known
        known.update(new)
        async_add_entities(TofaScanButton(entry, library_id) for library_id in new)

    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))


class TofaScanButton(TofaServerEntity[TofaLibraryCoordinator], ButtonEntity):
    """Starts a scan of one library."""

    _attr_translation_key = "scan_library"

    def __init__(self, entry: TofaConfigEntry, library_id: str) -> None:
        """Initialize the button."""
        super().__init__(entry, entry.runtime_data.library, f"{library_id}_scan")
        self._library_id = library_id
        name = self.coordinator.data.libraries[library_id]["name"]
        self._attr_translation_placeholders = {"library": name}

    @property
    @override
    def available(self) -> bool:
        return super().available and self._library_id in self.coordinator.data.libraries

    @override
    async def async_press(self) -> None:
        await call(self.coordinator.client.scan_library(self._library_id))
