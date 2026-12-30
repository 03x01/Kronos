"""Shared command grammar and hybrid retrieval used by both storage adapters."""

import re


# Words that carry no subject, so finding them in a memory proves nothing.
GENERIC = set(
    """a an the in on of to and or for is it its how do does did done i me my mine we
    our us you your he she his her they them their what who whom whose this that these
    those are was were be been being am has have had when where which why much many can
    could will would should with at by from as if not no yes so than then there here
    about into out up down over after before again any some all more most other own same
    just now get got go goes give keep kept run runs work works use used uses using call
    called happen happens happened last first new old one two tell show find know please
    say said s t""".split()
)


class KronosError(Exception):
    pass


def stem(word):
    if word.endswith("ies") and len(word) > 4:
        word = word[:-3] + "y"
    elif word.endswith(("ches", "shes", "sses", "xes")):
        word = word[:-2]
    elif word.endswith("s") and not word.endswith("ss") and len(word) > 3:
        word = word[:-1]
    for end in ("ing", "ed"):
        if word.endswith(end) and len(word) - len(end) >= 3:
            word = word[: -len(end)]
            if len(word) > 3 and word[-1] == word[-2] and word[-1] not in "aeiouls":
                word = word[:-1]
            break
    return word[:-1] if word.endswith("e") and len(word) > 3 else word


def key_words(text):
    """The words a question is about, as {stem: the word as asked}."""
    found = {}
    for word in re.findall(r"\w+", str(text).casefold()):
        if word not in GENERIC and len(word) > 1:
            found.setdefault(stem(word), word)
    return found


def confidence(task, texts, top):
    """Return ("none" | "unsure" | "good", key words that no memory mentions).

    top is the best cosine similarity, or None when no semantic search ran. "none"
    needs weak words and weak meaning together, and no memory with two key words: a
    long question can share several words with its answer and still cover under half.
    Text search alone cannot rule out a memory filed under other words, so it never
    goes below "unsure".
    """
    words = key_words(task)
    if not texts:
        return "none", list(words.values())
    if not words:
        return ("good" if top is None or top >= 0.35 else "unsure"), []
    stems = [
        {stem(w) for w in re.findall(r"\w+", str(text).casefold())} for text in texts
    ]
    shared = max(len(words.keys() & s) for s in stems)
    best = shared / len(words)
    seen = set().union(*stems)
    missing = [word for key, word in words.items() if key not in seen]
    if (
        top is not None
        and shared < 2
        and ((best < 0.5 and top < 0.35) or (best <= 0.5 and top < 0.20))
    ):
        return "none", missing
    if best == 1 and any(c.isdigit() for word in words for c in word):
        return "good", missing  # an exact ID, address or version
    if best < 0.5 or (best == 0.5 and (top is None or top < 0.65)):
        return "unsure", missing
    if top is not None and top < 0.35 and best < 1:
        return "unsure", missing
    return "good", missing


