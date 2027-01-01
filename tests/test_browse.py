"""Tests for the media browser."""

import asyncio
import json
from pathlib import Path

from jsonschema import Draft202012Validator
import pytest

from homeassistant.exceptions import ServiceValidationError

from .fake_server import (
    EPISODE_IDS,
    FILE_ID,
    LIBRARY_ID,
    MEDIA_ID,
    SEASON_IDS,
    SHOW_ID,
    episode,
    remote,
    started,
    summary,
)
from .test_init import WEB, act, setup


@pytest.fixture
async def ask(hass, tofa, entry, hass_ws_client):
    """Return a function that browses or searches like the frontend."""
    tofa.remotes = [remote()]
    await setup(hass, entry, tofa)
    client = await hass_ws_client(hass)

    async def send(content_type=None, content_id=None, command="browse_media", **extra):
        message = {"type": f"media_player/{command}", "entity_id": WEB, **extra}
        if content_type:
            message["media_content_type"] = content_type
            message["media_content_id"] = content_id
        await client.send_json_auto_id(message)
        return await client.receive_json()

    return send


def titles(answer) -> list[str]:
    return [child["title"] for child in answer["result"]["children"]]


async def play(hass, tofa, media_type, media_id) -> dict:
    media = {"media_content_type": media_type, "media_content_id": media_id}
    await act(hass, "media_player", "play_media", WEB, media=media)
    return tofa.requests[-1][2]["command"]


@pytest.mark.parametrize(
    ("schema", "value"),
    [
        ("MediaSummary", summary(MEDIA_ID, "The Matrix")),
        ("ContinueWatchingItem", started()),
        ("Episode", episode(1)),
    ],
)
def test_fake_matches_spec(schema, value) -> None:
    path = Path(__file__).parent.parent / "docs" / "api-spec.json"
    spec = json.loads(path.read_text())
    Draft202012Validator(
        {"$ref": f"#/components/schemas/{schema}", "components": spec["components"]}
    ).validate(value)


async def test_walk_to_an_episode(hass, tofa, ask) -> None:
    root = await ask()
    assert titles(root) == ["Continue watching", "Movies"]
    library = await ask("library", LIBRARY_ID)
    # Three titles in pages of two, in the order of their sort titles.
    assert titles(library) == [
        "The Expanse (1999)",
        "The Matrix (1999)",
        "Zodiac (1999)",
    ]
    show, film, bare = library["result"]["children"]
    assert show["can_expand"]
    assert not film["can_expand"]
    assert bare["thumbnail"] is None

    seasons = await ask(show["media_content_type"], show["media_content_id"])
    # The season without files is not there.
    assert titles(seasons) == ["Specials", "Season 1"]
    season = seasons["result"]["children"][1]
    episodes = await ask(season["media_content_type"], season["media_content_id"])
    assert episodes["result"]["title"] == "The Expanse - Season 1"
    assert titles(episodes) == ["1. Part 1", "Episode 2"]

    last = episodes["result"]["children"][1]
    assert await play(
        hass, tofa, last["media_content_type"], last["media_content_id"]
    ) == {"action": "play_item", "media_id": SHOW_ID, "episode_id": EPISODE_IDS[2]}


async def test_continue_watching_resumes(hass, tofa, ask) -> None:
    film = started(media_id=MEDIA_ID, episode_id=None, title="Dune")
    tofa.started = [started(), film]
    answer = await ask("continue", "continue")
    assert titles(answer) == ["The Expanse - S02E04 - Godspeed", "Dune"]
    for child, ids in zip(
        answer["result"]["children"],
        ({"media_id": SHOW_ID, "episode_id": EPISODE_IDS[1]}, {"media_id": MEDIA_ID}),
        strict=True,
    ):
        where = child["media_content_type"], child["media_content_id"]
        command = {"action": "play_item", **ids}
        tofa.started = [started(), film]
        assert await play(hass, tofa, *where) == {
            **command,
            "resume_ticks": 600_000_000,
        }
        # It was finished elsewhere in the meantime.
        tofa.started = []
        assert await play(hass, tofa, *where) == command


