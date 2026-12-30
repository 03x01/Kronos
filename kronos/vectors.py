"""Offline MiniLM adapter for preinstalled ONNX weights, loaded only on demand."""

import re
from pathlib import Path
from threading import Lock

from .routing import Recent


_END = re.compile(r"(?<=[.!?])[\"')\]]*\s+|\n+")
_BREAK = re.compile(r"\n[^\S\n]*\n")
_ME = re.compile(r"\b(?:i|i'm|i've|i'd|i'll|my|me|mine|we|our)\b", re.IGNORECASE)
OWN_WORDS = 1.15  # a question about "me" favours sentences written in the first person
POOL = 60  # memories compared per lookup


def sentences(text):
    """Yield (offset, sentence). A remark too short to stand alone joins the next one.

    A blank line ends a message or paragraph, so nothing is joined across it.
    """
    held, held_at, offset = "", 0, 0
    pieces = []
    for end in _END.finditer(text):
        pieces.append((offset, text[offset : end.start()], _BREAK.search(end[0])))
        offset = end.end()
    pieces.append((offset, text[offset:], True))
    for at, raw, last in pieces:
        part = raw.strip()
        at += len(raw) - len(raw.lstrip())
        if held:
            part, at = (held + " " + part).strip(), held_at
            held = ""
        if len(part) < 30 and not last:
            held, held_at = part, at
            continue
        while len(part) > 400:
            cut = part.rfind(" ", 200, 400)
            cut = 400 if cut < 0 else cut
            yield at, part[:cut]
            rest = part[cut:].lstrip()
            at += len(part) - len(rest)
            part = rest
        if part:
            yield at, part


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

    def index(self, db, scope, params, generation):
        """Embed new sentences of one scope and return its vectors, one byte per value."""
        import numpy as np

        # Each scope is indexed separately. Only changed rows need new embeddings.
        key = (params["project"], params["topic"])
        state = self.indexes.get(key)
        if state and state["generation"] == generation:
            return state
        known = state["memories"] if state else {}
        active = db.execute(
            "SELECT rowid,memory_id FROM memories WHERE successor IS NULL" + scope,
            params,
        ).fetchall()
        memories, waiting = {}, []
        for n, identity in active:
            if n in known and known[n][0] == identity:
                memories[n] = known[n]
                continue
            text = db.execute(
                "SELECT content FROM memories WHERE rowid=?", (n,)
            ).fetchone()[0]
            parts = list(sentences(text))
            if parts:
                memories[n] = (
                    identity,
                    np.zeros((len(parts), 384), dtype=np.int8),
                    [start for start, _ in parts],
                    np.array([bool(_ME.search(part)) for _, part in parts]),
                )
                waiting += [(n, i, part) for i, (_, part) in enumerate(parts)]
        # Similar lengths together waste less padding. The old index stays valid if a
        # batch fails, because the new one replaces it only when complete.
        waiting.sort(key=lambda item: len(item[2]))
        for at in range(0, len(waiting), 16):
            batch = waiting[at : at + 16]
            vectors = np.rint(self.encode([part for _, _, part in batch]) * 127)
            for (n, i, _), vector in zip(batch, vectors.clip(-127, 127)):
                memories[n][1][i] = vector
        sizes = [len(m[1]) for m in memories.values()]
        state = {
            "generation": generation,
            "memories": memories,
            "rows": list(memories),
            "first": np.cumsum([0, *sizes])[:-1],
            "sizes": sizes,
            "vectors": np.concatenate([m[1] for m in memories.values()])
            if memories
            else None,
            "me": np.concatenate([m[3] for m in memories.values()])
            if memories
            else None,
        }
        self.indexes.put(key, state)
        return state

    def search(
        self, query, db, scope, params, generation, *, max_distance=0.90, keep=()
    ):
        """Compare the query with every sentence and keep the best one per memory.

        Return (id, project, topic, content, distance, offset, strength) rows, strongest
        first. IDs in keep are always scored, even beyond max_distance.
        """
        import numpy as np

        with self.index_lock:
            state = self.index(db, scope, params, generation)
        if state["vectors"] is None:
            return []
        wanted = self.encode([query])[0].astype(np.float32) / 127
        # An exact scan. Many sentences of one memory never crowd out other memories.
        similarity = np.concatenate(
            [
                state["vectors"][at : at + 65536].astype(np.float32) @ wanted
                for at in range(0, len(state["vectors"]), 65536)
            ]
        )
        strength = similarity
        if _ME.search(query):
            strength = similarity * np.where(state["me"], OWN_WORDS, 1)
        closest = np.maximum.reduceat(similarity, state["first"])
        strongest = np.maximum.reduceat(strength, state["first"])
        keep, found = set(keep), []
        for place, i in enumerate(np.argsort(-strongest, kind="stable")):
            n = state["rows"][i]
            identity, _, starts, _ = state["memories"][n]
            distance = 1 - float(closest[i])
            if identity not in keep and (place >= POOL or distance > max_distance):
                continue
            row = db.execute(
                "SELECT memory_id,project,topic,content FROM memories WHERE rowid=:n AND successor IS NULL"
                + scope,
                dict(params, n=n),
            ).fetchone()
            if row and row[0] == identity:
                first = state["first"][i]
                best = int(np.argmax(strength[first : first + state["sizes"][i]]))
                found.append((*row, distance, starts[best], float(strongest[i])))
        return found
