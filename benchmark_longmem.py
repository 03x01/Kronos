import argparse
import hashlib
import json
import re
import statistics
import tempfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

from kronos.store import Store


def entries(path):
    with open(path, encoding="utf8") as f:
        buf = ""
        decoder = json.JSONDecoder()
        while True:
            buf = buf.lstrip(" \t\r\n[,")
            if buf.startswith("]"):
                return
            try:
                x, n = decoder.raw_decode(buf)
            except ValueError:
                part = f.read(1048576)
                if not part:
                    raise
                buf += part
                continue
            yield x
            buf = buf[n:]


def moment(text):
    """Parse the dataset's "2023/05/30 (Tue) 23:40"."""
    return datetime.strptime(re.sub(r"\(\w+\) ", "", text), "%Y/%m/%d %H:%M")


def run(x, encoder, *, replies=True, dates=True):
    docs = []
    mapping = {}
    for i, (session, sid, day) in enumerate(
        zip(
            x["haystack_sessions"],
            x["haystack_session_ids"],
            x["haystack_dates"],
            strict=True,
        )
    ):
        said = {
            role: "\n\n".join(t["content"] for t in session if t["role"] == role)
            for role in ("user", "assistant")
        }
        if not said["user"]:
            continue
        k = f"memory_{i:032x}"
        reply = said["assistant"] if replies else ""
        docs.append((k, said["user"], reply, moment(day).isoformat(" ")))
        mapping[k] = sid
    with (
        tempfile.TemporaryDirectory() as td,
        closing(Store(Path(td) / "fixture.sqlite", persistent=True)) as store,
    ):
        if encoder is not None:
            from kronos.vectors import LocalVectors

            store.vectors = LocalVectors(encoder.directory)
            store.vectors.encode = encoder.encode
        # Fixture injection keeps entire documents and duplicate content, without indexing answer IDs.
        with store.reader as db:
            db.execute("DROP INDEX no_duplicate")
            db.executemany(
                "INSERT INTO memories(memory_id,project,topic,content,reply,created) VALUES (?,'test','facts',?,?,?)",
                docs,
            )
        if dates:
            # "Ten days ago" counts back from the day the question was asked.
            store.clock = lambda: moment(x["question_date"])
        out, err = store.run("recall " + x["question"], "test")
        assert not err, (x["question_id"], out)
        got = [
            mapping[k]
            for k in re.findall(
                r"^test/facts (memory_[0-9a-f]{32})$", out, re.MULTILINE
            )
        ]
        assert len(got) <= 5 and len(set(got)) == len(got)
        embedded = bool(store.vectors and store.vectors.indexes.items)
    gold = set(x["answer_session_ids"])
    assert gold and gold <= set(mapping.values()), (
        x["question_id"],
        gold - set(mapping.values()),
    )
    return {
        "id": x["question_id"],
        "category": x["question_type"],
        "input_mode": "user" + "+replies" * replies + "+dates" * dates,
        "sessions": len(docs),
        "top": got,
        "gold": sorted(gold),
        "embedding": embedded,
        "top1": bool(gold.intersection(got[:1])),
        "any5": bool(gold.intersection(got)),
        "all5": gold.issubset(got),
        "fraction": len(gold.intersection(got)) / len(gold),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Evaluate 500 LongMemEval-S questions using one isolated store per question."
    )
    parser.add_argument(
        "--model",
        help="Path to verified MiniLM weights. Omit for the text-only control.",
    )
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--no-replies",
        action="store_true",
        help="Control: leave the assistant's side of each session out of the word search.",
    )
    parser.add_argument(
        "--no-dates",
        action="store_true",
        help="Control: do not tell Kronos when the question was asked.",
    )
    parser.add_argument(
        "--directml",
        action="store_true",
        help="Use optional DirectML GPU provider for MiniLM, as in the local evaluation",
    )
    args = parser.parse_args()
    if args.directml and not args.model:
        parser.error("--directml requires --model")
    with args.data.open("rb") as f:
        assert (
            hashlib.file_digest(f, "sha256").hexdigest()
            == "d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442"
        )
    encoder = None
    if args.model:
        from kronos.vectors import LocalVectors

        encoder = LocalVectors(args.model)
        if args.directml:
            import onnxruntime as ort
            from tokenizers import Tokenizer

            if "DmlExecutionProvider" not in ort.get_available_providers():
                parser.error(
                    "Use an isolated environment with onnxruntime-directml for this option"
                )
            opts = ort.SessionOptions()
            opts.enable_mem_pattern = False
            opts.intra_op_num_threads = 1
            encoder.tokenizer = Tokenizer.from_file(
                str(encoder.directory / "tokenizer.json")
            )
            encoder.tokenizer.enable_truncation(max_length=256)
            encoder.tokenizer.enable_padding(length=256)
            encoder.model = ort.InferenceSession(
                str(encoder.directory / "model.onnx"),
                opts,
                providers=["DmlExecutionProvider"],
            )
    rows = []
    with args.output.open("x", encoding="utf-8") as f:
        for x in entries(args.data):
            r = run(
                x, encoder, replies=not args.no_replies, dates=not args.no_dates
            )
            rows.append(r)
            print(json.dumps(r), file=f, flush=True)
            if len(rows) % 100 == 0:
                print(len(rows), flush=True)
    assert len(rows) == len({r["id"] for r in rows}) == 500
    for g in ["all"] + sorted({r["category"] for r in rows}):
        group = [r for r in rows if g == "all" or g == r["category"]]
        print(
            g,
            len(group),
            {
                k: sum(r[k] for r in group)
                for k in ["top1", "any5", "all5", "sessions", "embedding"]
            },
            statistics.mean(r["fraction"] for r in group),
        )