async def test_play_show_and_season(hass, tofa, ask) -> None:
    season = f"{SHOW_ID}/{SEASON_IDS[1]}"
    first = {"action": "play_item", "media_id": SHOW_ID, "episode_id": EPISODE_IDS[1]}
    # Never started: the first episode, not the specials.
    assert await play(hass, tofa, "tvshow", SHOW_ID) == first
    assert await play(hass, tofa, "season", season) == first

    tofa.show["next_up"] = {
        "episode_id": EPISODE_IDS[2],
        "season_id": SEASON_IDS[1],
        "kind": "resume",
        "position_ms": 1000,
    }
    assert await play(hass, tofa, "tvshow", SHOW_ID) == {
        **first,
        "episode_id": EPISODE_IDS[2],
        "resume_ticks": 10_000_000,
    }
    with pytest.raises(ServiceValidationError, match="nothing to play"):
        await play(hass, tofa, "season", f"{SHOW_ID}/{SEASON_IDS[2]}")


async def test_search(tofa, ask) -> None:
    async def found(*where, **extra) -> list[str]:
        answer = await ask(*where, command="search_media", **extra)
        return [item["title"] for item in answer["result"]["result"]]

    assert await found(search_query="the") == [
        "The Matrix (1999)",
        "The Expanse (1999)",
    ]
    assert "library_id" not in tofa.queries[-1]
    assert await found("library", LIBRARY_ID, search_query="zod") == ["Zodiac (1999)"]
    assert tofa.queries[-1]["library_id"] == LIBRARY_ID
    assert await found(search_query="the", media_filter_classes=["movie"]) == [
        "The Matrix (1999)"
    ]


@pytest.mark.parametrize(
    ("content_type", "content_id", "error"),
    [
        ("library", "../system/info", "Not a tofa id"),
        ("library", FILE_ID, "library does not exist"),
        ("tvshow", "x", "Not a tofa id"),
        ("season", f"{SHOW_ID}/{SEASON_IDS[2]}", "season does not exist"),
        ("movie", MEDIA_ID, "Nothing to browse"),
        ("tvshow", MEDIA_ID, "Could not read the tofa library: not_found"),
    ],
)
async def test_browse_errors(ask, content_type, content_id, error) -> None:
    answer = await ask(content_type, content_id)
    assert not answer["success"]
    assert error in answer["error"]["message"]


async def test_posters(hass, tofa, ask, hass_client_no_auth) -> None:
    library = await ask("library", LIBRARY_ID)
    url = library["result"]["children"][0]["thumbnail"]
    client = await hass_client_no_auth()
    answers = await asyncio.gather(*(client.get(url) for _ in range(5)))
    assert [await answer.read() for answer in answers] == [b"poster"] * 5
    # One short-lived token serves them all.
    assert tofa.image_tokens == 1
    sent = len(tofa.requests)
    for bad in ("..%2F..%2Fsystem", "x"):
        assert (await client.get(url.replace(SHOW_ID, bad))).status in (400, 404)
    assert len(tofa.requests) == sent


async def test_season_and_episode_pictures(
    tofa, entry, ask, hass_client_no_auth
) -> None:
    season = tofa.show["seasons"][1]
    season["poster_path"] = "images/seasons/one.jpg"
    season["episodes"][0]["still_path"] = "/cache/images/stills/part-1.jpg"
    season["episodes"][1]["still_path"] = "images/stills/gone.jpg"
    client = await hass_client_no_auth()

    async def pictures(answer) -> list[bytes]:
        urls = [child["thumbnail"] for child in answer["result"]["children"]]
        return [await (await client.get(url)).read() for url in urls]

    # Without a picture of its own, or when that is gone, it is the show's poster.
    assert await pictures(await ask("tvshow", SHOW_ID)) == [b"poster", b"one.jpg"]
    answer = await ask("season", f"{SHOW_ID}/{SEASON_IDS[1]}")
    assert await pictures(answer) == [b"part-1.jpg", b"poster"]
    assert ("GET", "/cache/images/stills/part-1.jpg", None) in tofa.requests

    # The address of a picture can not be used to read anything else.
    url = answer["result"]["children"][0]["thumbnail"].split("&media_image_id=")[0]
    for bad in (
        "../api/v1/system/info",
        "images/../../api/v1/system/info",
        "..",
        "http://example.com/a.jpg",
        "//example.com/a.jpg",
        "a.jpg?x=1",
        "%2e%2e/api",
    ):
        sent = len(tofa.requests)
        assert await entry.runtime_data.client.picture(bad, 300) is None
        assert len(tofa.requests) == sent
        # Home Assistant turns some of these away before they reach us.
        answer = await client.get(url, params={"media_image_id": bad})
        assert answer.status == 400 or await answer.read() == b"poster"
        assert {path for _, path, _ in tofa.requests[sent:]} <= {
            f"artwork/{SHOW_ID}/poster"
        }
