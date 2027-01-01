"""Media players for tofa apps."""

from datetime import datetime
from typing import Any, override

from homeassistant.components.media_player import (
    ATTR_MEDIA_EXTRA,
    BrowseError,
    BrowseMedia,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
    SearchError,
    SearchMedia,
    SearchMediaQuery,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import browse
from .api import TofaError
from .const import DOMAIN, LOGGER, MANUFACTURER, TICKS_PER_SECOND
from .coordinator import POSITION_AT, TofaConfigEntry, TofaPlaybackCoordinator
from .entity import call

PARALLEL_UPDATES = 0

ACTION_FEATURES = {
    "play": MediaPlayerEntityFeature.PLAY,
    "pause": MediaPlayerEntityFeature.PAUSE,
    "stop": MediaPlayerEntityFeature.STOP,
    "seek": MediaPlayerEntityFeature.SEEK,
    "next_episode": MediaPlayerEntityFeature.NEXT_TRACK,
    "previous_episode": MediaPlayerEntityFeature.PREVIOUS_TRACK,
    "set_volume": MediaPlayerEntityFeature.VOLUME_SET,
    "play_item": (
        MediaPlayerEntityFeature.PLAY_MEDIA
        | MediaPlayerEntityFeature.BROWSE_MEDIA
        | MediaPlayerEntityFeature.SEARCH_MEDIA
    ),
    "tune_channel": MediaPlayerEntityFeature.PLAY_MEDIA,
}
# These start something, so they do not depend on what is playing now.
START_ACTIONS = {"play_item", "tune_channel"}

# Posters in the media browser are small.
BROWSE_IMAGE_WIDTH = 300

REMOTE_STATES = {
    "playing": MediaPlayerState.PLAYING,
    "paused": MediaPlayerState.PAUSED,
    "loading": MediaPlayerState.BUFFERING,
    "buffering": MediaPlayerState.BUFFERING,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TofaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a player for each device, now and when it first appears."""
    coordinator = entry.runtime_data.playback
    prefix = f"{entry.runtime_data.server_id}_"
    known: set[str] = set()

    @callback
    def add(device_ids: set[str]) -> None:
        new = device_ids - known
        known.update(new)
        async_add_entities(TofaPlayer(entry, device_id) for device_id in new)

    @callback
    def add_new() -> None:
        # Forget players the user removed, so they return when used again.
        registry = er.async_get(hass)
        for device_id in known - coordinator.data.device_ids:
            if not registry.async_get_entity_id(
                "media_player", DOMAIN, f"{prefix}{device_id}"
            ):
                known.discard(device_id)
        add(coordinator.data.device_ids)

    # A device that only streams is unknown to the server while it is off. Bring back
    # the ones we saw before, so automations keep their entities after a restart.
    add(
        coordinator.data.device_ids
        | {
            item.unique_id.removeprefix(prefix)
            for item in er.async_entries_for_config_entry(
                er.async_get(hass), entry.entry_id
            )
            if item.domain == "media_player"
        }
    )
    entry.async_on_unload(coordinator.async_add_listener(add_new))


class TofaPlayer(CoordinatorEntity[TofaPlaybackCoordinator], MediaPlayerEntity):
    """A device that runs a tofa app.

    Two sources describe it. Apps that accept remote control report their player.
    Every app that streams, of any user, also has a playback session.
    """

    _attr_has_entity_name = True
    _attr_name = None

    def __init__(self, entry: TofaConfigEntry, device_id: str) -> None:
        """Initialize the player."""
        super().__init__(entry.runtime_data.playback)
        self._client = entry.runtime_data.client
        self._device_id = device_id
        unique_id = f"{entry.runtime_data.server_id}_{device_id}"
        self._attr_unique_id = unique_id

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

    @callback
    @override
    def _handle_coordinator_update(self) -> None:
        """Follow the name tofa gives the device, which can arrive later."""
        name = (self._remote or {}).get("device", {}).get("name")
        if name and (device := self.device_entry) and device.name != name:
            dr.async_get(self.hass).async_update_device(device.id, name=name)
        super()._handle_coordinator_update()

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

    @property
    @override
    def state(self) -> MediaPlayerState:
        if player := self._player:
            return REMOTE_STATES[player["state"]]
        if session := self._session:
            if session.get("is_paused"):
                return MediaPlayerState.PAUSED
            return MediaPlayerState.PLAYING
        if (remote := self._remote) and remote["device"]["available"]:
            return MediaPlayerState.IDLE
        return MediaPlayerState.OFF

    @property
    @override
    def supported_features(self) -> MediaPlayerEntityFeature:
        features = MediaPlayerEntityFeature(0)
        for action in self._actions:
            features |= ACTION_FEATURES.get(action, MediaPlayerEntityFeature(0))
        if session := self._session:
            features |= MediaPlayerEntityFeature.STOP
            if session.get("can_pause"):
                features |= (
                    MediaPlayerEntityFeature.PLAY | MediaPlayerEntityFeature.PAUSE
                )
        return features

    @property
    def _live(self) -> dict[str, Any]:
        return (self._player or {}).get("live") or {}

    @property
    @override
    def media_content_id(self) -> str | None:
        player, session = self._player or {}, self._session or {}
        return (
            self._live.get("channel_id")
            or player.get("episode_id")
            or player.get("media_id")
            or session.get("media_id")
        )

    @property
    @override
    def media_content_type(self) -> MediaType | None:
        if self._live or (self._session or {}).get("live_channel_id"):
            return MediaType.CHANNEL
        if (self._player or {}).get("episode_id"):
            return MediaType.EPISODE
        return MediaType.VIDEO if self.media_content_id else None

    @property
    @override
    def media_title(self) -> str | None:
        if title := self._live.get("programme_title"):
            return title
        player, session = self._player or {}, self._session or {}
        # For an episode the app reports the show and "S2 E2". The session has the full
        # title, but can still be about the previous episode.
        if player.get("title") and (
            not session.get("media_title")
            or player.get("media_file_id") != session.get("media_file_id")
        ):
            return " - ".join(
                part for part in (player["title"], player.get("subtitle")) if part
            )
        return session.get("media_title")

    @property
    @override
    def media_channel(self) -> str | None:
        return self._live.get("channel_name")

    @property
    @override
    def media_duration(self) -> int | None:
        if ticks := (self._player or {}).get("duration_ticks"):
            return ticks // TICKS_PER_SECOND
        if milliseconds := (self._session or {}).get("duration_ms"):
            return milliseconds // 1000
        return None

    @property
    @override
    def media_position(self) -> int | None:
        if self._live:
            return None
        if (ticks := (self._player or {}).get("position_ticks")) is not None:
            return ticks // TICKS_PER_SECOND
        if (milliseconds := (self._session or {}).get("position_ms")) is not None:
            return milliseconds // 1000
        return None

    @property
    @override
    def media_position_updated_at(self) -> datetime | None:
        if self.media_position is None:
            return None
        if (self._player or {}).get("position_ticks") is not None:
            return dt_util.parse_datetime((self._remote or {}).get("sampled_at") or "")
        return (self._session or {}).get(POSITION_AT)

    @property
    @override
    def volume_level(self) -> float | None:
        return (self._player or {}).get("volume")

    @property
    @override
    def app_name(self) -> str | None:
        return (self._session or {}).get("client_name")

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if not (session := self._session):
            return None
        return {
            "user": session.get("username"),
            "profile": session.get("profile_name"),
            "play_method": session.get("play_method"),
            "resolution": session.get("resolution"),
        }

    @property
    def _poster_id(self) -> str | None:
        """Return the title to show the poster of. An episode has its show's."""
        if self._live:
            return None
        return (self._player or {}).get("media_id") or (self._session or {}).get(
            "media_id"
        )

    @property
    @override
    def media_image_hash(self) -> str | None:
        return self._poster_id

    @override
    async def async_get_media_image(self) -> tuple[bytes | None, str | None]:
        if (media_id := self._poster_id) is None:
            return None, None
        try:
            return await self._client.poster(media_id) or (None, None)
        except TofaError as err:
            LOGGER.debug("Could not load a poster: %s", err)
            return None, None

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

    @override
    async def async_media_play(self) -> None:
        await self._command("play")

    @override
    async def async_media_pause(self) -> None:
        await self._command("pause")

    @override
    async def async_media_stop(self) -> None:
        await self._command("stop")

    @override
    async def async_media_next_track(self) -> None:
        await self._command("next_episode")

    @override
    async def async_media_previous_track(self) -> None:
        await self._command("previous_episode")

    @override
    async def async_media_seek(self, position: float) -> None:
        await self._command("seek", position_ticks=int(position * TICKS_PER_SECOND))

    @override
    async def async_set_volume_level(self, volume: float) -> None:
        await self._command("set_volume", volume=volume)

    @override
    async def async_play_media(
        self, media_type: MediaType | str, media_id: str, **kwargs: Any
    ) -> None:
        """Play a title by its tofa id.

        For an episode, `media_id` is `show/episode`, or the show when
        `extra.episode_id` has the episode. A show or season plays its next episode.
        """
        if media_type == MediaType.CHANNEL:
            await self._command("tune_channel", channel_id=media_id)
            return
        if media_type not in (
            MediaType.VIDEO,
            MediaType.MOVIE,
            MediaType.TVSHOW,
            MediaType.SEASON,
            MediaType.EPISODE,
            browse.RESUME,
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="unsupported_media",
                translation_placeholders={"media_type": str(media_type)},
            )
        extra = kwargs.get(ATTR_MEDIA_EXTRA) or {}
        payload = {
            key: extra[key] for key in ("episode_id", "media_file_id") if key in extra
        }
        if not payload:
            try:
                found = await call(browse.resolve(self._client, media_type, media_id))
            except BrowseError as err:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="media_not_found",
                    translation_placeholders={"media_id": media_id},
                ) from err
            if found:
                await self._command("play_item", **found)
                return
        await self._command("play_item", media_id=media_id, **payload)

    @override
    async def async_browse_media(
        self,
        media_content_type: MediaType | str | None = None,
        media_content_id: str | None = None,
    ) -> BrowseMedia:
        """List libraries, titles, seasons and episodes."""
        try:
            return await browse.browse(
                self._client,
                self.get_browse_image_url,
                media_content_type,
                media_content_id or "",
            )
        except TofaError as err:
            raise BrowseError(f"Could not read the tofa library: {err}") from err

    @override
    async def async_search_media(self, query: SearchMediaQuery) -> SearchMedia:
        """Search for films and shows."""
        try:
            return await browse.search(self._client, self.get_browse_image_url, query)
        except (TofaError, BrowseError) as err:
            raise SearchError(f"Could not search the tofa library: {err}") from err

    @override
    async def async_get_browse_image(
        self,
        media_content_type: str,
        media_content_id: str,
        media_image_id: str | None = None,
    ) -> tuple[bytes | None, str | None]:
        """Return a picture for the media browser, or else the title's poster."""
        try:
            (media_id,) = browse.split_id(media_content_id)
        except (BrowseError, ValueError) as err:
            LOGGER.debug("Could not load a picture: %s", err)
            return None, None
        try:
            if media_image_id and (
                picture := await self._client.picture(
                    media_image_id, BROWSE_IMAGE_WIDTH
                )
            ):
                return picture
        except TofaError as err:
            LOGGER.debug("Could not load a picture: %s", err)
        try:
            return await self._client.poster(media_id, BROWSE_IMAGE_WIDTH) or (
                None,
                None,
            )
        except TofaError as err:
            LOGGER.debug("Could not load a poster: %s", err)
            return None, None

    async def async_stop_stream(self, message: str | None = None) -> None:
        """End the stream on the server, with a note for the viewer."""
        if not (session := self._session):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="no_stream",
                translation_placeholders={"name": self._display_name},
            )
        await call(self._client.stop_session(session["session_id"], message))
