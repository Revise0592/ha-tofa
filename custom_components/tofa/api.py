"""Small async client for the tofa server API."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
import re
import time
from typing import Any
import uuid

import aiohttp
from yarl import URL

from .const import DEFAULT_PORT

REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=15)
SOCKET_HEARTBEAT = 30
SOCKET_AUTH_TIMEOUT = 10
# Fetch a new image token this long before the old one runs out.
TOKEN_MARGIN = 60
# Titles to ask for at a time, and to list at most.
PAGE_SIZE = 200
MAX_TITLES = 2000


# A folder or file name, and never ".." or an address on another host.
PICTURE_PART = re.compile(r"[\w-][\w.-]*")


class TofaError(Exception):
    """The server could not be reached or refused a request."""

    def __init__(self, message: str, code: str | None = None) -> None:
        """Keep the server's error code next to its message."""
        super().__init__(message)
        self.code = code


class TofaConnectionError(TofaError):
    """The server could not be reached."""


class TofaAuthError(TofaError):
    """The API key or token is wrong, revoked or expired."""


class TofaForbiddenError(TofaError):
    """The API key or token is valid but may not do this."""


def normalize_url(value: str) -> str:
    """Turn user input such as `192.168.1.50` into a base URL.

    Raises ValueError when the input is not a usable address.
    """
    value = value.strip()
    has_scheme = "://" in value
    url = URL(value if has_scheme else f"http://{value}")
    if url.scheme not in ("http", "https") or not url.host:
        raise ValueError("not an http(s) address")
    if not has_scheme and url.explicit_port is None:
        url = url.with_port(DEFAULT_PORT)
    return str(url.origin())


