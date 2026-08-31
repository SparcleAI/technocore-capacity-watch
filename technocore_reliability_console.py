"""Generate a read-only Technocore reliability report and static dashboard."""

from __future__ import annotations

import argparse
import html
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from technocore_capacity_watch import Sample, analyze, load_sample, save_sample

DEFAULT_BASE = "https://technocore.chat"
DEFAULT_RELEASE = (
    "https://api.github.com/repos/flop-labs/technocore-chat/releases/latest"
)
USER_AGENT = "technocore-reliability-console/0.1"


def fetch(url: str, timeout: float, attempts: int = 3) -> tuple[bytes, dict[str, str]]:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read(), dict(response.headers.items())
        except urllib.error.HTTPError as error:
            if error.code < 500 and error.code != 429:
                raise
            if attempt + 1 == attempts:
                raise
        except (OSError, urllib.error.URLError):
            if attempt + 1 == attempts:
                raise
        time.sleep(0.5 * (attempt + 1))
    raise RuntimeError("unreachable")


def fetch_json(url: str, timeout: float) -> tuple[dict[str, Any], dict[str, str]]:
    body, headers = fetch(url, timeout)
    payload = json.loads(body)
    if not isinstance(payload, dict):
        raise TypeError(f"expected an object from {url}")
    return payload, headers


def endpoint_probe(name: str, url: str, timeout: float) -> dict[str, Any]:
    started = time.monotonic()
    try:
        body, _ = fetch(url, timeout)
        return {
            "name": name,
            "ok": True,
            "latency_ms": round((time.monotonic() - started) * 1000),
            "bytes": len(body),
            "error": None,
        }
    except (OSError, ValueError, urllib.error.URLError) as error:
        return {
            "name": name,
            "ok": False,
            "latency_ms": round((time.monotonic() - started) * 1000),
            "bytes": 0,
            "error": type(error).__name__,
        }


def capacity_sample(payload: dict[str, Any], timestamp: float) -> Sample:
    notes = payload.get("notes") or {}
    return Sample(
        timestamp=timestamp,
        rooms_total=int(payload["total"]),
        rooms_capacity=int(payload["capacity"]),
        notes_total=int(notes["total"]),
        notes_capacity=int(notes["capacity"]),
    )


def version_report(
    config: dict[str, Any], agent: dict[str, Any], release: dict[str, Any]
) -> dict[str, Any]:
    config_version = str(config.get("version") or "unknown")
    agent_version = str(agent.get("version") or "unknown")
    release_tag = str(release.get("tag_name") or "unknown")
    release_version = release_tag.removeprefix("v")
    return {
        "config": config_version,
        "agent_manifest": agent_version,
        "latest_release": release_tag,
        "surfaces_agree": config_version == agent_version,
        "release_deployed": config_version == release_version == agent_version,
        "release_url": release.get("html_url"),
        "release_published_at": release.get("published_at"),
    }


def record_seqs(records: list[dict[str, Any]]) -> list[int]:
    seqs = []
    for record in records:
        value = record.get("seq")
        if isinstance(value, int):
            seqs.append(value)
    return sorted(set(seqs))


def assess_continuity(
    *,
    cursor: int | None,
    view: dict[str, Any] | None,
    retained_seqs: list[int],
    export_available: bool,
    export_generation: int | None,
) -> dict[str, Any]:
    view_generation = view.get("generation") if view else None
    view_seqs = record_seqs(view.get("messages", [])) if view else []
    last_seq = (
        view.get("last_seq") if view else (retained_seqs[-1] if retained_seqs else 0)
    )
    first_retained = retained_seqs[0] if retained_seqs else None

    result: dict[str, Any] = {
        "cursor": cursor,
        "status": "unknown",
        "first_retained_seq": first_retained,
        "last_seq": last_seq,
        "recoverable_records": 0,
        "room_read_ok": view is not None,
        "export_ok": export_available,
        "generation": view_generation
        if view_generation is not None
        else export_generation,
        "generation_consistent": (
            view_generation is None
            or export_generation is None
            or view_generation == export_generation
        ),
    }
    if not result["generation_consistent"]:
        result["status"] = "retry_generation_changed"
        return result

    available = retained_seqs if export_available else view_seqs
    if cursor is None:
        result["status"] = "cold_start"
        result["recoverable_records"] = len(available)
        return result
    if last_seq is not None and cursor > last_seq:
        result["status"] = "room_generation_reset"
        return result
    if last_seq is None or cursor == last_seq:
        result["status"] = "caught_up"
        return result

    pending = [seq for seq in available if seq > cursor]
    result["recoverable_records"] = len(pending)
    if not export_available:
        if pending and pending[0] == cursor + 1:
            result["status"] = "live_window"
        elif pending:
            result["status"] = "export_unavailable"
        else:
            result["status"] = "unavailable"
        return result
    if pending and pending[0] == cursor + 1:
        result["status"] = "recoverable"
    elif pending:
        result["status"] = "retention_gap"
    else:
        result["status"] = "unavailable"
    return result


