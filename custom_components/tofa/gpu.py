"""Work out GPU usage from the server's health data."""

from collections.abc import Iterable
from typing import Any

from .const import METRICS_INTERVAL


def recent_samples(metrics: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the samples taken since about the last poll, newest first.

    Goes by their time in milliseconds, not by `cadence_secs`: the server takes fewer
    samples while nobody asks for them.
    """
    samples = sorted(metrics["history"], key=lambda s: s["t"], reverse=True)
    window = METRICS_INTERVAL.total_seconds() * 1000
    return [sample for sample in samples if sample["t"] > samples[0]["t"] - window]


def _mean(values: Iterable[float | None]) -> float | None:
    known = [value for value in values if value is not None]
    return sum(known) / len(known) if known else None


def gpu_cards(metrics: dict[str, Any]) -> list[dict[str, Any]]:
    """Return each card with the average load of its engines.

    Transcoding comes in bursts, so one sample says little. The server's own list of
    cards is empty at times, also while its samples have them.
    """
    details = {card["id"]: card for card in metrics.get("gpus") or []}
    readings: dict[str, list[dict[str, Any]]] = {}
    for sample in recent_samples(metrics):
        for item in sample.get("gpus") or []:
            readings.setdefault(item["id"], []).append(item)
    for card_id, card in details.items():
        readings.setdefault(card_id, [card])

    # Older servers describe one card here, without its id.
    single = (metrics.get("gpu") or {}) if len(readings) == 1 else {}
    result = []
    for card_id, items in sorted(readings.items()):
        card = details.get(card_id, {})
        busy = [item["busy"] for item in items]
        engines = {
            engine: round(load, 1)
            for engine in sorted({key for item in busy for key in item})
            if (load := _mean(item.get(engine) for item in busy)) is not None
        }
        result.append(
            {
                "name": card.get("name") or single.get("name"),
                "engines": engines,
                "vram_used": items[0].get("vram_used"),
                "vram_total": card.get("vram_total") or single.get("mem_total"),
                "temperature": items[0].get("temperature"),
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
