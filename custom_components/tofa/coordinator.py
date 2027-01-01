"""Coordinators for the tofa integration."""

import asyncio
from dataclasses import dataclass, field
from datetime import timedelta
import time
from typing import Any, override

from aiohttp import WSMsgType

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    TofaAuthError,
    TofaClient,
    TofaError,
    TofaForbiddenError,
    merge,
)
from .const import (
    DOMAIN,
    HEALTHY_AFTER,
    LIBRARY_INTERVAL,
    LOGGER,
    METRICS_INTERVAL,
    PLAYBACK_INTERVAL_POLL,
    PLAYBACK_INTERVAL_PUSH,
    RECONNECT_MAX,
    RECONNECT_MIN,
)

# Local field: when the position of a session was last reported.
POSITION_AT = "_position_at"

# An app gets about 8 seconds to answer a remote command.
COMMAND_TIMEOUT = 10
MAX_RESULTS = 20
type TofaConfigEntry = ConfigEntry[TofaRuntimeData]


@dataclass
class TofaRuntimeData:
    """Everything the platforms need."""

    client: TofaClient
    server_id: str
    server_device_id: str
    playback: TofaPlaybackCoordinator
    metrics: TofaMetricsCoordinator
    library: TofaLibraryCoordinator


@dataclass
class TofaPlayback:
    """What is playing, and which apps can be controlled."""

    sessions: dict[str, dict[str, Any]] = field(default_factory=dict)
    devices: dict[str, dict[str, Any]] = field(default_factory=dict)

    def session_for(self, device_id: str) -> dict[str, Any] | None:
        """Return the newest session on a device."""
        return max(
            (s for s in self.sessions.values() if s.get("device_id") == device_id),
            key=lambda s: s.get("created_at") or s.get("timestamp") or "",
            default=None,
        )

    @property
    def device_ids(self) -> set[str]:
        """Return every device seen right now.

        Leaves out sessions known only from an event. Those have no device name yet,
        and only the session list, which follows right after, has `created_at`.
        """
        return set(self.devices) | {
            device_id
            for session in self.sessions.values()
            if (device_id := session.get("device_id")) and "created_at" in session
        }


@dataclass
class TofaLibraryData:
    """Libraries and server version."""

    info: dict[str, Any]
    libraries: dict[str, dict[str, Any]]
    update: dict[str, Any]


class TofaCoordinator[DataT](DataUpdateCoordinator[DataT]):
    """Base coordinator that translates client errors."""

    config_entry: TofaConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: TofaConfigEntry,
        client: TofaClient,
        name: str,
        interval: timedelta,
        cooldown: float = 10,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {name}",
            update_interval=interval,
            request_refresh_debouncer=Debouncer(
                hass, LOGGER, cooldown=cooldown, immediate=True
            ),
        )
        self.client = client

    async def _fetch(self) -> DataT:
        """Fetch the data."""
        raise NotImplementedError

    @override
    async def _async_update_data(self) -> DataT:
        try:
            return await self._fetch()
        except TofaAuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        except TofaError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err)},
            ) from err


