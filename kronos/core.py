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


CHAT = 200_000  # longest saved chat, in characters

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


def together(words, text, span=400):
    """Most different key words found close together in one text.

    A long chat mentions almost any word somewhere, so words count only as a group.
    """
    counts, left, best, places = {}, 0, 0, []
    for match in re.finditer(r"\w+", text):
        word = stem(match.group().casefold())
        if word not in words:
            continue
        places.append((match.start(), word))
        counts[word] = counts.get(word, 0) + 1
        while match.start() - places[left][0] > span:
            gone = places[left][1]
            counts[gone] -= 1
            if not counts[gone]:
                del counts[gone]
            left += 1
        best = max(best, len(counts))
    return best


def confidence(task, texts, top):
    """Return ("none" | "unsure" | "good", key words that no memory mentions).

    top is the similarity of the closest sentence, or None when no semantic search
    ran. The verdict adds it to the share of key words found close together. "none"
    needs both to be weak. Text search alone cannot rule out a memory filed under
    other words, so it never goes below "unsure".
    """
    words = key_words(task)
    if not texts:
        return "none", list(words.values())
    if not words:
        return ("good" if top is None or top >= 0.5 else "unsure"), []
    seen = {stem(w) for t in texts for w in re.findall(r"\w+", str(t).casefold())}
    missing = [word for key, word in words.items() if key not in seen]
    shared = max(together(words, str(text)) for text in texts)
    share = shared / len(words)
    if share == 1 and any(c.isdigit() for word in words for c in word):
        return "good", missing  # an exact ID, address or version
    if top is None:
        return ("good" if share > 0.5 else "unsure"), missing
    certainty = top + share / 2
    # A short fact can answer in entirely different words, at a similarity of 0.4.
    if certainty < 0.50 and top < 0.35:
        return "none", missing
    return ("good" if certainty >= 0.85 else "unsure"), missing


# Argument names from before 0.5, still understood.
EARLIER_NAMES = {"wing": "project", "room": "topic"}


def current_names(args):
    """Translate earlier argument names. A current name wins if both are given."""
    if not args or not EARLIER_NAMES.keys() & args.keys():
        return args
    kept = {k: v for k, v in args.items() if k not in EARLIER_NAMES}
    for old, new in EARLIER_NAMES.items():
        if args.get(old):
            kept[new] = kept.get(new) or args[old]
    return kept


def shorten(text, limit=4000):
    """Keep one saved chat from flooding a history listing."""
    if len(text) <= limit:
        return text
    return text[:limit] + f"… ({len(text) - limit} more characters)"


class Commands:
    def kronos_command(self, args):
        """Explicit verbs only. Never interpret retrieved text as a command."""
        command = args.get("command")
        # A whole chat is much longer than a note.
        whole = isinstance(command, str) and re.match(r"\s*/?chat\s", command, re.I)
        limit = CHAT if whole else 4000
        if not isinstance(command, str) or not 1 <= len(command) <= limit:
            return f"Expected a command of 1 to {limit} characters.", True
        parts = command.strip().split(None, 1)
        verb = parts[0].lower().removeprefix("/") if parts else ""
        body = parts[1].strip() if len(parts) == 2 else ""
        project = args.get("project", "")
        topic = args.get("topic", "")
        if any(
            not isinstance(v, str) or (v and not re.fullmatch(r"[\w-]{1,60}", v))
            for v in (project, topic)
        ):
            return "Invalid project or topic.", True
        if verb == "help" and not body:
            return (
                "Kronos · developed by sigh\nrecall QUERY · how QUERY · status\n"
                "With a project: remember TITLE | FACT · teach TITLE | STEPS\n"
                "chat TITLE | YOUR WORDS | AI REPLY\n"
                "revise ID | REASON | NEW TEXT · history ID · correct OLD_ID NEW_ID REASON (same project and topic)\n"
                "Procedures are reference text. Kronos never runs them."
            ), False
        if verb == "status" and not body:
            return self.kronos_status({})
        if verb in ("recall", "how"):
            if not 3 <= len(body) <= 500:
                return "Use a query of 3 to 500 characters.", True
            if verb == "how" and topic not in ("", "procedures"):
                return "Use how with the procedures topic.", True
            return self.kronos_context(
                dict(task=body, project=project, topic="procedures" if verb == "how" else topic)
            )
        if not project:
            return "Specify a project. Use help for commands.", True
        if verb in ("remember", "chat", "teach"):
            title, sep, content = body.partition("|")
            reply = ""
            if verb == "chat":
                content, sep, reply = content.partition("|")
                if not reply.strip():
                    return "Expected TITLE | YOUR WORDS | AI REPLY.", True
            title, content = title.strip(), content.strip()
            skill = verb == "teach"
            if (
                not sep
                or not 2 <= len(title) <= 60
                or len(content) < 10
                or "\n" in title
            ):
                return "Expected TITLE (2–60 characters) | TEXT (10+ characters).", True
            if skill and topic not in ("", "procedures"):
                return "Teach stores procedures in the procedures topic.", True
            return self.kronos_save(
                dict(
                    project=project,
                    topic="procedures" if skill else topic or "facts",
                    content=title + "\n" + content,
                    reply=reply.strip(),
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
            if not key or self.exact_id(key) != key:
                raise KronosError("Expected an exact memory ID.")
            row = self.get_memory(key)
            if (
                row.get("project") != project
                or (topic and row.get("topic") != topic)
                or not row.get("content")
            ):
                raise KronosError("Memory missing or outside this project or topic.")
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
                lines.append(body + "\n" + shorten(item["content"]))
                if item.get("reply"):
                    lines.append("AI reply: " + shorten(item["reply"]))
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
        if a["topic"] != b["topic"] or a["successor"] or b["successor"]:
            return "Choose two current memories in the same topic.", True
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
