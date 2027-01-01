"""Audio and subtitle tracks of tofa players."""

from typing import Any, override

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import TofaConfigEntry
from .entity import TofaDeviceEntity, follow_devices

PARALLEL_UPDATES = 0

AUDIO = "audio_track"
SUBTITLES = "subtitles"
OFF = "off"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TofaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add track choices for each app that can be controlled."""
    playback = entry.runtime_data.playback
    for entity_type in (TofaAudioSelect, TofaSubtitleSelect):

        def add(new: set[str], kind: type[TofaTrackSelect] = entity_type) -> None:
            async_add_entities(kind(entry, device_id) for device_id in new)

        follow_devices(
            entry,
            "select",
            f"_{entity_type.key}",
            lambda: set(playback.data.devices),
            add,
        )


class TofaTrackSelect(TofaDeviceEntity, SelectEntity):
    """Chooses a track of what is playing."""

    key: str
    action: str
    field: str

    def __init__(self, entry: TofaConfigEntry, device_id: str) -> None:
        """Initialize the choice."""
        super().__init__(entry, device_id, f"_{self.key}")
        self._attr_translation_key = self.key

    @property
    def _tracks(self) -> dict[str, dict[str, Any]]:
        """Return the tracks by a name that is unique among them."""
        result: dict[str, dict[str, Any]] = {}
        for number, track in enumerate((self._player or {}).get(self.field) or [], 1):
            label = track.get("label") or track.get("language") or f"Track {number}"
            name, count = label, 1
            while name in result or name == OFF:
                count += 1
                name = f"{label} ({count})"
            result[name] = track
        return result

    @property
    @override
    def available(self) -> bool:
        """Return whether the app lets us choose right now."""
        return super().available and self.action in self._actions

    @property
    @override
    def options(self) -> list[str]:
        return list(self._tracks)

    @property
    @override
    def current_option(self) -> str | None:
        return next(
            (name for name, track in self._tracks.items() if track.get("selected")),
            None,
        )

    @override
    async def async_select_option(self, option: str) -> None:
        await self._command(self.action, track_index=self._tracks[option]["index"])


class TofaAudioSelect(TofaTrackSelect):
    """Chooses the audio track."""

    key = AUDIO
    action = "set_audio_track"
    field = "audio_tracks"


class TofaSubtitleSelect(TofaTrackSelect):
    """Chooses the subtitles, or none."""

    key = SUBTITLES
    action = "set_subtitle_track"
    field = "subtitle_tracks"

    @property
    @override
    def options(self) -> list[str]:
        return [OFF, *super().options]

    @property
    @override
    def current_option(self) -> str | None:
        return super().current_option or OFF

    @override
    async def async_select_option(self, option: str) -> None:
        if option == OFF:
            await self._command("subtitles_off")
        else:
            await super().async_select_option(option)
