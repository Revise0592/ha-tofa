"""A local stand-in for a tofa server."""

import asyncio
from typing import Any

from aiohttp import WSMsgType, web

KEY = "tofa_testkey"
ACCESS = "access-1"
REFRESH = "refresh-1"
SERVER_ID = "8b1f6a2e-4c3d-4f7a-9e0b-2d5c8a913f44"
LIBRARY_ID = "0a0a0a0a-0000-4000-8000-000000000001"
MEDIA_ID = "7d2b0000-0000-4000-8000-000000000001"
FILE_ID = "4c1e0000-0000-4000-8000-000000000001"
USER_ID = "a91f0000-0000-4000-8000-000000000001"
SHOW_ID = "5e0a0000-0000-4000-8000-000000000001"
SEASON_IDS = [f"5ea50000-0000-4000-8000-00000000000{n}" for n in range(3)]
EPISODE_IDS = [f"e9150000-0000-4000-8000-00000000000{n}" for n in range(5)]
NOW = "2027-01-01T12:00:00Z"


def session(session_id: str = "s1", device_id: str = "tv", **extra: Any) -> dict:
    """Return an entry of the session list."""
    return {
        "session_id": session_id,
        "device_id": device_id,
        "device_name": "Living Room TV",
        "client_name": "tofa for Apple TV",
        "platform": "tvos",
        "user_id": USER_ID,
        "username": "sam",
        "media_file_id": FILE_ID,
        "media_id": MEDIA_ID,
        "media_title": "The Expanse S02E04",
        "duration_ms": 2_700_000,
        "position_ms": 60_000,
        "is_paused": False,
        "play_method": "Transcode",
        "transcode_reason_codes": [],
        "created_at": NOW,
        "last_access": NOW,
        **extra,
    }


def gpu_card(card_id: str = "card0", **busy: float) -> dict[str, Any]:
    """Return a GPU, with what it does right now."""
    return {
        "id": card_id,
        "name": "Arc A380",
        "vendor": "intel",
        "integrated": False,
        "render_node": "/dev/dri/renderD128",
        "cuda_index": None,
        "role": "both",
        "engines": ["video", "three_d"],
        "whole_card": ["video", "three_d"],
        "sources": ["i915_pmu"],
        "busy": busy,
        "vram_used": 500,
        "vram_total": 6000,
        "temperature": 51.0,
        "attribution": {"available": False, "gap": None, "by_kind": []},
    }


def remote(
    device_id: str = "web", player: dict | None = None, **device: Any
) -> dict[str, Any]:
    """Return the status of a remote-controllable app."""
    return {
        "device": {
            "device_id": device_id,
            "name": "Office browser",
            "platform": "web",
            "remote_control_enabled": True,
            "available": True,
            "controllable": True,
            "commands": ["play", "pause", "stop", "seek", "set_volume", "play_item"],
            "registered_at": NOW,
            **device,
        },
        "player": player,
        "revision": 1,
        "sampled_at": NOW,
        "last_command": None,
    }


def playing(**extra: Any) -> dict[str, Any]:
    """Return a player report."""
    return {
        "state": "playing",
        "media_id": MEDIA_ID,
        "title": "Dune",
        "position_ticks": 1_200_000_000,
        "duration_ticks": 90_000_000_000,
        "volume": 0.5,
        "supported_actions": ["pause", "stop", "seek", "set_volume"],
        **extra,
    }


def summary(
    media_id: str, title: str, media_type: str = "movie", **extra: Any
) -> dict[str, Any]:
    """Return an entry of a list of titles."""
    empty = (
        "overview rating imdb_rating rotten_tomatoes_score metacritic_score "
        "rotten_tomatoes_audience_score metacritic_user_score tmdb_id "
        "backdrop_path backdrop_thumb logo_path runtime_minutes"
    )
    return {
        **dict.fromkeys(empty.split()),
        "id": media_id,
        "media_type": media_type,
        "title": title,
        "release_date": "1999-03-31",
        "poster_path": "images/posters/a.jpg",
        "genres": [],
        "available": True,
        **extra,
    }