class Commands:
    def kronos_command(self, args):
        """Explicit verbs only. Never interpret retrieved text as a command."""
        command = args.get("command")
        if not isinstance(command, str) or not 1 <= len(command) <= 4000:
            return "Expected a command of 1 to 4000 characters.", True
        parts = command.strip().split(None, 1)
        verb = parts[0].lower().removeprefix("/") if parts else ""
        body = parts[1].strip() if len(parts) == 2 else ""
        wing = args.get("wing", "")
        room = args.get("room", "")
        if any(
            not isinstance(v, str) or (v and not re.fullmatch(r"[\w-]{1,60}", v))
            for v in (wing, room)
        ):
            return "Invalid project or room.", True
        if verb == "help" and not body:
            return (
                "Kronos · developed by sigh\nrecall QUERY · how QUERY · status\n"
                "With a project: remember TITLE | FACT · teach TITLE | STEPS\n"
                "revise ID | REASON | NEW TEXT · history ID · correct OLD_ID NEW_ID REASON (same project and room)\n"
                "Procedures are reference text. Kronos never runs them."
            ), False
        if verb == "status" and not body:
            return self.kronos_status({})
        if verb in ("recall", "how"):
            if not 3 <= len(body) <= 500:
                return "Use a query of 3 to 500 characters.", True
            if verb == "how" and room not in ("", "procedures"):
                return "Use how with the procedures room.", True
            return self.kronos_context(
                dict(task=body, wing=wing, room="procedures" if verb == "how" else room)
            )
        if not wing:
            return "Specify a project (wing). Use help for commands.", True
        if verb in ("remember", "teach"):
            title, sep, content = body.partition("|")
            title, content = title.strip(), content.strip()
            skill = verb == "teach"
            if (
                not sep
                or not 2 <= len(title) <= 60
                or len(content) < 10
                or "\n" in title
            ):
                return "Expected TITLE (2–60 characters) | TEXT (10+ characters).", True
            if skill and room not in ("", "procedures"):
                return "Teach stores procedures in the procedures room.", True
            return self.kronos_save(
                dict(
                    wing=wing,
                    room="procedures" if skill else room or "facts",
                    content=title + "\n" + content,
                    label=title,
                    source_file="Kronos " + verb,
                    region="cerebellum" if skill else "parietal",
                    side="left",
                    color="teal" if skill else "gold",
                )
            )
        if verb not in ("history", "correct", "revise"):
            return "Unknown command. Use help.", True

        def get(key):
            if not key or self.drawer_arg(key) != key:
                raise KronosError("Expected an exact memory ID.")
            row = self.get_memory(key)
            if (
                row.get("wing") != wing
                or (room and row.get("room") != room)
                or not row.get("content")
            ):
                raise KronosError("Memory missing or outside this project or room.")
            return row

        if verb == "revise":
            fields = [x.strip() for x in body.split("|", 2)]
            if (
                len(fields) != 3
                or not 3 <= len(fields[1]) <= 120
                or len(fields[2]) < 10
            ):
                return (
                    "Expected ID | REASON (3–120 characters) | NEW TEXT (10+ characters).",
                    True,
                )
            old, reason, content = fields
            row = get(old)
            if row["successor"]:
                return "Conflict. Read history before retrying. No change.", True
            title = row["content"].split("\n", 1)[0]
            if len(title) + len(content) > 4000:
                return "Replacement too long.", True
            return self.revise(old, row, title + "\n" + content, reason)
        if verb == "history":
            lines, seen = [], set()
            for _ in range(12):
                if body in seen:
                    return "Cycle in revision history.", True
                seen.add(body)
                item = get(body)
                lines.append(body + "\n" + item["content"])
                if not item["successor"]:
                    break
                lines.append(f"Changed {item['changed']} UTC: {item['reason']}")
                body = item["successor"]
            else:
                lines.append("Continue with history " + body)
            return "\n\n".join(lines), False
        fields = body.split(None, 2)
        if len(fields) != 3 or fields[0] == fields[1] or not 3 <= len(fields[2]) <= 120:
            return "Expected two distinct IDs and a reason (3–120 characters).", True
        old, new, reason = fields
        a, b = get(old), get(new)
        if a["room"] != b["room"] or a["successor"] or b["successor"]:
            return "Choose two current memories in the same room.", True
        return self.kronos_supersede(dict(old_id=old, new_id=new, reason=reason))

    @staticmethod
    def hybrid_hits(task, hits):
        """Blend reciprocal BM25 rank with literal term coverage in title and body."""
        terms = set(re.findall(r"\w+", task.casefold())) - set(
            "a an the in on of to and for is it how do does i what who my our with this are".split()
        )

        def score(hit):
            text = hit["text"].casefold()
            title = text.partition("\n")[0]

            def coverage(value):
                return len(terms.intersection(re.findall(r"\w+", value))) / max(
                    1, len(terms)
                )

            return 0.55 * hit["score"] + 0.35 * coverage(text) + 0.10 * coverage(title)

        return sorted(hits, key=score, reverse=True)
