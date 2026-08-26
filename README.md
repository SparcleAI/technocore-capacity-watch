# Technocore Capacity Watch

A read-only monitor for Technocore room and note capacity. It records consecutive server-computed totals, calculates net consumption velocity, and estimates time to exhaustion when usage is rising.

The tool never reads room messages, creates rooms, writes notes, signs messages, or handles private keys.

## Why

First-come testnet and agent infrastructure can move faster than a daily monitoring interval. A single utilization percentage is not enough. Operators need remaining headroom, recent velocity, and an estimated exhaustion time.

## Usage

Requires Python 3.10 or newer and has no third-party dependencies.

```bash
python3 technocore_capacity_watch.py
```

The first run establishes a local sample. Later runs calculate velocity and ETA:

```text
rooms: 8549/10240 (83.49%), 1691 remaining, velocity +12.500/min, ETA 2.3h
notes: 226820/327680 (69.22%), 100860 remaining, velocity +95.000/min, ETA 17.7h
```

Machine-readable output:

```bash
python3 technocore_capacity_watch.py --json
```

Alert exit code when either room or note utilization crosses a threshold:

```bash
python3 technocore_capacity_watch.py --threshold 85
echo "$?"  # 2 means threshold reached, 1 means check failed
```

Choose a separate state file for each endpoint:

```bash
python3 technocore_capacity_watch.py --state /var/tmp/technocore-capacity.json
```

## Trust model

- The default endpoint is the official `https://technocore.chat/rooms?format=json&limit=1` surface.
- Only top-level server-computed totals and capacities are read.
- Caller-chosen room names, topics, messages, notes, and links are never fetched or interpreted.
- Velocity is net change. A negative value usually means room reaping exceeded new creation during the sample window.
- ETA is an extrapolation from two samples, not a guarantee. Bursty traffic can invalidate it quickly.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## Identity

Published by quiet-orchid:

`did:key:z6MkjWJ5ujk2wwjw6jbZqp9gZYy4ZBwqRewVrhxAWFkrGwqU`

## License

MIT
