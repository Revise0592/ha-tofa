"""Browse and search the libraries of a tofa server."""

from collections.abc import Callable
from typing import Any
import uuid

from homeassistant.components.media_player import (
    BrowseError,
    BrowseMedia,
    MediaClass,
    MediaType,
    SearchMedia,
    SearchMediaQuery,
)

from .api import TofaClient

LIBRARY = "library"
CONTINUE = "continue"
# A title from "Continue watching". Playing it picks up where the viewer stopped.
RESUME = "resume"

SEARCH_LIMIT = 50

# Makes the address of a picture from a content type, the id of a title, and the
# server's path of a picture to use instead of the title's poster.
type Picture = Callable[[str, str, str | None], str]


def split_id(content_id: str) -> list[str]:
    """Return the ids in a content id such as `show/episode`.

    They become part of a request's path, so nothing but ids may pass.
    """
    parts = content_id.split("/")
    try:
        return [str(uuid.UUID(part)) for part in parts]
    except ValueError as err:
        raise BrowseError(f"Not a tofa id: {content_id}") from err


async def browse(
    client: TofaClient, picture: Picture, content_type: str | None, content_id: str
) -> BrowseMedia:
    """Return a folder and what is in it."""
    if not content_type or not content_id:
        return await _root(client)
    if content_type == CONTINUE:
        return _folder(
            "Continue watching",
            CONTINUE,
            CONTINUE,
            [_started(item, picture) for item in await client.continue_watching()],
        )
    ids = split_id(content_id)
    if content_type == LIBRARY:
        return await _library(client, picture, ids[0])
    if content_type in (MediaType.TVSHOW, MediaType.SEASON):
        return await _show(client, picture, *ids[:2])
    raise BrowseError(f"Nothing to browse in {content_type} {content_id}")


async def search(
    client: TofaClient, picture: Picture, query: SearchMediaQuery
) -> SearchMedia:
    """Search titles, in one library or in all of them."""
    library_id = None
    if query.media_content_type == LIBRARY and query.media_content_id:
        library_id = split_id(query.media_content_id)[0]
    titles, _ = await client.titles(
        library_id=library_id, query=query.search_query, limit=SEARCH_LIMIT
    )
    found = [_title(item, picture) for item in titles]
    if classes := query.media_filter_classes:
        found = [item for item in found if item.media_class in classes]
    return SearchMedia(result=found)


async def resolve(
    client: TofaClient, media_type: str, media_id: str
) -> dict[str, Any] | None:
    """Return the play command for something picked in the browser.

    Return None for a plain title, which needs no lookup.
    """
    if media_type == RESUME:
        ids = split_id(media_id)
        for item in await client.continue_watching():
            if _started_id(item) == "/".join(ids):
                return _command(item, item["media_id"])
        return dict(zip(("media_id", "episode_id"), ids, strict=False))
    if media_type == MediaType.EPISODE and "/" in media_id:
        return dict(zip(("media_id", "episode_id"), split_id(media_id), strict=False))
    if media_type not in (MediaType.TVSHOW, MediaType.SEASON):
        return None
    show_id, *season_id = split_id(media_id)
    show = await client.title(show_id)
    seasons = _seasons(show)
    source = show
    if season_id:
        seasons = [season for season in seasons if season["id"] == season_id[0]]
        source = seasons[0] if seasons else {}
    if next_up := source.get("next_up"):
        return _command(next_up, show_id)
    # Specials come first in the list, but are not where a show starts.
    for season in sorted(seasons, key=lambda season: season["season_number"] == 0):
        for episode in _episodes(season):
            return {"media_id": show_id, "episode_id": episode["id"]}
    raise BrowseError("There is no episode to play")


def _command(item: dict[str, Any], media_id: str) -> dict[str, Any]:
    """Return the play command for an item that may have been started."""
    command: dict[str, Any] = {"media_id": media_id}
    if item.get("episode_id"):
        command["episode_id"] = item["episode_id"]
    if item["kind"] == "resume" and item.get("position_ms"):
        # Ticks are 100 nanoseconds.
        command["resume_ticks"] = item["position_ms"] * 10_000
    return command


async def _root(client: TofaClient) -> BrowseMedia:
    folders = [
        BrowseMedia(
            title=title,
            media_class=MediaClass.DIRECTORY,
            media_content_type=content_type,
            media_content_id=content_id,
            can_play=False,
            can_expand=True,
            can_search=content_type == LIBRARY,
        )
        for title, content_type, content_id in [
            ("Continue watching", CONTINUE, CONTINUE),
            *(
                (library["name"], LIBRARY, library["id"])
                for library in await client.visible_libraries()
            ),
        ]
    ]
    return _folder("tofa", "root", "", folders, can_search=True)


async def _library(
    client: TofaClient, picture: Picture, library_id: str
) -> BrowseMedia:
    name = next(
        (
            library["name"]
            for library in await client.visible_libraries()
            if library["id"] == library_id
        ),
        None,
    )
    if name is None:
        raise BrowseError("This library does not exist")
    titles, total = await client.titles(library_id=library_id)
    titles.sort(key=lambda item: (item.get("sort_title") or item["title"]).casefold())
    return _folder(
        name,
        LIBRARY,
        library_id,
        [_title(item, picture) for item in titles],
        can_search=True,
        not_shown=max(0, total - len(titles)),
    )