class TofaMetricsCoordinator(TofaCoordinator[dict[str, Any]]):
    """Poll server health."""

    def __init__(
        self, hass: HomeAssistant, entry: TofaConfigEntry, client: TofaClient
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(hass, entry, client, "metrics", METRICS_INTERVAL)

    @override
    async def _fetch(self) -> dict[str, Any]:
        return await self.client.metrics()


class TofaLibraryCoordinator(TofaCoordinator[TofaLibraryData]):
    """Poll libraries and the server version."""

    def __init__(
        self, hass: HomeAssistant, entry: TofaConfigEntry, client: TofaClient
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(hass, entry, client, "library", LIBRARY_INTERVAL)

    @override
    async def _fetch(self) -> TofaLibraryData:
        info, libraries, update = await asyncio.gather(
            self.client.system_info(),
            self.client.libraries(),
            self.client.update_status(),
        )
        return TofaLibraryData(info, {item["id"]: item for item in libraries}, update)


class TofaPlaybackCoordinator(TofaCoordinator[TofaPlayback]):
    """Follow playback over the live events socket."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: TofaConfigEntry,
        client: TofaClient,
        library: TofaLibraryCoordinator,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass, entry, client, "playback", PLAYBACK_INTERVAL_POLL, cooldown=2
        )
        self.connected = False
        self.remote_push = False
        self.remote_refused: str | None = None
        self._subscribe_remote = True
        self._library = library
        self._fetch_lock = asyncio.Lock()
        self._replay: list[dict[str, Any]] | None = None
        # How the latest remote commands ended, and who waits to hear it.
        self._results: dict[str, dict[str, Any]] = {}
        self._waiting: dict[str, asyncio.Future[dict[str, Any]]] = {}

    async def command_result(self, command: dict[str, Any]) -> dict[str, Any]:
        """Wait until the app has answered a command, and return the outcome.

        Return the command as it is when no answer comes, or none can reach us.
        """
        command_id = command["command_id"]
        if command["state"] != "accepted" or not self.remote_push:
            return command
        # The answer can overtake the response to our request.
        if result := self._results.get(command_id):
            return result
        future = self._waiting[command_id] = self.hass.loop.create_future()
        try:
            async with asyncio.timeout(COMMAND_TIMEOUT):
                return await future
        except TimeoutError:
            return command
        finally:
            self._waiting.pop(command_id, None)

    @callback
    def _command_ended(self, command: dict[str, Any] | None) -> None:
        """Keep the outcome of a command, and tell who waits for it."""
        if not command or command["state"] == "accepted":
            return
        command_id = command["command_id"]
        self._results[command_id] = command
        while len(self._results) > MAX_RESULTS:
            del self._results[next(iter(self._results))]
        if (future := self._waiting.get(command_id)) and not future.done():
            future.set_result(command)

    @override
    async def _fetch(self) -> TofaPlayback:
        async with self._fetch_lock:
            # Events that arrive while we fetch are newer than the answer, so they
            # are applied again on top of it.
            self._replay = []
            try:
                sessions = await self.client.sessions()
                try:
                    devices = await self.client.remote_devices()
                except TofaForbiddenError:
                    devices = {}
                now = dt_util.utcnow()
                for session in sessions.values():
                    session[POSITION_AT] = (
                        dt_util.parse_datetime(session.get("last_access") or "") or now
                    )
                data = TofaPlayback(sessions, devices)
                for event in self._replay:
                    self._apply(data, event)
                return data
            finally:
                self._replay = None

    def _update_mode(self) -> None:
        """Poll quickly only while something is not pushed."""
        self.update_interval = (
            PLAYBACK_INTERVAL_PUSH
            if self.connected and self.remote_push
            else PLAYBACK_INTERVAL_POLL
        )

    async def listen(self) -> None:
        """Keep the live events socket open until cancelled."""
        delay = RECONNECT_MIN
        while True:
            started = time.monotonic()
            subscribed = False
            try:
                async with self.client.connect_events() as socket:
                    self.connected = True
                    if subscribed := self._subscribe_remote:
                        await socket.send_json({"type": "rc_subscribe_devices"})
                        await socket.send_json({"type": "rc_subscribe_all"})
                    self._update_mode()
                    # Events are not replayed, so take a snapshot after each connect.
                    # It runs in its own task so that we keep reading meanwhile.
                    self._request_snapshot()
                    async for message in socket:
                        if message.type is not WSMsgType.TEXT:
                            # An error frame, such as a missed pong: reconnect.
                            break
                        try:
                            event = message.json()
                        except ValueError:
                            continue
                        if isinstance(event, dict):
                            self._handle(event)
            except TofaAuthError:
                self.config_entry.async_start_reauth(self.hass)
                return
            except (TofaError, ConnectionError) as err:
                LOGGER.debug("Live events socket failed: %s", err)
            finally:
                lasted = time.monotonic() - started
                if self.connected:
                    if subscribed and not self.remote_push and lasted < 10:
                        # Possibly a server that hangs up on messages it does not
                        # know. Go without them rather than reconnect forever.
                        self._subscribe_remote = False
                    self.connected = self.remote_push = False
                    self._update_mode()
            if lasted > HEALTHY_AFTER:
                delay = RECONNECT_MIN
            await asyncio.sleep(delay)
            delay = min(delay * 2, RECONNECT_MAX)

    @callback
    def _request_snapshot(self) -> None:
        self.config_entry.async_create_background_task(
            self.hass, self.async_request_refresh(), f"{self.name} snapshot"
        )

    @callback
    def _handle(self, event: dict[str, Any]) -> None:
        """React to one frame."""
        match event.get("type"):
            case "EventsMissed" | "rc_devices_changed":
                self._request_snapshot()
                return
            case "ScanCompleted":
                self.config_entry.async_create_background_task(
                    self.hass,
                    self._library.async_request_refresh(),
                    f"{self._library.name} refresh",
                )
                return
            case "rc_error":
                LOGGER.debug("Remote control message refused: %s", event)
                self.remote_refused = event.get("message") or event.get("code")
                if event.get("code") in ("not_allowed", "too_many_subscriptions"):
                    self._subscribe_remote = self.remote_push = False
                    self._update_mode()
                return
            case "rc_command_result":
                self._command_ended(event.get("command"))
                return
            case "rc_snapshot" | "rc_status" if not self.remote_push:
                self.remote_push = True
                self._update_mode()

        if event.get("type") == "rc_status":
            self._command_ended(event["status"].get("last_command"))
        if self._replay is not None:
            self._replay.append(event)
        # No async_set_updated_data here: it restarts the poll timer, and frequent
        # progress events would then keep the next poll from ever running.
        if self.data is not None and self._apply(self.data, event):
            self.async_update_listeners()

        if event.get("type") == "StreamStarted":
            # The event has no device name or duration, the session list does.
            self._request_snapshot()

    @staticmethod
    def _apply(data: TofaPlayback, event: dict[str, Any]) -> bool:
        """Apply an event, and return whether it changed anything."""
        match event:
            case {
                "type": "StreamStarted" | "StreamUpdated" | "StreamProgress" as kind,
                "session_id": session_id,
            }:
                session = data.sessions.setdefault(session_id, {})
                merge(session, event)
                if kind != "StreamUpdated":
                    session[POSITION_AT] = dt_util.utcnow()
                if kind == "StreamProgress" and event.get("position_ms") is None:
                    # Servers before API 187 only send ticks.
                    session["position_ms"] = event.get("position_ticks", 0) // 10_000
            case {"type": "StreamStopped", "session_id": session_id}:
                return data.sessions.pop(session_id, None) is not None
            case {"type": "rc_snapshot", "devices": devices}:
                data.devices = {item["device"]["device_id"]: item for item in devices}
            case {"type": "rc_status", "device_id": device_id, "status": status}:
                data.devices[device_id] = status
            case {"type": "rc_device_offline", "device_id": device_id}:
                if (known := data.devices.get(device_id)) is None:
                    return False
                data.devices[device_id] = {
                    **known,
                    "device": {
                        **known["device"],
                        "available": False,
                        "controllable": False,
                    },
                    "player": None,
                }
            case _:
                return False
        return True
