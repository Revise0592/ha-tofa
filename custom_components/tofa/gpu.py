"""Work out GPU usage from the server's health data."""

from collections.abc import Iterable
from typing import Any

from .const import METRICS_INTERVAL


def recent_samples(metrics: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the samples taken since about the last poll, newest first."""
    cadence = metrics.get("cadence_secs") or METRICS_INTERVAL.total_seconds()
    count = max(1, round(METRICS_INTERVAL.total_seconds() / cadence))
    return sorted(metrics["history"], key=lambda s: s["t"], reverse=True)[:count]


def _mean(values: Iterable[float | None]) -> float | None:
    known = [value for value in values if value is not None]
    return sum(known) / len(known) if known else None


def gpu_cards(metrics: dict[str, Any]) -> list[dict[str, Any]]:
    """Return each card with the average load of its engines.

    Transcoding comes in bursts, so one sample says little.
    """
    samples = recent_samples(metrics)
    result = []
    for card in metrics.get("gpus") or []:
        busy = [
            item["busy"]
            for sample in samples
            for item in sample.get("gpus") or []
            if item["id"] == card["id"]
        ] or [card["busy"]]
        engines = {
            engine: round(load, 1)
            for engine in sorted({key for item in busy for key in item})
            if (load := _mean(item.get(engine) for item in busy)) is not None
        }
        result.append(
            {
                "name": card["name"],
                "engines": engines,
                "vram_used": card["vram_used"],
                "vram_total": card["vram_total"],
                "temperature": card["temperature"],
            }
        )
    return result


def gpu_usage(metrics: dict[str, Any]) -> float | None:
    """Return the load of the busiest engine of the busiest card.

    A card can encode at full speed while its overall load is near zero. Servers that
    do not report engines have one number, which may miss that.
    """
    loads = [load for card in gpu_cards(metrics) for load in card["engines"].values()]
    if loads:
        return max(loads)
    return _mean(sample.get("gpu_util") for sample in recent_samples(metrics))
