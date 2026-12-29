"""Synthetic retrieval and isolation test, with a fresh database per run."""

import json
import math
import random
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from kronos.store import Store


def run():
    services = [
        "atlas",
        "beacon",
        "coral",
        "delta",
        "ember",
        "frost",
        "glade",
        "harbor",
        "iris",
        "jade",
        "kiwi",
        "lunar",
        "maple",
        "nova",
        "orbit",
        "pine",
    ]
    fields = [
        "port",
        "owner",
        "location",
        "retention",
        "schedule",
        "timeout",
        "threshold",
        "capacity",
    ]
    rng = random.Random(481)
    with TemporaryDirectory() as tmp:
        db = Path(tmp) / "bench.sqlite"
        s = Store(db, persistent=True)
        try:
            cases = {}
            for w in range(8):
                wing = f"project{w}"
                cases[wing] = []
                for service in services:
                    for field in fields:
                        body = f"The assigned code is {rng.getrandbits(64):016x}."
                        text, err = s.run(f"remember {service} {field} | {body}", wing)
                        assert not err and text.startswith("Saved as "), text
                        cases[wing].append(
                            (f"recall {field} {service}", text.split()[-1])
                        )
            summary = {}
            samples = {k: [] for k in ("first", "repeat")}
            for wing, queries in cases.items():
                for phase_rows in samples.values():
                    rng.shuffle(queries)
                    for query, expected in queries:
                        start = perf_counter_ns()
                        result, err = s.run(query, wing)
                        elapsed = (perf_counter_ns() - start) / 1e6
                        assert not err, result
                        rows = result.split("\n\n")
                        right = rows[0].splitlines()[0].endswith(" " + expected)
                        leaks = sum(
                            "drawer_" in r and not r.startswith(wing + "/")
                            for r in rows
                        )
                        phase_rows.append((elapsed, right, leaks))
            for phase, rows in samples.items():
                ms = sorted(x[0] for x in rows)
                summary[phase] = {
                    "n": len(rows),
                    "correct": sum(x[1] for x in rows),
                    "leaks": sum(x[2] for x in rows),
                    "median_ms": median(ms),
                    "p95_ms": ms[math.ceil(0.95 * len(ms)) - 1],
                }
            other = Store(db)
            verified = 0
            for wing, queries in cases.items():
                for query, original in queries[:8]:
                    assert original in s.run(query, wing)[0]
                    reply, err = other.run(
                        f"revise {original} | rotated | New code {rng.getrandbits(64):016x}.",
                        wing,
                    )
                    assert not err, reply
                    actual = s.run(query, wing)[0]
                    verified += int(
                        reply.split()[-1] in actual.splitlines()[0]
                        and original not in actual
                    )
            summary["fresh_after_edit"] = verified
            print(json.dumps(summary, indent=2))
        finally:
            s.close()


if __name__ == "__main__":
    run()