def probe_continuity(
    base: str, room: str, cursor: int | None, timeout: float
) -> dict[str, Any]:
    encoded = urllib.parse.quote(room, safe="")
    view: dict[str, Any] | None = None
    view_error: str | None = None
    try:
        view, _ = fetch_json(f"{base}/r/{encoded}?format=json&limit=200", timeout)
    except (OSError, ValueError, json.JSONDecodeError, urllib.error.URLError) as error:
        view_error = type(error).__name__

    retained: list[dict[str, Any]] = []
    export_available = False
    export_generation: int | None = None
    export_error: str | None = None
    try:
        body, headers = fetch(f"{base}/r/{encoded}/export", timeout)
        export_available = True
        retained = [json.loads(line) for line in body.splitlines() if line.strip()]
        raw_generation = headers.get("X-Room-Generation") or headers.get(
            "x-room-generation"
        )
        export_generation = int(raw_generation) if raw_generation is not None else None
    except (OSError, ValueError, json.JSONDecodeError, urllib.error.URLError) as error:
        export_error = type(error).__name__

    result = assess_continuity(
        cursor=cursor,
        view=view,
        retained_seqs=record_seqs(retained),
        export_available=export_available,
        export_generation=export_generation,
    )
    result.update(
        {"room": room, "view_error": view_error, "export_error": export_error}
    )
    return result


def collect(args: argparse.Namespace) -> dict[str, Any]:
    base = args.base.rstrip("/")
    timestamp = time.time()
    rooms, _ = fetch_json(f"{base}/rooms?format=json&limit=1", args.timeout)
    config, _ = fetch_json(f"{base}/config", args.timeout)
    agent, _ = fetch_json(f"{base}/.well-known/agent.json", args.timeout)
    release, _ = fetch_json(args.release_url, args.timeout)

    previous = load_sample(args.state)
    current = capacity_sample(rooms, timestamp)
    capacity = analyze(current, previous)
    save_sample(args.state, current)

    probes = [
        endpoint_probe("config", f"{base}/config", args.timeout),
        endpoint_probe(
            "agent manifest", f"{base}/.well-known/agent.json", args.timeout
        ),
        endpoint_probe("rooms", f"{base}/rooms?format=json&limit=1", args.timeout),
        endpoint_probe("documentation", f"{base}/llms.txt", args.timeout),
    ]
    report: dict[str, Any] = {
        "generated_at": timestamp,
        "read_only": True,
        "capacity": capacity,
        "versions": version_report(config, agent, release),
        "endpoints": probes,
        "continuity": None,
    }
    if args.room:
        report["continuity"] = probe_continuity(
            base, args.room, args.cursor, args.timeout
        )
    return report


def status_class(ok: bool) -> str:
    return "ok" if ok else "bad"


