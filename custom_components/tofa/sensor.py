"""Sensors for the tofa server."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, override

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfInformation
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType

from .coordinator import (
    TofaConfigEntry,
    TofaLibraryCoordinator,
    TofaMetricsCoordinator,
    TofaPlayback,
    TofaPlaybackCoordinator,
)
from .entity import TofaServerEntity
from .gpu import gpu_cards, gpu_usage

PARALLEL_UPDATES = 0


def _percent(used: float | None, total: float | None) -> float | None:
    return used / total * 100 if used is not None and total else None


def _latest(metrics: dict[str, Any], key: str) -> Any:
    """Return a value from the newest sample."""
    sample: dict[str, Any] = max(metrics["history"], key=lambda s: s["t"], default={})
    return sample.get(key)


def _streams(data: TofaPlayback) -> dict[str, Any]:
    return {
        "streams": [
            {
                "user": session.get("username"),
                "profile": session.get("profile_name"),
                "title": session.get("media_title"),
                "device": session.get("device_name") or session.get("client_name"),
                "play_method": session.get("play_method"),
                "paused": bool(session.get("is_paused")),
            }
            for session in data.sessions.values()
        ]
    }


@dataclass(frozen=True, kw_only=True)
class TofaPlaybackSensorDescription(SensorEntityDescription):
    """Describes a sensor about current playback."""

    value_fn: Callable[[TofaPlayback], StateType]
    attributes_fn: Callable[[TofaPlayback], dict[str, Any]] | None = None


@dataclass(frozen=True, kw_only=True)
class TofaMetricsSensorDescription(SensorEntityDescription):
    """Describes a sensor about server health."""

    value_fn: Callable[[dict[str, Any]], StateType]
    attributes_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None


@dataclass(frozen=True, kw_only=True)
class TofaLibrarySensorDescription(SensorEntityDescription):
    """Describes a sensor about one library."""

    stat: str


PLAYBACK_SENSORS = (
    TofaPlaybackSensorDescription(
        key="active_streams",
        translation_key="active_streams",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: len(data.sessions),
        attributes_fn=_streams,
    ),
    TofaPlaybackSensorDescription(
        key="transcodes",
        translation_key="transcodes",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: sum(
            session.get("play_method") == "Transcode"
            for session in data.sessions.values()
        ),
    ),
)

METRICS_SENSORS = (
    TofaMetricsSensorDescription(
        key="cpu",
        translation_key="cpu",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=0,
        value_fn=lambda data: _latest(data, "cpu_total"),
    ),
    TofaMetricsSensorDescription(
        key="memory",
        translation_key="memory",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=0,
        value_fn=lambda data: _percent(
            _latest(data, "mem_used"), _latest(data, "mem_total")
        ),
    ),
    # With an API key the server leaves out what tells its disks apart, so there is
    # no stable way to have one sensor per disk.
    TofaMetricsSensorDescription(
        key="fullest_disk",
        translation_key="fullest_disk",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=0,
        value_fn=lambda data: max(
            (_percent(disk["used"], disk["total"]) or 0 for disk in data["disks"]),
            default=None,
        ),
    ),
)

GPU_SENSOR = TofaMetricsSensorDescription(
    key="gpu",
    translation_key="gpu",
    native_unit_of_measurement=PERCENTAGE,
    state_class=SensorStateClass.MEASUREMENT,
    entity_category=EntityCategory.DIAGNOSTIC,
    suggested_display_precision=0,
    value_fn=gpu_usage,
    attributes_fn=lambda data: {"cards": gpu_cards(data)},
)

LIBRARY_SENSORS = (
    TofaLibrarySensorDescription(
        key="items",
        translation_key="library_items",
        state_class=SensorStateClass.MEASUREMENT,
        stat="item_count",
    ),
    TofaLibrarySensorDescription(
        key="size",
        translation_key="library_size",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        suggested_unit_of_measurement=UnitOfInformation.GIGABYTES,
        suggested_display_precision=0,
        state_class=SensorStateClass.MEASUREMENT,
        stat="total_size_bytes",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TofaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors."""
    data = entry.runtime_data
    async_add_entities(
        TofaPlaybackSensor(entry, data.playback, description)
        for description in PLAYBACK_SENSORS
    )
    async_add_entities(
        TofaMetricsSensor(entry, data.metrics, description)
        for description in METRICS_SENSORS
    )

    gpu_added = False

    @callback
    def add_gpu() -> None:
        """Add the GPU sensor at the first reading.

        Not every server has a GPU that it can measure, and one that does may have no
        reading yet.
        """
        nonlocal gpu_added
        if not gpu_added and gpu_usage(data.metrics.data) is not None:
            gpu_added = True
            async_add_entities([TofaMetricsSensor(entry, data.metrics, GPU_SENSOR)])

    add_gpu()
    entry.async_on_unload(data.metrics.async_add_listener(add_gpu))

    known: set[str] = set()

    @callback
    def add_new() -> None:
        new = set(data.library.data.libraries) - known
        known.update(new)
        async_add_entities(
            TofaLibrarySensor(entry, library_id, description)
            for library_id in new
            for description in LIBRARY_SENSORS
        )

    add_new()
    entry.async_on_unload(data.library.async_add_listener(add_new))


class TofaPlaybackSensor(TofaServerEntity[TofaPlaybackCoordinator], SensorEntity):
    """A sensor about current playback."""

    _unrecorded_attributes = frozenset({"streams"})
    entity_description: TofaPlaybackSensorDescription

    def __init__(
        self,
        entry: TofaConfigEntry,
        coordinator: TofaPlaybackCoordinator,
        description: TofaPlaybackSensorDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(entry, coordinator, description.key)
        self.entity_description = description

    @property
    @override
    def native_value(self) -> StateType:
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.attributes_fn is None:
            return None
        return self.entity_description.attributes_fn(self.coordinator.data)


class TofaMetricsSensor(TofaServerEntity[TofaMetricsCoordinator], SensorEntity):
    """A sensor about server health."""

    _unrecorded_attributes = frozenset({"cards"})
    entity_description: TofaMetricsSensorDescription

    def __init__(
        self,
        entry: TofaConfigEntry,
        coordinator: TofaMetricsCoordinator,
        description: TofaMetricsSensorDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(entry, coordinator, description.key)
        self.entity_description = description

    @property
    @override
    def native_value(self) -> StateType:
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.attributes_fn is None:
            return None
        return self.entity_description.attributes_fn(self.coordinator.data)


class TofaLibrarySensor(TofaServerEntity[TofaLibraryCoordinator], SensorEntity):
    """A sensor about one library."""

    entity_description: TofaLibrarySensorDescription

    def __init__(
        self,
        entry: TofaConfigEntry,
        library_id: str,
        description: TofaLibrarySensorDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(
            entry, entry.runtime_data.library, f"{library_id}_{description.key}"
        )
        self.entity_description = description
        self._library_id = library_id
        name = self.coordinator.data.libraries[library_id]["name"]
        self._attr_translation_placeholders = {"library": name}

    @property
    @override
    def available(self) -> bool:
        return super().available and self._library_id in self.coordinator.data.libraries

    @property
    @override
    def native_value(self) -> StateType:
        stats = self.coordinator.data.libraries[self._library_id].get("stats") or {}
        return stats.get(self.entity_description.stat)
