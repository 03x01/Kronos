"""Synthetic retrieval smoke test. No network access or private records."""

from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from kronos.store import Store

CASES = [
    ("Gateway", "The silver gateway listens on port 8071.", "gateway port", "8071"),
    ("Bus", "The event bus keeps a four day archive.", "bus retention", "four day"),
    (
        "Access",
        "The visitor pass expires on Tuesday.",
        "when does the pass expire",
        "Tuesday",
    ),
    ("Print", "The printer queue is called orchid.", "printer name", "orchid"),
    ("Backups", "Nightly snapshots run at midnight.", "backup snapshots", "midnight"),
    ("Monitor", "The alerts channel is called canary.", "channel for alerts", "canary"),
    ("Cache", "Purge cached objects after a release.", "release cache", "Purge"),
    ("Region", "The western region has fourteen nodes.", "western nodes", "fourteen"),
]


def main():
    with TemporaryDirectory() as tmp:
        store = Store(Path(tmp) / "test.sqlite")
        for i in range(10):
            for title, body, _, _ in CASES:
                store.run(f"remember {title} | {body} Lab {i}.", f"lab{i}")
        top, found, leaks, times = 0, 0, 0, []
        for i in range(10):
            for _, _, query, expected in CASES:
                start = perf_counter()
                result, error = store.run("recall " + query, f"lab{i}")
                times.append((perf_counter() - start) * 1000)
                if error:
                    raise RuntimeError(result)
                rows = result.split("\n\n")
                top += expected in rows[0]
                found += expected in result
                leaks += any(
                    not r.startswith(f"lab{i}/") for r in rows if "memory_" in r
                )
        print(
            f"{len(times)} queries, top 1: {top}, top 5: {found}, scope leaks: {leaks}, median {median(times):.2f} ms"
        )
        if leaks or found < len(times):
            raise SystemExit(1)


if __name__ == "__main__":
    main()