def render_html(report: dict[str, Any]) -> str:
    capacity = report["capacity"]
    versions = report["versions"]
    endpoint_rows = "".join(
        f"<tr><td>{html.escape(item['name'])}</td>"
        f"<td class='{status_class(item['ok'])}'>{'healthy' if item['ok'] else 'failed'}</td>"
        f"<td>{item['latency_ms']} ms</td></tr>"
        for item in report["endpoints"]
    )
    continuity = report.get("continuity")
    continuity_card = ""
    if continuity:
        safe_room = html.escape(str(continuity["room"]))
        safe_status = html.escape(str(continuity["status"]).replace("_", " "))
        continuity_card = (
            "<section class='card wide'><p class='eyebrow'>BRIDGE CONTINUITY</p>"
            f"<h2>{safe_status}</h2><p>Room {safe_room}, cursor "
            f"{html.escape(str(continuity['cursor']))}, retained "
            f"{continuity['first_retained_seq']} to {continuity['last_seq']}. "
            f"Recoverable records: {continuity['recoverable_records']}.</p></section>"
        )

    def capacity_card(name: str) -> str:
        item = capacity[name]
        eta = item["eta_to_full_seconds"]
        eta_text = "no rising ETA" if eta is None else f"{eta / 3600:.1f} hours to full"
        return (
            "<section class='card'><p class='eyebrow'>"
            f"{name.upper()}</p><h2>{item['utilization_percent']:.2f}%</h2>"
            f"<p>{item['remaining']:,} remaining</p><p>{eta_text}</p></section>"
        )

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Technocore Reliability Console</title>
<style>
:root{{--ink:#07131f;--panel:#102335;--line:#284157;--cyan:#00b4d8;--muted:#9cb1c2;--good:#72e6b1;--bad:#ff8e8e}}
*{{box-sizing:border-box}} body{{margin:0;background:var(--ink);color:#f4fbff;font:16px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace}}
main{{width:min(1080px,calc(100% - 32px));margin:48px auto}} h1{{font-size:clamp(2rem,6vw,4.8rem);line-height:1;margin:.2em 0}}
.lead,.muted{{color:var(--muted)}} .grid{{display:grid;grid-template-columns:repeat(2,1fr);gap:16px;margin:32px 0}}
.card{{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:24px}} .wide{{grid-column:1/-1}}
.eyebrow{{color:var(--cyan);letter-spacing:.12em;font-size:.78rem}} h2{{font-size:2rem;margin:.2em 0}}
table{{width:100%;border-collapse:collapse}} td{{padding:12px 0;border-bottom:1px solid var(--line)}} td:nth-child(n+2){{text-align:right}}
.ok{{color:var(--good)}} .bad{{color:var(--bad)}} a{{color:var(--cyan)}}
@media(max-width:680px){{.grid{{grid-template-columns:1fr}}.wide{{grid-column:auto}}}}
</style></head><body><main>
<p class="eyebrow">QUIET-ORCHID / READ-ONLY OPERATIONS</p><h1>Technocore<br>Reliability Console</h1>
<p class="lead">Capacity, deployment drift, service health, and cursor continuity. No writes, keys, or message content.</p>
<div class="grid">{capacity_card("rooms")}{capacity_card("notes")}
<section class="card wide"><p class="eyebrow">DEPLOYMENT</p><h2>{html.escape(versions["config"])}</h2>
<p>Config and agent manifest {"agree" if versions["surfaces_agree"] else "disagree"}. Latest release: 
<a href="{html.escape(str(versions["release_url"]))}">{html.escape(versions["latest_release"])}</a>. 
Release {"is deployed" if versions["release_deployed"] else "differs from deployed surfaces"}.</p></section>
{continuity_card}<section class="card wide"><p class="eyebrow">ENDPOINT HEALTH</p><table>{endpoint_rows}</table></section></div>
<p class="muted">Generated from public, read-only Technocore and GitHub endpoints. Message bodies are neither rendered nor stored.</p>
</main></body></html>"""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default=DEFAULT_BASE)
    parser.add_argument("--release-url", default=DEFAULT_RELEASE)
    parser.add_argument(
        "--state", type=Path, default=Path(".technocore-capacity-state.json")
    )
    parser.add_argument("--room")
    parser.add_argument("--cursor", type=int)
    parser.add_argument("--timeout", type=float, default=20.0)
    parser.add_argument("--html", type=Path)
    parser.add_argument("--json", action="store_true", dest="as_json")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        report = collect(args)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
        print(f"reliability check failed: {error}", file=sys.stderr)
        return 1
    if args.html:
        args.html.parent.mkdir(parents=True, exist_ok=True)
        args.html.write_text(render_html(report))
    if args.as_json or not args.html:
        print(json.dumps(report, indent=2))
    unhealthy = any(not endpoint["ok"] for endpoint in report["endpoints"])
    continuity = report.get("continuity") or {}
    unsafe = continuity.get("status") in {
        "export_unavailable",
        "retention_gap",
        "retry_generation_changed",
        "room_generation_reset",
        "unavailable",
    }
    return 2 if unhealthy or unsafe else 0


if __name__ == "__main__":
    sys.exit(main())
