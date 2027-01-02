"""Tests for a running tofa entry."""

import asyncio
import json
from pathlib import Path

from jsonschema import Draft202012Validator
import pytest

from custom_components.tofa.const import (
    PLAYBACK_INTERVAL_POLL,
    PLAYBACK_INTERVAL_PUSH,
)
from custom_components.tofa.diagnostics import async_get_config_entry_diagnostics
from homeassistant.components.media_player import (
    MediaPlayerEntityFeature as Feature,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr

from .fake_server import (
    ACCESS,
    FILE_ID,
    LIBRARY_ID,
    MEDIA_ID,
    REFRESH,
    USER_ID,
    gpu_card,
    playing,
    remote,
    session,
)

TV = "media_player.living_room_tv"
WEB = "media_player.office_browser"


async def wait_for(check) -> None:
    """Wait for something that travels over the socket."""
    async with asyncio.timeout(5):
        while not check():
            await asyncio.sleep(0.01)


async def setup(hass, entry, tofa) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await wait_for(lambda: tofa.sockets)


async def act(hass, domain, service, entity_id, **data) -> None:
    await hass.services.async_call(
        domain, service, {"entity_id": entity_id, **data}, blocking=True
    )


def features(hass, entity_id) -> Feature:
    return Feature(hass.states.get(entity_id).attributes["supported_features"])


def started(session_id="s1", device_id="tv") -> dict:
    return {
        "type": "StreamStarted",
        "session_id": session_id,
        "device_id": device_id,
        "media_title": "The Expanse S02E04",
        "play_method": "Transcode",
        "user_id": USER_ID,
        "username": "sam",
    }


@pytest.mark.parametrize(
    ("schema", "make"),
    [
        ("PlaybackSessionInfo", lambda t: session()),
        ("RcDeviceStatus", lambda t: remote(player=playing())),
        ("RcCommandRecord", lambda t: t.record("web", "pause")),
        ("SystemInfo", lambda t: t.info),
        ("LibraryResponse", lambda t: t.libraries[0]),
        ("UpdateStatusResponse", lambda t: t.update),
        ("MetricSample", lambda t: t.metrics()["history"][0]),
        ("DiskUsage", lambda t: t.metrics()["disks"][0]),
        ("GpuCard", lambda t: gpu_card(video=80.0)),
    ],
)
async def test_fake_matches_spec(tofa, schema, make) -> None:
    """The fake server is only worth something if it answers like the real one."""
    path = Path(__file__).parent.parent / "docs" / "api-spec.json"
    spec = json.loads(path.read_text())
    Draft202012Validator(
        {"$ref": f"#/components/schemas/{schema}", "components": spec["components"]}
    ).validate(make(tofa))


async def test_sent_messages_match_spec(hass, tofa, entry) -> None:
    tofa.remotes = [remote(player=playing())]
    await setup(hass, entry, tofa)
    await act(hass, "media_player", "media_seek", WEB, seek_position=90)
    path = Path(__file__).parent.parent / "docs" / "api-spec.json"
    spec = json.loads(path.read_text())
    Draft202012Validator(
        {
            "$ref": "#/components/schemas/RcCommandRequest",
            "components": spec["components"],
        }
    ).validate(tofa.requests[-1][2])


async def test_server_entities(hass, tofa, entry) -> None:
    await setup(hass, entry, tofa)

    def value(entity_id):
        return float(hass.states.get(entity_id).state)

    assert value("sensor.home_active_streams") == 0
    assert value("sensor.home_cpu_usage") == 42
    assert value("sensor.home_memory_usage") == 25
    assert value("sensor.home_fullest_disk_usage") == 80
    assert value("sensor.home_movies_items") == 10
    assert value("sensor.home_movies_size") == 5
    assert hass.states.get("sensor.home_gpu_usage") is None
    update = hass.states.get("update.home_firmware")
    assert update.state == "on"
    assert update.attributes["latest_version"] == "0.16.1"

    await act(hass, "button", "press", "button.home_scan_movies")
    assert tofa.requests[-1][:2] == ("POST", f"libraries/{LIBRARY_ID}/scan")


async def test_stream_lifecycle(hass, tofa, entry) -> None:
    await setup(hass, entry, tofa)
    tofa.sessions = [session()]
    await tofa.push(started())
    await wait_for(lambda: hass.states.get(TV))
    state = hass.states.get(TV)
    assert state.state == "playing"
    assert state.attributes["media_title"] == "The Expanse S02E04"
    assert state.attributes["user"] == "sam"
    assert hass.states.get("sensor.home_transcodes").state == "1"
    assert features(hass, TV) == Feature.STOP

    await wait_for(lambda: hass.states.get(TV).attributes.get("media_duration"))
    await tofa.push(
        {
            "type": "StreamProgress",
            "session_id": "s1",
            "is_paused": True,
            "position_ms": 90_000,
            "device_id": None,
        },
        {"type": "SomethingNew"},
    )
    await wait_for(lambda: hass.states.get(TV).state == "paused")
    assert hass.states.get(TV).attributes["media_position"] == 90

    tofa.sessions = []
    await tofa.push({"type": "StreamStopped", "session_id": "s1"})
    await wait_for(lambda: hass.states.get(TV).state == "off")
    assert hass.states.get("sensor.home_active_streams").state == "0"

    # The player survives a restart, although the server does not know it now.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(TV).state == "off"
    assert hass.states.get(TV).name == "Living Room TV"


async def test_event_during_snapshot_wins(hass, tofa, entry) -> None:
    """A stream that stops while we fetch must not come back with the answer."""
    tofa.sessions = [session()]
    await setup(hass, entry, tofa)
    coordinator = entry.runtime_data.playback
    await wait_for(lambda: coordinator.remote_push)
    tofa.snapshot_gate = asyncio.Event()
    tofa.snapshot_started.clear()
    refresh = hass.async_create_task(coordinator.async_refresh())
    await asyncio.wait_for(tofa.snapshot_started.wait(), 5)
    await tofa.push({"type": "StreamStopped", "session_id": "s1"})
    await wait_for(lambda: not coordinator.data.sessions)
    tofa.snapshot_gate.set()
    await refresh
    assert not coordinator.data.sessions


async def test_session_controls(hass, tofa, entry) -> None:
    tofa.sessions = [session()]
    tofa.can_pause = {"s1"}
    await setup(hass, entry, tofa)
    assert features(hass, TV) == Feature.STOP | Feature.PLAY | Feature.PAUSE
    await act(hass, "media_player", "media_pause", TV)
    assert tofa.requests[-1][:2] == ("POST", "system/playback/sessions/s1/pause")
    await act(hass, "tofa", "stop_stream", TV, message="Bedtime")
    assert tofa.requests[-1] == (
        "DELETE",
        "system/playback/sessions/s1",
        {"message": "Bedtime"},
    )


async def test_remote_controls(hass, tofa, entry) -> None:
    tofa.remotes = [remote()]
    await setup(hass, entry, tofa)
    assert hass.states.get(WEB).state == "idle"
    assert features(hass, WEB) == (
        Feature.PLAY_MEDIA | Feature.BROWSE_MEDIA | Feature.SEARCH_MEDIA
    )
    with pytest.raises(ServiceValidationError):
        await act(hass, "tofa", "stop_stream", WEB)

    await act(
        hass,
        "media_player",
        "play_media",
        WEB,
        media={"media_content_type": "movie", "media_content_id": MEDIA_ID},
    )
    assert tofa.requests[-1][2]["command"] == {
        "action": "play_item",
        "media_id": MEDIA_ID,
    }

    await tofa.push(
        {
            "type": "rc_status",
            "device_id": "web",
            "status": remote(player=playing()),
        }
    )
    await wait_for(lambda: hass.states.get(WEB).state == "playing")
    state = hass.states.get(WEB)
    assert state.attributes["media_title"] == "Dune"
    assert state.attributes["media_position"] == 120
    assert state.attributes["volume_level"] == 0.5
    assert Feature.PLAY not in features(hass, WEB)

    await act(hass, "media_player", "media_seek", WEB, seek_position=90)
    assert tofa.requests[-1][2]["command"] == {
        "action": "seek",
        "position_ticks": 900_000_000,
    }
    tofa.command_state = "failed"
    with pytest.raises(HomeAssistantError, match="Player is busy"):
        await act(hass, "media_player", "media_pause", WEB)

    await tofa.push({"type": "rc_device_offline", "device_id": "web"})
    await wait_for(lambda: hass.states.get(WEB).state == "off")


async def test_name_follows_tofa(hass, tofa, entry) -> None:
    """A device that first only streamed gets its name when its app registers."""
    tofa.sessions = [session(device_name=None, device_model="Chrome 159")]
    await setup(hass, entry, tofa)
    (player,) = hass.states.async_entity_ids("media_player")
    assert hass.states.get(player).name == "tofa for Apple TV"

    status = remote("tv", name="Chrome on Linux")
    await tofa.push({"type": "rc_status", "device_id": "tv", "status": status})
    await wait_for(lambda: hass.states.get(player).name == "Chrome on Linux")

    # It keeps that name when only the session is left, also after a restart.
    await tofa.push({"type": "rc_snapshot", "devices": []})
    await wait_for(lambda: not entry.runtime_data.playback.data.devices)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(player).name == "Chrome on Linux"


async def test_episode_title(hass, tofa, entry) -> None:
    report = playing(title="The Expanse", subtitle="S2 E4", media_file_id=FILE_ID)
    tofa.sessions = [session()]
    tofa.remotes = [remote("tv", report)]
    await setup(hass, entry, tofa)
    (player,) = hass.states.async_entity_ids("media_player")

    def title():
        return hass.states.get(player).attributes["media_title"]

    assert title() == "The Expanse S02E04"
    # The next episode: the session list is not there yet.
    report = {**report, "subtitle": "S2 E5", "media_file_id": MEDIA_ID}
    status = remote("tv", report)
    await tofa.push({"type": "rc_status", "device_id": "tv", "status": status})
    await wait_for(lambda: title() == "The Expanse - S2 E5")


async def test_narrow_key(hass, tofa, key_entry) -> None:
    tofa.remotes = [remote(player=playing())]
    tofa.forbidden = {f"libraries/{LIBRARY_ID}/scan", "system/playback/sessions"}
    tofa.sessions = [session()]
    await setup(hass, key_entry, tofa)
    # Now-playing alone still counts streams, but cannot tell devices apart.
    assert hass.states.get("sensor.home_active_streams").state == "1"
    assert hass.states.get(TV) is None
    assert hass.states.get(WEB) is None
    with pytest.raises(HomeAssistantError) as err:
        await act(hass, "button", "press", "button.home_scan_movies")
    assert err.value.translation_key == "key_not_allowed"


async def test_account_gets_push(hass, tofa, entry) -> None:
    await setup(hass, entry, tofa)
    coordinator = entry.runtime_data.playback
    await wait_for(lambda: coordinator.remote_push)
    assert coordinator.update_interval == PLAYBACK_INTERVAL_PUSH


async def test_key_polls(hass, tofa, key_entry) -> None:
    await setup(hass, key_entry, tofa)
    coordinator = key_entry.runtime_data.playback
    await wait_for(lambda: coordinator.remote_refused)
    assert coordinator.remote_refused == "No"
    assert coordinator.connected
    assert coordinator.update_interval == PLAYBACK_INTERVAL_POLL


async def test_reconnects(hass, tofa, entry) -> None:
    await setup(hass, entry, tofa)
    coordinator = entry.runtime_data.playback
    await wait_for(lambda: coordinator.remote_push)
    tofa.sessions = [session()]
    await tofa.sockets[0].close()
    await wait_for(lambda: not coordinator.connected)
    assert coordinator.update_interval == PLAYBACK_INTERVAL_POLL
    await wait_for(lambda: coordinator.connected)
    await wait_for(lambda: hass.states.get(TV))


async def test_reconnects_when_server_goes_silent(
    hass, tofa, entry, monkeypatch
) -> None:
    monkeypatch.setattr("custom_components.tofa.api.SOCKET_HEARTBEAT", 0.2)
    tofa.answer_pings = False
    await setup(hass, entry, tofa)
    coordinator = entry.runtime_data.playback
    await wait_for(lambda: coordinator.connected)
    await wait_for(lambda: not coordinator.connected)
    tofa.answer_pings = True
    await wait_for(lambda: coordinator.connected)


async def test_revoked_sign_in(hass, tofa, entry) -> None:
    await setup(hass, entry, tofa)
    tofa.access = "other"
    await tofa.sockets[0].close()
    await wait_for(lambda: hass.config_entries.flow.async_progress())
    (flow,) = hass.config_entries.flow.async_progress()
    assert flow["context"]["source"] == "reauth"


async def test_poster(hass, tofa, entry) -> None:
    tofa.sessions = [session()]
    await setup(hass, entry, tofa)
    picture = hass.states.get(TV).attributes["entity_picture"]
    assert picture.startswith("/api/media_player_proxy/")
    assert await entry.runtime_data.client.poster(MEDIA_ID) == (
        b"poster",
        "image/webp",
    )


async def test_remove_device(hass, tofa, entry) -> None:
    from custom_components.tofa import async_remove_config_entry_device

    tofa.sessions = [session()]
    await setup(hass, entry, tofa)
    registry = dr.async_get(hass)
    devices = {
        device.name: device
        for device in dr.async_entries_for_config_entry(registry, entry.entry_id)
    }
    tv = devices["Living Room TV"]
    assert tv.via_device_id == devices["Home"].id
    assert not await async_remove_config_entry_device(hass, entry, devices["Home"])
    assert not await async_remove_config_entry_device(hass, entry, tv)
    await tofa.push({"type": "StreamStopped", "session_id": "s1"})
    await wait_for(lambda: hass.states.get(TV).state == "off")
    assert await async_remove_config_entry_device(hass, entry, tv)


def with_gpu(tofa, samples, cards=(), gpu=None) -> None:
    """Let the server report GPU samples, newest first and 20 seconds apart."""
    metrics = type(tofa).metrics()
    base = metrics["history"][0]
    history = [
        {**base, "t": 100_000 - 20_000 * n, **sample}
        for n, sample in enumerate(samples)
    ]
    answer = {
        **metrics,
        "history": history[::-1],
        "gpus": list(cards),
        "gpu": gpu,
        # What the server says, also while it takes fewer samples.
        "cadence_secs": 2,
    }
    tofa.metrics = lambda: answer


def busy(card_id="card0", **engines) -> dict:
    return {"id": card_id, "busy": engines, "vram_used": 500, "temperature": 51}


async def test_gpu_uses_busiest_engine(hass, tofa, entry) -> None:
    """The overall number can be near zero while the card encodes."""
    with_gpu(
        tofa,
        [
            {"gpu_util": 0, "gpus": [busy(video=0, overall=1), busy("card1")]},
            {"gpu_util": 0, "gpus": [busy(video=90, overall=1)]},
            {"gpu_util": 0, "gpus": [busy(video=60, overall=None)]},
            # Before the last poll, so it does not count.
            {"gpu_util": 0, "gpus": [busy(video=100, overall=100)]},
        ],
        [gpu_card(video=0.0), gpu_card("card1", three_d=10.0)],
    )
    await setup(hass, entry, tofa)
    state = hass.states.get("sensor.home_gpu_usage")
    assert float(state.state) == 50
    first, second = state.attributes["cards"]
    assert first["engines"] == {"overall": 1, "video": 50}
    assert (first["vram_used"], first["vram_total"]) == (500, 6000)
    assert first["temperature"] == 51
    assert second["engines"] == {}


async def test_gpu_without_card_list(hass, tofa, entry) -> None:
    """The real server leaves the list empty, and the newest sample too."""
    with_gpu(
        tofa,
        [{"gpu_util": None, "gpus": None}, {"gpus": [busy(video_encode=40)]}],
        gpu={
            "source": "nvml",
            "name": "NVIDIA T600",
            "utilization": 0,
            "mem_used": 400,
            "mem_total": 4000,
            "temperature": 37,
        },
    )
    await setup(hass, entry, tofa)
    state = hass.states.get("sensor.home_gpu_usage")
    assert float(state.state) == 40
    assert state.attributes["cards"] == [
        {
            "name": "NVIDIA T600",
            "engines": {"video_encode": 40},
            "vram_used": 500,
            "vram_total": 4000,
            "temperature": 51,
        }
    ]


async def test_gpu_without_samples_per_card(hass, tofa, entry) -> None:
    with_gpu(tofa, [{}], [gpu_card(video=30.0), gpu_card("card1", three_d=10.0)])
    await setup(hass, entry, tofa)
    assert float(hass.states.get("sensor.home_gpu_usage").state) == 30


async def test_gpu_on_older_server(hass, tofa, entry) -> None:
    with_gpu(tofa, [{"gpu_util": 10}, {"gpu_util": None}, {"gpu_util": 30}])
    await setup(hass, entry, tofa)
    assert float(hass.states.get("sensor.home_gpu_usage").state) == 20


async def test_gpu_appears_later(hass, tofa, entry) -> None:
    """The server may have no reading yet when Home Assistant connects."""
    with_gpu(tofa, [{"gpu_util": None}])
    await setup(hass, entry, tofa)
    assert hass.states.get("sensor.home_gpu_usage") is None
    for load in (5, 7):
        with_gpu(tofa, [{"gpu_util": load}])
        await entry.runtime_data.metrics.async_refresh()
        await hass.async_block_till_done()
        assert float(hass.states.get("sensor.home_gpu_usage").state) == load


async def test_gpu_in_diagnostics(hass, tofa, entry) -> None:
    sample = {"gpu_util": 3, "gpus": [busy(video=80)]}
    with_gpu(tofa, [sample], [gpu_card(video=80.0)])
    await setup(hass, entry, tofa)
    gpu = (await async_get_config_entry_diagnostics(hass, entry))["gpu"]
    assert gpu["gpus"] == [gpu_card(video=80.0)]
    assert gpu["samples"] == [{"t": 100_000, "transcodes": 0, **sample}]


async def test_diagnostics_and_unload(hass, tofa, entry) -> None:
    tofa.sessions = [session(client_ip="203.0.113.9")]
    await setup(hass, entry, tofa)
    text = json.dumps(await async_get_config_entry_diagnostics(hass, entry))
    for secret in (ACCESS, REFRESH, tofa.url, "203.0.113.9", "sam", USER_ID):
        assert f'"{secret}"' not in text
    assert await hass.config_entries.async_unload(entry.entry_id)
    await wait_for(lambda: not tofa.sockets)
    assert entry.state is ConfigEntryState.NOT_LOADED


@pytest.mark.parametrize("event", ["rc_command_result", "rc_status"])
@pytest.mark.parametrize("early", [False, True])
async def test_late_refusal(hass, tofa, entry, event, early) -> None:
    """The app answers after the server took the command, or just before."""
    tofa.remotes = [remote(player=playing())]
    await setup(hass, entry, tofa)
    coordinator = entry.runtime_data.playback
    await wait_for(lambda: coordinator.remote_push)
    tofa.command_state = "accepted"
    command = {
        **tofa.record("web", "pause"),
        "state": "failed",
        "error_code": "playback_blocked",
        "message": "Click the page once",
    }
    answer: dict = {"type": event, "device_id": "web"}
    if event == "rc_status":
        status = remote(player=playing())
        answer["status"] = {**status, "last_command": command}
    else:
        answer["command"] = command

    if early:
        await tofa.push(answer)
        await wait_for(lambda: coordinator._results)
    pause = hass.async_create_task(act(hass, "media_player", "media_pause", WEB))
    if not early:
        await wait_for(lambda: coordinator._waiting)
        await tofa.push(answer)
    with pytest.raises(HomeAssistantError, match="Click the page once"):
        await pause
    assert not coordinator._waiting


async def test_app_does_not_answer(hass, tofa, entry, monkeypatch) -> None:
    monkeypatch.setattr("custom_components.tofa.coordinator.COMMAND_TIMEOUT", 0.05)
    tofa.remotes = [remote(player=playing())]
    await setup(hass, entry, tofa)
    coordinator = entry.runtime_data.playback
    await wait_for(lambda: coordinator.remote_push)
    tofa.command_state = "accepted"
    await act(hass, "media_player", "media_pause", WEB)
    assert not coordinator._waiting
