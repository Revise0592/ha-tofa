"""Shared entity code for the tofa integration."""

from collections.abc import Coroutine
from typing import Any

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import TofaError, TofaForbiddenError
from .const import DOMAIN
from .coordinator import TofaConfigEntry, TofaCoordinator


class TofaServerEntity[CoordinatorT: TofaCoordinator[Any]](
    CoordinatorEntity[CoordinatorT]
):
    """An entity that belongs to the server's device."""

    _attr_has_entity_name = True

    def __init__(
        self, entry: TofaConfigEntry, coordinator: CoordinatorT, key: str
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        server_id = entry.runtime_data.server_id
        self._attr_unique_id = f"{server_id}_{key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, server_id)})


async def call[T](request: Coroutine[Any, Any, T]) -> T:
    """Run a request for a user action and translate its errors."""
    try:
        return await request
    except TofaForbiddenError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="key_not_allowed"
        ) from err
    except TofaError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="request_failed",
            translation_placeholders={"error": str(err)},
        ) from err
