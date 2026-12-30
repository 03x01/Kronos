"""Offline MiniLM adapter for preinstalled ONNX weights, loaded only on demand."""

from pathlib import Path
from threading import Lock

from .routing import Recent


class LocalVectors:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.model = None
        self.indexes = Recent(4)
        self.index_lock = Lock()
        self.lock = Lock()

    def encode(self, texts):
        # Tokenizers can raise plain Exception and ONNX has private error types.
        # Keep the fallback boundary around model calls, away from database I/O.
        try:
            return self._encode(texts)
        except Exception as exc:
            raise RuntimeError("Local embedding failed") from exc

    def _encode(self, texts):
        import numpy as np

        with self.lock:
            if self.model is None:
                import onnxruntime as ort
                from tokenizers import Tokenizer

                self.tokenizer = Tokenizer.from_file(
                    str(self.directory / "tokenizer.json")
                )
                self.tokenizer.enable_truncation(max_length=256)
                self.tokenizer.enable_padding()
                opts = ort.SessionOptions()
                opts.intra_op_num_threads = 1
                opts.inter_op_num_threads = 1
                self.model = ort.InferenceSession(
                    str(self.directory / "model.onnx"),
                    opts,
                    providers=["CPUExecutionProvider"],
                )
            tokens = self.tokenizer.encode_batch(texts)
            data = {
                key: np.asarray([getattr(t, attr) for t in tokens], dtype=np.int64)
                for key, attr in [
                    ("input_ids", "ids"),
                    ("attention_mask", "attention_mask"),
                    ("token_type_ids", "type_ids"),
                ]
            }
            output = self.model.run(
                None, {i.name: data[i.name] for i in self.model.get_inputs()}
            )[0]
            mask = data["attention_mask"][:, :, None].astype("float32")
            avg = (output * mask).sum(axis=1) / np.maximum(mask.sum(axis=1), 1)
            return avg / np.maximum(np.linalg.norm(avg, axis=1, keepdims=True), 1e-9)

    def search(self, query, db, scope, params, generation, *, max_distance=0.68):
        """Return (id, wing, room, content, distance) rows, nearest first."""
        import numpy as np
        from usearch.index import Index

        # Each scope is indexed separately. Only changed rows need new embeddings.
        with self.index_lock:
            key = (params["wing"], params["room"])
            state = self.indexes.get(key)
            if state is None:
                state = {
                    "index": Index(
                        ndim=384, dtype="i8", metric="cos", expansion_search=80
                    ),
                    "ids": {},
                    "generation": None,
                }
            index = state["index"]
            if generation != state["generation"]:
                active = dict(
                    db.execute(
                        "SELECT rowid,drawer_id FROM memories WHERE successor IS NULL"
                        + scope,
                        params,
                    )
                )
                for n, identity in list(state["ids"].items()):
                    if active.get(n) != identity:
                        index.remove(n)
                        del state["ids"][n]
                pending = [n for n in active if n not in state["ids"]]
                for offset in range(0, len(pending), 8):
                    ids = pending[offset : offset + 8]
                    docs = [
                        db.execute(
                            "SELECT content FROM memories WHERE rowid=?", (n,)
                        ).fetchone()[0]
                        for n in ids
                    ]
                    index.add(
                        np.asarray(ids, dtype=np.uint64), self.encode(docs), threads=1
                    )
                    state["ids"].update((n, active[n]) for n in ids)
                state["generation"] = generation
                self.indexes.put(key, state)
            if not state["ids"]:
                return []
            matches = index.search(
                self.encode([query])[0], count=min(5, len(state["ids"])), threads=1
            )
            found = []
            for n, distance in zip(matches.keys, matches.distances):
                if float(distance) > max_distance:
                    continue
                row = db.execute(
                    "SELECT drawer_id,wing,room,content FROM memories WHERE rowid=:n AND successor IS NULL"
                    + scope,
                    dict(params, n=int(n)),
                ).fetchone()
                if row:
                    found.append((*row, float(distance)))
            return found
