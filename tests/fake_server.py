"""A local stand-in for a tofa server."""

import asyncio
from typing import Any

from aiohttp import WSMsgType, web

KEY = "tofa_testkey"
SERVER_ID = "8b1f6a2e-4c3d-4f7a-9e0b-2d5c8a913f44"
LIBRARY_ID = "0a0a0a0a-0000-4000-8000-000000000001"
MEDIA_ID = "7d2b0000-0000-4000-8000-000000000001"
FILE_ID = "4c1e0000-0000-4000-8000-000000000001"
USER_ID = "a91f0000-0000-4000-8000-000000000001"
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


class FakeTofa:
    """State and request log of the fake server."""

    def __init__(self) -> None:
        """Start with one library and nothing playing."""
        self.key = KEY
        self.server_id = SERVER_ID
        self.sessions: list[dict] = []
        self.can_pause: set[str] = set()
        self.remotes: list[dict] = []
        self.allow_subscribe = True
        self.answer_pings = True
        self.forbidden: set[str] = set()
        self.command_state = "applied"
        self.requests: list[tuple[str, str, Any]] = []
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
        if path == "ws":
            return await self._socket(request)
        body = await request.json() if request.can_read_body else None
        self.requests.append((request.method, path, body))
        if path == "auth/status":
            return web.json_response(
                {
                    "claimed": True,
                    "claim_pending": False,
                    "connect_url": "https://api.tofa.tv",
                    "server_id": self.server_id,
                }
            )
        if path.startswith("artwork/"):
            assert request.query["st"] == "imagetoken"
            assert "Authorization" not in request.headers
            return web.Response(body=b"poster", content_type="image/webp")
        if request.headers.get("Authorization") != f"Bearer {self.key}":
            return self._error(401, "unauthorized")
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
            case "GET", ["auth", "image-token"]:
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
        if await socket.receive_json() != {"type": "auth", "token": self.key}:
            await socket.send_json({"error": "unauthorized"})
            await socket.close()
            return socket
        await socket.send_json({"type": "auth_ok"})
        self.sockets.append(socket)
        async for message in socket:
            if message.type is not WSMsgType.TEXT:
                continue
            if message.json()["type"] == "rc_subscribe_all":
                if self.allow_subscribe:
                    await socket.send_json(
                        {"type": "rc_snapshot", "devices": self.remotes}
                    )
                else:
                    await socket.send_json(
                        {"type": "rc_error", "code": "not_allowed", "message": "no"}
                    )
        self.sockets.remove(socket)
        return socket