def started(**extra: Any) -> dict[str, Any]:
    """Return an entry of "Continue watching"."""
    return {
        "media_file_id": FILE_ID,
        "media_id": SHOW_ID,
        "episode_id": EPISODE_IDS[1],
        "title": "The Expanse",
        "season_number": 2,
        "episode_number": 4,
        "episode_title": "Godspeed",
        "position_ms": 60_000,
        "poster_path": "images/posters/a.jpg",
        "kind": "resume",
        "genres": [],
        **extra,
    }


def episode(number: int, available: bool = True, **extra: Any) -> dict[str, Any]:
    """Return an episode. Only what the integration reads of its file is there."""
    return {
        "id": EPISODE_IDS[number],
        "season_id": SEASON_IDS[1],
        "episode_number": number,
        "title": f"Part {number}",
        "metadata_unmatched": False,
        "metadata_verified": False,
        "quickview_ready": False,
        "files": [{"available": available}],
        **extra,
    }


def show(**extra: Any) -> dict[str, Any]:
    """Return a show with specials, one season, and a season without files."""

    def season(number: int, episodes: list[dict]) -> dict[str, Any]:
        return {
            "id": SEASON_IDS[number],
            "media_id": SHOW_ID,
            "season_number": number,
            "episodes": episodes,
        }

    return {
        "id": SHOW_ID,
        "title": "The Expanse",
        "media_type": "tv",
        "poster_path": "images/posters/a.jpg",
        "seasons": [
            season(0, [episode(0)]),
            season(1, [episode(1), episode(2, title=None), episode(3, False)]),
            season(2, [episode(4, False)]),
        ],
        **extra,
    }


