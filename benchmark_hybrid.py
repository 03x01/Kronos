"""Isolated synthetic queries. No network or production database needed."""

import argparse
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from benchmark import CASES
from kronos.store import Store

PAIRS = [
    ("Display driver crash", "The graphics stack restarted.", "display went dark"),
    ("Nightly snapshots", "Scheduled at midnight.", "backup time"),
    ("Memory exhaustion", "Terminate the runaway process.", "out of ram"),
    ("Lost connection", "Check the Ethernet cable.", "network outage"),
    ("Storage full", "Remove expired downloads.", "disk full"),
    ("Request timeout", "Upstream took too long.", "timed out waiting"),
    ("Login failure", "Account locked after retries.", "cannot sign in"),
    ("CPU spike", "Inspect the busiest process.", "processor saturated"),
    ("Transport", "A mechanic repaired the automobile.", "who fixed my car"),
    ("Kitchen", "Bake the bread in an oven.", "fresh loaves cooking"),
    ("Health", "The physician prescribed antibiotics.", "doctor gave medicine"),
    ("Parcel", "A courier delivered the package.", "shipping box arrival"),
    ("Pet", "The dog chased the ball.", "puppy playing fetch"),
    ("Education", "The teacher instructed the class.", "pupils learning at school"),
    ("Vacation", "Aircraft departed from the airport.", "flight takeoff"),
    ("Storm", "Heavy rain soaked the garden.", "downpour outside"),
]
UNSEEN = [
    (
        "Finances",
        "The accountant reconciled the monthly statements.",
        "who balanced our books",
    ),
    ("Garden", "Roses need weekly watering.", "how often to irrigate flowers"),
    ("Bicycle", "The front tire has a puncture.", "bike wheel leaking air"),
    (
        "Orchestra",
        "The violinist rehearses before the concert.",
        "musician practicing strings",
    ),
    ("Transit", "The railway station opens at dawn.", "morning train depot hours"),
    ("Security", "The locksmith replaced both deadbolts.", "who changed door locks"),
    ("Library", "Readers may borrow novels for three weeks.", "book loan duration"),
    (
        "Astronomy",
        "The telescope is pointed at Jupiter.",
        "which planet are we observing",
    ),
]


def run(model=None, old=False, unseen=False):
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "synthetic.sqlite"
        store = Store(path) if old else Store(path, model=model, persistent=True)
        try:
            docs = []
            qs = []
            for a, b, q in (
                UNSEEN if unseen else [(a, b, q) for a, b, q, _ in CASES] + PAIRS
            ):
                text = a + "\n" + b
                docs.append(text)
                qs.append(q)
                result, error = store.run("remember " + a + " | " + b, "lab")
                assert not error and result.startswith("Saved")
            for phase in range(2):
                for start, name in (
                    [(0, "unseen")]
                    if unseen
                    else [(0, "literal"), (8, "aliases"), (16, "semantic")]
                ):
                    times = []
                    misses = []
                    for n in range(start, start + 8):
                        before = perf_counter()
                        reply, err = store.run("recall " + qs[n], "lab")
                        times.append((perf_counter() - before) * 1000)
                        if err or docs[n] not in reply.split("\n\n")[0]:
                            misses.append(n)
                    print(
                        phase,
                        name,
                        8 - len(misses),
                        round(median(times), 4),
                        round(max(times), 3),
                        misses,
                        flush=True,
                    )
            if model and not old:
                import numpy as np
                from usearch.index import Index

                encoder = store.vectors
                vectors = encoder.encode(docs)
                query = encoder.encode(qs)
                exact = np.argmax(query @ vectors.T, axis=1)
                for precision in ("f32", "i8"):
                    index = Index(
                        ndim=384, dtype=precision, metric="cos", expansion_search=80
                    )
                    index.add(np.arange(len(docs), dtype=np.uint64), vectors, threads=1)
                    ranks = index.search(query, count=1, threads=1).keys.reshape(-1)
                    print(
                        precision,
                        "agree",
                        int(sum(ranks == exact)),
                        len(qs),
                        "top1",
                        int(sum(ranks == np.arange(len(qs)))),
                    )
        finally:
            if not old:
                store.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--model")
    p.add_argument("--old", action="store_true")
    p.add_argument("--unseen", action="store_true")
    opts = p.parse_args()
    run(opts.model, opts.old, opts.unseen)