class TofaClient:
    """Talk to one tofa server."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        url: str,
        token: Callable[[], Awaitable[str]],
    ) -> None:
        """Initialize the client. `token` returns an API key or a valid token."""
        self._session = session
        self._base = URL(url)
        self._token = token
        self._image_token: str | None = None
        self._image_token_lock = asyncio.Lock()
        self._image_token_expires = 0.0

    @property
    def url(self) -> str:
        """Return the address of the server."""
        return str(self._base)

    async def _request(
        self, method: str, *path: str, auth: bool = True, **kwargs: Any
    ) -> Any:
        """Call an endpoint and return its decoded JSON body."""
        url = self._base.joinpath("api", "v1", *path)
        headers = {"Authorization": f"Bearer {await self._token()}"} if auth else {}
        try:
            async with self._session.request(
                method, url, headers=headers, timeout=REQUEST_TIMEOUT, **kwargs
            ) as response:
                if response.status >= 400:
                    await self._raise_error(response)
                if response.status == 204:
                    return None
                return await response.json()
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise TofaConnectionError(f"{type(err).__name__}: {err}") from err

    @staticmethod
    async def _raise_error(response: aiohttp.ClientResponse) -> None:
        """Raise the exception that matches an error response."""
        message, code = f"HTTP {response.status}", None
        try:
            body = await response.json(content_type=None)
        except aiohttp.ClientError, ValueError:
            body = None
        if isinstance(body, dict):
            message = body.get("message") or message
            code = body.get("code") or body.get("error")
        if response.status == 401:
            raise TofaAuthError(message, code)
        if response.status == 403:
            raise TofaForbiddenError(message, code)
        if response.status >= 500:
            raise TofaConnectionError(message, code)
        raise TofaError(message, code)

    async def auth_status(self) -> dict[str, Any]:
        """Return the server id. Needs no key."""
        return await self._request("GET", "auth", "status", auth=False)

    async def system_info(self) -> dict[str, Any]:
        """Return version, name and capabilities."""
        return await self._request("GET", "system", "info")

    async def sessions(self) -> dict[str, dict[str, Any]]:
        """Return active playback sessions of all users, keyed by session id.

        The session list has the device id; now-playing has whether the app can be
        paused. Either may be closed to a narrower key, so one of them is enough.
        """
        result: dict[str, dict[str, Any]] = {}
        refused: TofaForbiddenError | None = None
        try:
            now_playing = await self._request(
                "GET", "system", "activity", "now-playing"
            )
            for item in now_playing["sessions"]:
                result[item["session_id"]] = item
        except TofaForbiddenError as err:
            refused = err
        try:
            sessions = await self._request("GET", "system", "playback", "sessions")
        except TofaForbiddenError:
            if refused:
                raise
            return result
        for item in sessions:
            merge(result.setdefault(item["session_id"], {}), item)
        return result

    async def metrics(self) -> dict[str, Any]:
        """Return server health."""
        return await self._request("GET", "system", "metrics")

    async def update_status(self) -> dict[str, Any]:
        """Return whether a newer server version is available."""
        return await self._request("GET", "updates", "status")

    async def libraries(self) -> list[dict[str, Any]]:
        """Return all libraries with their counts."""
        return await self._request(
            "GET", "libraries", params={"stats": "true", "all": "true"}
        )

    async def visible_libraries(self) -> list[dict[str, Any]]:
        """Return the libraries that the signed-in user sees in tofa."""
        return await self._request("GET", "libraries")

    async def titles(
        self,
        library_id: str | None = None,
        query: str | None = None,
        limit: int = MAX_TITLES,
    ) -> tuple[list[dict[str, Any]], int]:
        """Return films and shows that can be played, and how many there are."""
        params = {"available_only": "true", "per_page": str(min(limit, PAGE_SIZE))}
        if library_id:
            params["library_id"] = library_id
        if query:
            params["q"] = query
        titles: dict[str, dict[str, Any]] = {}
        while True:
            data = await self._request("GET", "media", params=params)
            before = len(titles)
            titles.update((item["id"], item) for item in data["items"])
            # The server may use smaller pages than we ask for. Stop when a page
            # brings nothing new, in case the library changes meanwhile.
            if len(titles) in (before, data["total"]) or len(titles) >= limit:
                return list(titles.values())[:limit], data["total"]
            params["page"] = str(data["page"] + 1)

    async def title(self, media_id: str) -> dict[str, Any]:
        """Return a film or show, with its seasons and episodes."""
        return await self._request("GET", "media", media_id)

    async def continue_watching(self) -> list[dict[str, Any]]:
        """Return what the signed-in user started, and the next episodes."""
        return await self._request("GET", "users", "me", "continue")

    async def scan_library(self, library_id: str) -> None:
        """Start a full scan of a library."""
        await self._request("POST", "libraries", library_id, "scan")

    async def remote_devices(self) -> dict[str, dict[str, Any]]:
        """Return the apps that registered for remote control, keyed by device id."""
        data = await self._request("GET", "remote", "status")
        return {item["device"]["device_id"]: item for item in data["devices"]}

    async def remote_command(
        self, device_id: str, action: str, **payload: Any
    ) -> dict[str, Any]:
        """Send a remote-control command to an app."""
        return await self._request(
            "POST",
            "remote",
            "devices",
            device_id,
            "commands",
            json={
                "command_id": str(uuid.uuid4()),
                "command": {"action": action, **payload},
            },
        )

    async def session_command(self, session_id: str, action: str) -> dict[str, Any]:
        """Pause or resume any user's session."""
        return await self._request(
            "POST", "system", "playback", "sessions", session_id, action
        )

    async def stop_session(self, session_id: str, message: str | None = None) -> None:
        """Stop any user's session, with an optional note for the viewer."""
        kwargs: dict[str, Any] = {"json": {"message": message}} if message else {}
        await self._request(
            "DELETE", "system", "playback", "sessions", session_id, **kwargs
        )

    async def poster(self, media_id: str, width: int = 600) -> tuple[bytes, str] | None:
        """Return a title's poster, or None when it has none."""
        return await self._image(("api", "v1", "artwork", media_id, "poster"), width)

    async def picture(self, path: str, width: int) -> tuple[bytes, str] | None:
        """Return a season poster or episode still by the path the server gave.

        None for anything but a plain path on the server, as `path` comes back to us
        in the address of a picture. The API reference does not describe the
        address. This is how tofa's own web player asks for these pictures.
        """
        parts = path.removeprefix("/").removeprefix("cache/").split("/")
        if any(not PICTURE_PART.fullmatch(part) for part in parts):
            return None
        return await self._image(("cache", *parts), width)

    async def _image(
        self, path: tuple[str, ...], width: int
    ) -> tuple[bytes, str] | None:
        """Return an image, or None when the server has none there."""
        # A page of the media browser asks for many posters at once.
        async with self._image_token_lock:
            now = time.monotonic()
            if self._image_token is None or now >= self._image_token_expires:
                data = await self._request("GET", "auth", "image-token")
                self._image_token = data["token"]
                self._image_token_expires = now + data["expires_in"] - TOKEN_MARGIN
        url = self._base.joinpath(*path)
        try:
            # The server redirects to the picture, possibly on another host, so the
            # short-lived image token is sent here and never the main one.
            async with self._session.get(
                url,
                params={"st": self._image_token, "w": str(width)},
                timeout=REQUEST_TIMEOUT,
            ) as response:
                if response.status in (401, 403):
                    self._image_token = None
                if response.status != 200:
                    return None
                if not response.content_type.startswith("image/"):
                    # The server answers unknown addresses with its web page.
                    return None
                return await response.read(), response.content_type
        except (aiohttp.ClientError, TimeoutError) as err:
            # Not str(err): it can contain the URL with the token.
            raise TofaConnectionError(type(err).__name__) from err

    @asynccontextmanager
    async def connect_events(self) -> AsyncIterator[aiohttp.ClientWebSocketResponse]:
        """Open the live events socket and sign in."""
        url = self._base.joinpath("api", "v1", "ws")
        token = await self._token()
        try:
            socket = await self._session.ws_connect(
                url, heartbeat=SOCKET_HEARTBEAT, max_msg_size=0
            )
        except (aiohttp.ClientError, TimeoutError) as err:
            raise TofaConnectionError(f"{type(err).__name__}: {err}") from err
        try:
            await self._sign_in(socket, token)
            yield socket
        finally:
            await socket.close()

    @staticmethod
    async def _sign_in(socket: aiohttp.ClientWebSocketResponse, token: str) -> None:
        """Authenticate a socket that was just opened."""
        try:
            await socket.send_json({"type": "auth", "token": token})
            reply = await socket.receive_json(timeout=SOCKET_AUTH_TIMEOUT)
        except (aiohttp.ClientError, OSError, TypeError, ValueError) as err:
            # receive_json raises TypeError when the socket closes instead.
            raise TofaConnectionError(f"{type(err).__name__}: {err}") from err
        if reply.get("type") == "auth_ok":
            return
        error = str(reply.get("error", "no auth_ok"))
        if error == "unauthorized":
            raise TofaAuthError("The live events socket refused the token")
        raise TofaConnectionError(f"Live events sign-in failed: {error}")


def merge(record: dict[str, Any], update: dict[str, Any]) -> None:
    """Add the fields an update carries, keeping what is already known."""
    record.update({key: value for key, value in update.items() if value is not None})
