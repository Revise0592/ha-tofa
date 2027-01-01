"""Sign in with a tofa account, and keep that sign-in alive.

Uses the device flow from https://docs.tofa.tv/use-the-api.html.
"""

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
import time
from typing import Any

import aiohttp
from yarl import URL

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ACCESS_TOKEN, CONF_API_KEY, CONF_TOKEN
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import TofaAuthError, TofaConnectionError, TofaError
from .const import (
    CONF_CONNECT_URL,
    CONF_EXPIRES_AT,
    CONF_REFRESH_TOKEN,
    LOGGER,
    TOKEN_REFRESH_BEFORE,
    TOKEN_RETRY_AFTER,
)

GRANT_TYPE = "urn:ietf:params:oauth:grant-type:device_code"
TIMEOUT = aiohttp.ClientTimeout(total=20)
# The server names its sign-in service. Never send tokens there unencrypted.
CONNECT_SCHEMES = ("https",)


@dataclass(frozen=True)
class DeviceCode:
    """A pairing that waits for the user's approval."""

    device_code: str
    user_code: str
    url: str
    expires_in: int
    interval: int


class TofaConnect:
    """Talk to tofa's sign-in service."""

    def __init__(
        self, session: aiohttp.ClientSession, connect_url: str, server_id: str
    ) -> None:
        """Initialize for the server that the tokens will be scoped to."""
        self._base = URL(connect_url)
        if self._base.scheme not in CONNECT_SCHEMES:
            raise TofaError("The sign-in service does not use HTTPS")
        self._session = session
        self._server_id = server_id

    async def _post(self, *path: str, **kwargs: Any) -> tuple[int, dict[str, Any]]:
        """Send a request, and return the status and decoded body."""
        try:
            async with self._session.post(
                self._base.joinpath(*path),
                timeout=TIMEOUT,
                allow_redirects=False,
                **kwargs,
            ) as response:
                if response.status >= 500 or response.status == 429:
                    raise TofaConnectionError(f"HTTP {response.status}")
                body = await response.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise TofaConnectionError(type(err).__name__) from err
        if not isinstance(body, dict):
            raise TofaConnectionError("Unexpected answer from the sign-in service")
        return response.status, body

    async def request_code(self) -> DeviceCode:
        """Start a pairing."""
        status, body = await self._post(
            "device",
            "code",
            json={
                "server_id": self._server_id,
                "client_name": "Home Assistant",
                "client_type": "home-assistant",
            },
        )
        if status != 200:
            raise TofaError(f"HTTP {status}", body.get("error"))
        return DeviceCode(
            device_code=body["device_code"],
            user_code=body["user_code"],
            url=body.get("verification_uri_complete") or body["verification_uri"],
            expires_in=body["expires_in"],
            interval=body["interval"],
        )

    async def wait_for_approval(self, code: DeviceCode) -> dict[str, Any]:
        """Poll until the user approves, and return the token to store."""
        interval = code.interval
        deadline = time.monotonic() + code.expires_in
        while time.monotonic() < deadline:
            await asyncio.sleep(interval)
            try:
                status, body = await self._post(
                    "device",
                    "token",
                    data={"grant_type": GRANT_TYPE, "device_code": code.device_code},
                )
            except TofaConnectionError as err:
                LOGGER.debug("Could not poll for approval, trying again: %s", err)
                continue
            if status == 200:
                return self._token(body)
            match body.get("error"):
                case "authorization_pending":
                    pass
                case "slow_down":
                    interval += 5
                case error:
                    raise TofaAuthError(f"Sign-in refused: {error}", error)
        raise TofaAuthError("The code expired", "expired_token")

    async def refresh(self, refresh_token: str) -> dict[str, Any]:
        """Trade a refresh token for a new pair."""
        status, body = await self._post(
            "servers",
            self._server_id,
            "device-token",
            "refresh",
            json={"refresh_token": refresh_token},
        )
        if status != 200:
            raise TofaAuthError(f"HTTP {status}", body.get("error"))
        return self._token(body)

    def _token(self, body: dict[str, Any]) -> dict[str, Any]:
        return {
            CONF_ACCESS_TOKEN: body["access_token"],
            CONF_REFRESH_TOKEN: body["refresh_token"],
            CONF_EXPIRES_AT: time.time() + body["expires_in"],
            CONF_CONNECT_URL: str(self._base),
        }


def stored_token(data: Mapping[str, Any]) -> str:
    """Return the API key or access token in config entry data."""
    if token := data.get(CONF_TOKEN):
        return token[CONF_ACCESS_TOKEN]
    return data[CONF_API_KEY]


class EntryToken:
    """Gives out a valid token for a config entry, refreshing it when needed."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialize."""
        self._hass = hass
        self._entry = entry
        self._refreshing: asyncio.Task[None] | None = None
        self._retry_at = 0.0

    async def __call__(self) -> str:
        """Return a token. Raises TofaAuthError when the user must sign in again."""
        if token := self._entry.data.get(CONF_TOKEN):
            left = token[CONF_EXPIRES_AT] - time.time()
            if left <= 0 or (
                left < TOKEN_REFRESH_BEFORE and time.monotonic() >= self._retry_at
            ):
                await self._refresh(expired=left <= 0)
        return stored_token(self._entry.data)

    async def _refresh(self, expired: bool) -> None:
        """Refresh once, however many requests ask for it."""
        if self._refreshing is None or self._refreshing.done():
            self._refreshing = self._hass.async_create_task(
                self._do_refresh(), "tofa token refresh"
            )
        try:
            # The service replaces the refresh token, and using the old one again can
            # revoke the sign-in. So the answer must be stored even when the request
            # that wanted it is cancelled, for example by a reload.
            await asyncio.shield(self._refreshing)
        except TofaError as err:
            self._retry_at = time.monotonic() + TOKEN_RETRY_AFTER
            if expired:
                raise
            LOGGER.debug("Could not refresh the token yet: %s", err)

    async def _do_refresh(self) -> None:
        token = self._entry.data[CONF_TOKEN]
        assert self._entry.unique_id is not None
        connect = TofaConnect(
            async_get_clientsession(self._hass),
            token[CONF_CONNECT_URL],
            self._entry.unique_id,
        )
        new = await connect.refresh(token[CONF_REFRESH_TOKEN])
        self._hass.config_entries.async_update_entry(
            self._entry, data={**self._entry.data, CONF_TOKEN: new}
        )
