"""Tests for choosing audio and subtitle tracks."""

import pytest

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .fake_server import playing, remote, session
from .test_init import WEB, act, setup, wait_for

AUDIO = "select.office_browser_audio_track"
SUBTITLES = "select.office_browser_subtitles"
ACTIONS = ["pause", "set_audio_track", "set_subtitle_track", "subtitles_off"]


def track(index: int, label: str | None = None, **extra) -> dict:
    return {"index": index, "label": label, "selected": False, **extra}


def with_tracks(**extra) -> dict:
    return playing(
        supported_actions=ACTIONS,
        audio_tracks=[
            track(0, "English", selected=True),
            track(3, "English"),
            track(4, language="jpn"),
            track(5),
        ],
        subtitle_tracks=[track(2, "English"), track(7, "off")],
        **extra,
    )


async def choose(hass, tofa, entity_id, option) -> dict:
    await act(hass, "select", "select_option", entity_id, option=option)
    return tofa.requests[-1][2]["command"]


async def test_choose_tracks(hass, tofa, entry) -> None:
    tofa.remotes = [remote(player=with_tracks())]
    await setup(hass, entry, tofa)
    audio, subtitles = hass.states.get(AUDIO), hass.states.get(SUBTITLES)
    assert audio.state == "English"
    assert audio.attributes["options"] == ["English", "English (2)", "jpn", "Track 4"]
    assert subtitles.state == "off"
    assert subtitles.attributes["options"] == ["off", "English", "off (2)"]

    assert await choose(hass, tofa, AUDIO, "English (2)") == {
        "action": "set_audio_track",
        "track_index": 3,
    }
    assert await choose(hass, tofa, SUBTITLES, "off (2)") == {
        "action": "set_subtitle_track",
        "track_index": 7,
    }
    assert await choose(hass, tofa, SUBTITLES, "off") == {"action": "subtitles_off"}
    with pytest.raises(ServiceValidationError):
        await choose(hass, tofa, AUDIO, "Klingon")
    tofa.command_state = "failed"
    with pytest.raises(HomeAssistantError, match="Player is busy"):
        await choose(hass, tofa, AUDIO, "jpn")

    # The app reports the new choice.
    player = with_tracks()
    player["subtitle_tracks"][0]["selected"] = True
    status = remote(player=player)
    await tofa.push({"type": "rc_status", "device_id": "web", "status": status})
    await wait_for(lambda: hass.states.get(SUBTITLES).state == "English")


async def test_nothing_to_choose(hass, tofa, entry) -> None:
    """One audio track and no subtitles: the app does not offer a choice."""
    tofa.remotes = [remote(player=playing(audio_tracks=[track(0, "English")]))]
    await setup(hass, entry, tofa)
    for entity_id in (AUDIO, SUBTITLES):
        assert hass.states.get(entity_id).state == "unavailable"

    status = remote(player=with_tracks())
    await tofa.push({"type": "rc_status", "device_id": "web", "status": status})
    await wait_for(lambda: hass.states.get(AUDIO).state == "English")
    await tofa.push({"type": "rc_device_offline", "device_id": "web"})
    await wait_for(lambda: hass.states.get(AUDIO).state == "unavailable")


async def test_only_for_controllable_apps(hass, tofa, entry) -> None:
    tofa.sessions = [session()]
    await setup(hass, entry, tofa)
    assert hass.states.async_entity_ids("media_player")
    assert not hass.states.async_entity_ids("select")

    # They arrive with the app, on the device of its player, and stay after that.
    await tofa.push({"type": "rc_status", "device_id": "web", "status": remote()})
    await wait_for(lambda: len(hass.states.async_entity_ids("select")) == 2)
    registry = er.async_get(hass)
    device_id = registry.async_get(AUDIO).device_id
    assert registry.async_get(SUBTITLES).device_id == device_id
    assert registry.async_get(WEB).device_id == device_id
    assert dr.async_get(hass).async_get(device_id).name == "Office browser"

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert len(hass.states.async_entity_ids("select")) == 2
    assert len(hass.states.async_entity_ids("media_player")) == 2


async def test_no_choices_with_a_key(hass, tofa, key_entry) -> None:
    tofa.sessions = [session()]
    await setup(hass, key_entry, tofa)
    assert not hass.states.async_entity_ids("select")
