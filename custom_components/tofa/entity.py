"""Shared entity code for the tofa integration."""

from collections.abc import Callable, Coroutine
from typing import Any

from homeassistant.components.media_player import MediaPlayerState
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import TofaError, TofaForbiddenError
from .const import DOMAIN, MANUFACTURER
from .coordinator import TofaConfigEntry, TofaCoordinator, TofaPlaybackCoordinator

REMOTE_STATES = {
    "playing": MediaPlayerState.PLAYING,
    "paused": MediaPlayerState.PAUSED,
    "loading": MediaPlayerState.BUFFERING,
    "buffering": MediaPlayerState.BUFFERING,
}
# These start something, so they do not depend on what is playing now.
START_ACTIONS = {"play_item", "tune_channel"}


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


def follow_devices(
    entry: TofaConfigEntry,
    domain: str,
    suffix: str,
    current: Callable[[], set[str]],
    add: Callable[[set[str]], None],
) -> None:
    """Add entities for the devices there are, and for new ones when they appear.

    Devices that had an entity before come back too, so automations keep them.
    """
    hass = entry.runtime_data.playback.hass
    registry = er.async_get(hass)
    prefix = f"{entry.runtime_data.server_id}_"
    known = {
        item.unique_id.removeprefix(prefix).removesuffix(suffix)
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
        if item.domain == domain and item.unique_id.endswith(suffix)
    } | current()
    add(known)

    @callback
    def add_new() -> None:
        devices = current()
        # Forget entities the user removed, so they return when used again.
        for device_id in known - devices:
            if not registry.async_get_entity_id(
                domain, DOMAIN, f"{prefix}{device_id}{suffix}"
            ):
                known.discard(device_id)
        if new := devices - known:
            known.update(new)
            add(new)

    entry.async_on_unload(entry.runtime_data.playback.async_add_listener(add_new))


class TofaDeviceEntity(CoordinatorEntity[TofaPlaybackCoordinator]):
    """An entity of a device that runs a tofa app."""

    _attr_has_entity_name = True

    def __init__(
        self, entry: TofaConfigEntry, device_id: str, suffix: str = ""
    ) -> None:
        """Initialize the entity."""
        super().__init__(entry.runtime_data.playback)
        self._client = entry.runtime_data.client
        self._device_id = device_id
        unique_id = f"{entry.runtime_data.server_id}_{device_id}"
        self._attr_unique_id = f"{unique_id}{suffix}"

        remote = (self._remote or {}).get("device", {})
        session = self._session or {}
        device = dr.async_get(self.coordinator.hass).async_get_device_by_identifier(
            (DOMAIN, unique_id), entry.entry_id
        )
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, unique_id)},
            manufacturer=MANUFACTURER,
            name=(
                remote.get("name")
                # A session may name the device differently, so keep the known name.
                or (device.name if device else None)
                or session.get("device_name")
                # Not the model: for browsers it has a version, which goes out of date.
                or session.get("client_name")
                or session.get("device_model")
                or "tofa player"
            ),
            model=(
                session.get("device_model")
                or remote.get("platform")
                or session.get("platform")
                or (device.model if device else None)
            ),
            via_device_id=entry.runtime_data.server_device_id,
        )

    @property
    def _remote(self) -> dict[str, Any] | None:
        """Return the remote-control status."""
        return self.coordinator.data.devices.get(self._device_id)

    @property
    def _session(self) -> dict[str, Any] | None:
        """Return the playback session."""
        return self.coordinator.data.session_for(self._device_id)

    @property
    def _player(self) -> dict[str, Any] | None:
        """Return what the app reports, while it has something open."""
        if (remote := self._remote) and remote["device"]["available"]:
            player = remote.get("player")
            if player and player["state"] in REMOTE_STATES:
                return player
        return None

    @property
    def _actions(self) -> set[str]:
        """Return the remote-control actions that work right now."""
        remote = self._remote
        if not remote or not remote["device"]["controllable"]:
            return set()
        actions = set(remote["device"]["commands"])
        player = self._player
        if player is None:
            return actions & START_ACTIONS
        if supported := player.get("supported_actions"):
            return set(supported) | (actions & START_ACTIONS)
        return actions

    async def _command(self, action: str, **payload: Any) -> None:
        """Send a command to the app, or to its session when that is all we have."""
        session = self._session
        if action in self._actions:
            result = await call(
                self._client.remote_command(self._device_id, action, **payload)
            )
        elif session and action == "stop":
            await call(self._client.stop_session(session["session_id"]))
            return
        elif session and session.get("can_pause") and action in ("play", "pause"):
            result = await call(
                self._client.session_command(
                    session["session_id"], "resume" if action == "play" else "pause"
                )
            )
        else:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="not_controllable",
                translation_placeholders={"name": self._display_name},
            )
        # "accepted" means the app has not answered yet.
        result = await self.coordinator.command_result(result)
        if result["state"] in ("failed", "expired"):
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={
                    "error": result.get("message")
                    or result.get("error_code")
                    or result["state"]
                },
            )

    @property
    def _display_name(self) -> str:
        device = self.device_entry
        return (device and (device.name_by_user or device.name)) or "tofa player"