class FakeTofa:
    """State and request log of the fake server."""

    def __init__(self) -> None:
        """Start with one library and nothing playing."""
        self.key = KEY
        self.url = ""
        self.server_id = SERVER_ID
        self.sessions: list[dict] = []
        self.can_pause: set[str] = set()
        self.remotes: list[dict] = []
        self.access = ACCESS
        self.refresh = REFRESH
        self.approval = ["authorization_pending"]
        self.refreshes = 0
        self.refresh_status = 200
        self.refresh_gate: asyncio.Event | None = None
        self.answer_pings = True
        self.forbidden: set[str] = set()
        self.command_state = "applied"
        self.requests: list[tuple[str, str, Any]] = []
        self.queries: list[dict[str, str]] = []
        self.sockets: list[web.WebSocketResponse] = []
        self.snapshot_gate: asyncio.Event | None = None
        self.snapshot_started = asyncio.Event()
        self.info = {
            "version": "0.16.0",
            "api_version": 201,
            "capabilities": [],
            "connection_type": "direct",
            "display_name": "Home",
            "library_count": 1,
            "user_count": 2,
            "port": 33333,
            "relay_active": False,
            "server_id": SERVER_ID,
        }
        self.libraries = [
            {
                "id": LIBRARY_ID,
                "name": "Movies",
                "media_type": "movie",
                "stats": {
                    "episode_count": 0,
                    "file_count": 12,
                    "item_count": 10,
                    "total_size_bytes": 5_000_000_000,
                },
            }
        ]
        self.titles = [
            summary(MEDIA_ID, "The Matrix", sort_title="matrix"),
            summary(SHOW_ID, "The Expanse", "tv", sort_title="expanse"),
            summary(FILE_ID, "Zodiac", poster_path=None),
        ]
        self.show = show()
        self.started = [started()]
        self.page_size = 2
        self.image_tokens = 0
        self.update = {
            "state": "update_available",
            "version": "0.16.1",
            "release_notes": "Fixes",
            "deployment_type": "docker",
            "self_update_supported": False,
        }

    def now_playing(self) -> dict:
        """Return now-playing, which has no device id."""
        drop = {"device_id", "position_ms"}
        return {
            "sessions": [
                {
                    **{k: v for k, v in item.items() if k not in drop},
                    "can_pause": item["session_id"] in self.can_pause,
                    "progress_pct": 1.0,
                    "rebuffer_count": 0,
                    "transcode_reasons": [],
                }
                for item in self.sessions
            ]
        }

    def media_page(self, query) -> dict:
        """Return a page of titles. Like many servers, it caps the page size."""
        found = [
            item
            for item in self.titles
            if query.get("q", "").lower() in item["title"].lower()
        ]
        size = min(int(query["per_page"]), self.page_size)
        page = int(query.get("page", 1))
        return {
            "items": found[(page - 1) * size : page * size],
            "page": page,
            "per_page": size,
            "total": len(found),
            "total_pages": -(-len(found) // size),
        }

    @staticmethod
    def metrics() -> dict:
        """Return server health. The newest sample is not the last one."""
        sample = {
            "cpu_tofa": 1.0,
            "cpu_transcode": 0.0,
            "mem_total": 1000,
            "mem_tofa": 100,
            "net_rx": 0,
            "net_tx": 0,
            "sessions": 0,
            "transcodes": 0,
        }
        disk = {"categories": [], "filesystem": "ext4", "projection": None}
        return {
            "history": [
                {**sample, "t": 2, "cpu_total": 42.0, "mem_used": 250},
                {**sample, "t": 1, "cpu_total": 7.0, "mem_used": 900},
            ],
            "disks": [
                {**disk, "available": 90, "total": 100, "used": 10},
                {**disk, "available": 20, "total": 100, "used": 80},
            ],
        }

    async def push(self, *events: dict) -> None:
        """Send events to every open socket."""
        for socket in self.sockets:
            for event in events:
                await socket.send_json(event)

    async def handle(self, request: web.Request) -> web.StreamResponse:
        """Answer one API request."""
        path = request.path.removeprefix("/api/v1/")
        if path.startswith("/connect/"):
            return await self._connect(request)
        if path == "ws":
            return await self._socket(request)
        body = await request.json() if request.can_read_body else None
        self.requests.append((request.method, path, body))
        self.queries.append(dict(request.query))
        if path == "auth/status":
            return web.json_response(
                {
                    "claimed": True,
                    "claim_pending": False,
                    "connect_url": f"{self.url}/connect",
                    "server_id": self.server_id,
                }
            )
        if path.startswith(("artwork/", "/cache/")):
            assert request.query["st"] == "imagetoken"
            assert "Authorization" not in request.headers
            if path.endswith("gone.jpg"):
                return web.Response(text="<html>", content_type="text/html")
            body = path.rsplit("/", 1)[-1].encode()
            return web.Response(body=body, content_type="image/webp")
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if token not in (self.key, self.access):
            return self._error(401, "unauthorized")
        if token == self.key and path.startswith("remote/"):
            return self._error(403, "forbidden")
        if path in self.forbidden:
            return self._error(403, "forbidden")
        match request.method, path.split("/"):
            case "GET", ["system", "info"]:
                return web.json_response(self.info)
            case "GET", ["system", "metrics"]:
                return web.json_response(self.metrics())
            case "GET", ["system", "activity", "now-playing"]:
                return web.json_response(self.now_playing())
            case "GET", ["system", "playback", "sessions"]:
                answer = list(self.sessions)
                self.snapshot_started.set()
                if self.snapshot_gate:
                    await self.snapshot_gate.wait()
                return web.json_response(answer)
            case "GET", ["updates", "status"]:
                return web.json_response(self.update)
            case "GET", ["libraries"]:
                return web.json_response(self.libraries)
            case "GET", ["remote", "status"]:
                return web.json_response({"devices": self.remotes})
            case "GET", ["media"]:
                return web.json_response(self.media_page(request.query))
            case "GET", ["media", media_id] if media_id == SHOW_ID:
                return web.json_response(self.show)
            case "GET", ["users", "me", "continue"]:
                return web.json_response(self.started)
            case "GET", ["auth", "image-token"]:
                self.image_tokens += 1
                return web.json_response({"token": "imagetoken", "expires_in": 3600})
            case "POST", ["libraries", _, "scan"]:
                return web.json_response({"status": "started"})
            case "DELETE", ["system", "playback", "sessions", _]:
                return web.Response(status=204)
            case "POST", ["system", "playback", "sessions", _, action]:
                return web.json_response(self.record("x", action))
            case "POST", ["remote", "devices", device_id, "commands"]:
                return web.json_response(
                    self.record(device_id, body["command"]["action"])
                )
        return self._error(404, "not_found")

    async def _connect(self, request: web.Request) -> web.Response:
        """Stand in for tofa's sign-in service."""
        token = {"token_type": "Bearer", "expires_in": 2_592_000}
        match request.path.split("/")[2:]:
            case ["device", "code"]:
                body = await request.json()
                assert body["server_id"] == self.server_id
                return web.json_response(
                    {
                        "device_code": "secret-device-code",
                        "user_code": "ABCD-EFGH",
                        "verification_uri": "https://app.tofa.tv/link",
                        "verification_uri_complete": "https://app.tofa.tv/link?code=A",
                        "expires_in": 600,
                        "interval": 0,
                    }
                )
            case ["device", "token"]:
                form = await request.post()
                assert form["device_code"] == "secret-device-code"
                if self.approval:
                    error = self.approval.pop(0)
                    return web.json_response({"error": error}, status=400)
                return web.json_response(
                    {
                        **token,
                        "access_token": self.access,
                        "refresh_token": self.refresh,
                    }
                )
            case ["servers", server_id, "device-token", "refresh"]:
                assert server_id == self.server_id
                self.refreshes += 1
                sent = (await request.json())["refresh_token"]
                if self.refresh_status != 200:
                    return self._error(self.refresh_status, "no")
                if sent != self.refresh:
                    return self._error(401, "token_reused")
                self.access, self.refresh = "access-2", "refresh-2"
                if self.refresh_gate:
                    await self.refresh_gate.wait()
                return web.json_response(
                    {
                        **token,
                        "access_token": self.access,
                        "refresh_token": self.refresh,
                    }
                )
        return self._error(404, "not_found")

    def record(self, device_id: str, action: str) -> dict:
        """Return the record of a remote command."""
        return {
            "command_id": MEDIA_ID,
            "device_id": device_id,
            "action": action,
            "state": self.command_state,
            "accepted_at": NOW,
            "expires_at": NOW,
            "completed_at": None,
            "error_code": None,
            "message": "Player is busy" if self.command_state == "failed" else None,
            "duplicate": False,
        }

    @staticmethod
    def _error(status: int, code: str) -> web.Response:
        return web.json_response({"error": code, "message": code}, status=status)

    async def _socket(self, request: web.Request) -> web.WebSocketResponse:
        socket = web.WebSocketResponse(autoping=self.answer_pings)
        await socket.prepare(request)
        auth = await socket.receive_json()
        assert auth["type"] == "auth"
        if auth["token"] not in (self.key, self.access):
            await socket.send_json({"error": "unauthorized"})
            await socket.close()
            return socket
        await socket.send_json({"type": "auth_ok"})
        self.sockets.append(socket)
        async for message in socket:
            if message.type is not WSMsgType.TEXT:
                continue
            if message.json()["type"] == "rc_subscribe_all":
                if auth["token"] != self.key:
                    await socket.send_json(
                        {"type": "rc_snapshot", "devices": self.remotes}
                    )
                else:
                    await socket.send_json(
                        {
                            "type": "rc_error",
                            "code": "not_allowed",
                            "message": "No",
                        }
                    )
        self.sockets.remove(socket)
        return socket
