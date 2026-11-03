"""Vrcholy heatmapy „Most replayed“ z yt-dlp metadat."""

from __future__ import annotations


def find_peaks(heatmap: list[dict] | None, n: int = 5, min_gap: float = 60.0,
               skip_intro: float = 10.0) -> list[tuple[float, float]]:
    """Vrátí až n vrcholů [(čas_vrcholu, hodnota)] seřazených podle hodnoty.

    Vrcholy musí být od sebe alespoň min_gap sekund, aby klipy nebyly duplicitní.
    Úplný začátek videa se ignoruje (bývá uměle vysoko kvůli autoplay).
    """
    if not heatmap:
        return []
    points = sorted(
        ((float(p["start_time"] + p["end_time"]) / 2, float(p["value"])) for p in heatmap
         if p.get("start_time") is not None and p.get("value") is not None),
        key=lambda x: -x[1],
    )
    peaks: list[tuple[float, float]] = []
    for t, v in points:
        if t < skip_intro:
            continue
        if all(abs(t - pt) >= min_gap for pt, _ in peaks):
            peaks.append((t, v))
        if len(peaks) >= n:
            break
    return peaks


def window(peak: float, duration: float, before: float = 15.0, after: float = 45.0) -> tuple[float, float]:
    """Okno kolem vrcholu (výchozí: 15 s před, 45 s po), oříznuté na délku videa."""
    start = max(0.0, peak - before)
    end = min(duration, peak + after) if duration else peak + after
    return start, end