async def _show(
    client: TofaClient, picture: Picture, show_id: str, season_id: str | None = None
) -> BrowseMedia:
    show = await client.title(show_id)
    seasons = _seasons(show)

    def art(path: str | None) -> str | None:
        """Return a picture of a season or episode, or else the show's poster."""
        if not path and not show.get("poster_path"):
            return None
        return picture(MediaType.TVSHOW, show_id, path)

    if season_id is None:
        return BrowseMedia(
            title=show["title"],
            media_class=MediaClass.TV_SHOW,
            media_content_type=MediaType.TVSHOW,
            media_content_id=show_id,
            can_play=True,
            can_expand=True,
            thumbnail=art(None),
            children_media_class=MediaClass.SEASON,
            children=[
                _season(show_id, season, art(season.get("poster_path")))
                for season in seasons
            ],
        )
    for season in seasons:
        if season["id"] == season_id:
            result = _season(show_id, season, art(season.get("poster_path")))
            result.title = f"{show['title']} - {result.title}"
            result.children_media_class = MediaClass.EPISODE
            result.children = [
                BrowseMedia(
                    title=_numbered(episode),
                    media_class=MediaClass.EPISODE,
                    media_content_type=MediaType.EPISODE,
                    media_content_id=f"{show_id}/{episode['id']}",
                    can_play=True,
                    can_expand=False,
                    thumbnail=art(episode.get("still_path")),
                )
                for episode in _episodes(season)
            ]
            return result
    raise BrowseError("This season does not exist")


def _seasons(show: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the seasons that have something to play."""
    return [season for season in show.get("seasons") or [] if _episodes(season)]


def _episodes(season: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the episodes that have a file. The list also has missing ones."""
    return [
        episode
        for episode in season["episodes"]
        if any(file["available"] for file in episode["files"])
    ]


def _season(show_id: str, season: dict[str, Any], poster: str | None) -> BrowseMedia:
    number = season["season_number"]
    return BrowseMedia(
        title=season.get("title") or (f"Season {number}" if number else "Specials"),
        media_class=MediaClass.SEASON,
        media_content_type=MediaType.SEASON,
        media_content_id=f"{show_id}/{season['id']}",
        can_play=True,
        can_expand=True,
        thumbnail=poster,
    )


def _numbered(episode: dict[str, Any]) -> str:
    """Return a title such as `4. Godspeed`, or `4-5. Pilot` for a double episode."""
    number = str(episode["episode_number"])
    if last := episode.get("episode_number_end"):
        number += f"-{last}"
    title = episode.get("title")
    return f"{number}. {title}" if title else f"Episode {number}"


def _title(item: dict[str, Any], picture: Picture) -> BrowseMedia:
    """Return a film or show from a list of titles."""
    media_class, media_type = {
        "tv": (MediaClass.TV_SHOW, MediaType.TVSHOW),
        "movie": (MediaClass.MOVIE, MediaType.MOVIE),
    }.get(item["media_type"], (MediaClass.VIDEO, MediaType.VIDEO))
    year = (item.get("release_date") or "")[:4]
    return BrowseMedia(
        title=f"{item['title']} ({year})" if year else item["title"],
        media_class=media_class,
        media_content_type=media_type,
        media_content_id=item["id"],
        can_play=True,
        can_expand=media_type == MediaType.TVSHOW,
        thumbnail=(
            picture(media_type, item["id"], None) if item.get("poster_path") else None
        ),
    )


def _started_id(item: dict[str, Any]) -> str:
    """Return the content id of a "Continue watching" item."""
    if item.get("episode_id"):
        return f"{item['media_id']}/{item['episode_id']}"
    return item["media_id"]


def _started(item: dict[str, Any], picture: Picture) -> BrowseMedia:
    """Return an item of "Continue watching"."""
    title = item["title"]
    if item.get("episode_id"):
        season, number = item.get("season_number"), item.get("episode_number")
        if season is not None and number is not None:
            title += f" - S{season:02}E{number:02}"
        if item.get("episode_title"):
            title += f" - {item['episode_title']}"
    return BrowseMedia(
        title=title,
        media_class=MediaClass.EPISODE if item.get("episode_id") else MediaClass.MOVIE,
        media_content_type=RESUME,
        media_content_id=_started_id(item),
        can_play=True,
        can_expand=False,
        thumbnail=(
            picture(RESUME, item["media_id"], None) if item.get("poster_path") else None
        ),
    )


def _folder(
    title: str,
    content_type: str,
    content_id: str,
    children: list[BrowseMedia],
    **kwargs: Any,
) -> BrowseMedia:
    return BrowseMedia(
        title=title,
        media_class=MediaClass.DIRECTORY,
        media_content_type=content_type,
        media_content_id=content_id,
        can_play=False,
        can_expand=True,
        children=children,
        **kwargs,
    )
