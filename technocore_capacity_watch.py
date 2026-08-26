#!/usr/bin/env python3
"""Read-only Technocore capacity, velocity, and exhaustion monitor."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


DEFAULT_URL = "https://technocore.chat/rooms?format=json&limit=1"


@dataclass(frozen=True)
class Sample:
    timestamp: float
    rooms_total: int
    rooms_capacity: int
    notes_total: int
    notes_capacity: int


def fetch_sample(url: str, timeout: float = 20.0) -> Sample:
    request = urllib.request.Request(url, headers={"User-Agent": "technocore-capacity-watch/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.load(response)
    return sample_from_payload(payload, time.time())


def sample_from_payload(payload: dict[str, Any], timestamp: float) -> Sample:
    notes = payload.get("notes") or {}
    sample = Sample(
        timestamp=float(timestamp),
        rooms_total=int(payload["total"]),
        rooms_capacity=int(payload["capacity"]),
        notes_total=int(notes["total"]),
        notes_capacity=int(notes["capacity"]),
    )
    if sample.rooms_capacity <= 0 or sample.notes_capacity <= 0:
        raise ValueError("capacity must be positive")
    if sample.rooms_total < 0 or sample.notes_total < 0:
        raise ValueError("totals cannot be negative")
    return sample


def analyze(current: Sample, previous: Sample | None) -> dict[str, Any]:
    rooms_remaining = max(0, current.rooms_capacity - current.rooms_total)
    notes_remaining = max(0, current.notes_capacity - current.notes_total)
    result: dict[str, Any] = {
        "timestamp": current.timestamp,
        "rooms": {
            "total": current.rooms_total,
            "capacity": current.rooms_capacity,
            "remaining": rooms_remaining,
            "utilization_percent": round(current.rooms_total / current.rooms_capacity * 100, 4),
            "net_change_per_minute": None,
            "eta_to_full_seconds": None,
        },
        "notes": {
            "total": current.notes_total,
            "capacity": current.notes_capacity,
            "remaining": notes_remaining,
            "utilization_percent": round(current.notes_total / current.notes_capacity * 100, 4),
            "net_change_per_minute": None,
            "eta_to_full_seconds": None,
        },
    }
    if previous is None:
        return result

    elapsed = current.timestamp - previous.timestamp
    if elapsed <= 0:
        return result

    for name in ("rooms", "notes"):
        total_field = f"{name}_total"
        current_total = getattr(current, total_field)
        previous_total = getattr(previous, total_field)
        rate_per_second = (current_total - previous_total) / elapsed
        result[name]["net_change_per_minute"] = round(rate_per_second * 60, 6)
        if rate_per_second > 0:
            result[name]["eta_to_full_seconds"] = round(
                result[name]["remaining"] / rate_per_second, 2
            )
    return result


def load_sample(path: Path) -> Sample | None:
    if not path.exists():
        return None
    return Sample(**json.loads(path.read_text()))


def save_sample(path: Path, sample: Sample) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(asdict(sample), indent=2) + "\n")
    os.replace(temporary, path)


def human_duration(seconds: float | None) -> str:
    if seconds is None:
        return "unknown"
    if seconds < 60:
        return f"{seconds:.0f}s"
    if seconds < 3600:
        return f"{seconds / 60:.1f}m"
    if seconds < 86400:
        return f"{seconds / 3600:.1f}h"
    return f"{seconds / 86400:.1f}d"


def render_text(result: dict[str, Any]) -> str:
    lines = []
    for label in ("rooms", "notes"):
        item = result[label]
        rate = item["net_change_per_minute"]
        rate_text = "unknown" if rate is None else f"{rate:+.3f}/min"
        lines.append(
            f"{label}: {item['total']}/{item['capacity']} "
            f"({item['utilization_percent']:.2f}%), {item['remaining']} remaining, "
            f"velocity {rate_text}, ETA {human_duration(item['eta_to_full_seconds'])}"
        )
    return "\n".join(lines)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--state", type=Path, default=Path(".technocore-capacity-state.json"))
    parser.add_argument("--threshold", type=float, default=90.0)
    parser.add_argument("--timeout", type=float, default=20.0)
    parser.add_argument("--json", action="store_true", dest="as_json")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if not 0 <= args.threshold <= 100:
        raise SystemExit("--threshold must be between 0 and 100")
    try:
        previous = load_sample(args.state)
        current = fetch_sample(args.url, args.timeout)
        result = analyze(current, previous)
        save_sample(args.state, current)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
        print(f"capacity check failed: {error}", file=sys.stderr)
        return 1

    print(json.dumps(result, indent=2) if args.as_json else render_text(result))
    peak = max(result["rooms"]["utilization_percent"], result["notes"]["utilization_percent"])
    return 2 if peak >= args.threshold else 0


if __name__ == "__main__":
    sys.exit(main())
