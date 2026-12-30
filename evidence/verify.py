"""Recompute every reported retrieval count from the released session IDs."""

import csv
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parent


def load(name):
    with (ROOT / name).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def check(ok, message):
    if not ok:
        raise ValueError(message)


def score(gold, ranking):
    hits = [i for i, key in enumerate(ranking, 1) if key in gold]
    check(len(set(ranking)) == len(ranking) <= 5 and gold, "Invalid ranking or labels")
    return {
        "rank": str(hits[0]) if hits else "",
        "top1": 1 in hits,
        "any5": bool(hits),
        "all5": len(hits) == len(gold),
        "fraction": len(hits) / len(gold),
    }


def main():
    rows = load("rankings.csv")
    questions = load("questions.csv")
    check(
        len(rows) == len({r["question_id"] for r in rows}) == 500,
        "Expected 500 unique questions",
    )
    for r, q in zip(rows, questions, strict=True):
        check(
            (r["question_id"], r["split"], r["category"])
            == (q["question_id"], q["split"], q["type"]),
            "Row mismatch",
        )
        for label, key in [("old", "previous_top5"), ("new", "kronos_top5")]:
            r[label] = score(set(r["gold"].split()), r[key].split())
            check(
                r[label]["rank"] == q[label + "_rank"]
                and r[label]["fraction"] == float(q[label + "_fraction"]),
                r["question_id"],
            )
    summary = load("summary.csv")
    groups = {"overall", "development", "evaluation"} | {r["category"] for r in rows}
    check(groups == {s["group"] for s in summary}, "Missing category")
    for s in summary:
        selected = [
            r for r in rows if s["group"] in ("overall", r["category"], r["split"])
        ]
        check(len(selected) == int(s["n"]), s["group"])
        for side in ("old", "new"):
            for field in ("top1", "any5", "all5", "fraction"):
                vals = [r[side][field] for r in selected]
                result = round(mean(vals), 5) if field == "fraction" else sum(vals)
                check(result == float(s[side + "_" + field]), s["group"] + " " + field)
        for key, side in [("recovered", "new"), ("lost", "old")]:
            count = sum(
                r["new"]["any5"] != r["old"]["any5"] and r[side]["any5"]
                for r in selected
            )
            check(count == int(s[key]), s["group"] + " " + key)
        print(s["group"], sum(r["new"]["any5"] for r in selected), "/", len(selected))
    print("Sessions", sum(int(r["sessions"]) for r in rows))
    print("Semantic lookups", sum(int(r["semantic_lookup"]) for r in rows))


if __name__ == "__main__":
    main()
