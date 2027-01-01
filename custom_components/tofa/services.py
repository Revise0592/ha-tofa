"""Actions for the tofa integration."""

import probatio

from homeassistant.components.media_player import DOMAIN as MEDIA_PLAYER_DOMAIN
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv, service

from .const import ATTR_MESSAGE, DOMAIN, SERVICE_STOP_STREAM


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions."""
    service.async_register_platform_entity_service(
        hass,
        DOMAIN,
        SERVICE_STOP_STREAM,
        entity_domain=MEDIA_PLAYER_DOMAIN,
        schema={
            probatio.Optional(ATTR_MESSAGE): probatio.All(
                cv.string, probatio.Length(max=200)
            )
        },
        func="async_stop_stream",
    )
