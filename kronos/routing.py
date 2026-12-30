"""A small, versioned vocabulary. Codes identify concepts, never executable actions."""

import re
from collections import OrderedDict
from threading import Lock

CONCEPTS = {
    1: (
        "black screen",
        "screen went black",
        "screen go black",
        "display went dark",
        "blank display",
        "display driver crash",
        "monitor went dark",
    ),
    2: (
        "backup schedule",
        "backup time",
        "nightly snapshots",
        "snapshot schedule",
        "scheduled backups",
        "backups run",
    ),
    3: (
        "out of memory",
        "memory exhaustion",
        "oom",
        "ran out of ram",
        "out of ram",
        "memory exhausted",
    ),
    4: (
        "network outage",
        "lost connection",
        "internet went down",
        "network down",
        "connection dropped",
    ),
    5: ("disk full", "out of disk space", "no space left on device", "storage full"),
    6: (
        "request timed out",
        "request timeout",
        "response timeout",
        "timed out waiting",
    ),
    7: ("sign in failed", "login failure", "cannot sign in", "login failed"),
    8: ("high cpu usage", "cpu overload", "processor saturated", "cpu spike"),
}
FILLER = set(
    "a an the is my it how when where did does do what why can i we our about tell me please find fix troubleshoot on was are for has have to".split()
)
# Left out of the word search when a question has anything more specific to offer.
SMALL_TALK = FILLER | set(
    """at in by of from with as into under over through and or me had that few were many
    much any there would which be some them you mentioned could more each remind should
    get give one total number using ago before after than these those previous exactly
    s t ve ll re d m been being this am will just so if not but also they he she his her
    their its your us who whom whose lately recently currently now going back
    conversation chat discussed talked said told asked wondering wanted want confirm
    think thinking feel feeling day days week weeks month months year years last past two
    three four five six seven eight nine ten""".split()
)


def canonical(text):
    return " ".join(re.findall(r"\w+", text.casefold()))


ALIASES = {canonical(p): key for key, phrases in CONCEPTS.items() for p in phrases}
_PATTERN = re.compile(
    r"\b(?:"
    + "|".join(re.escape(p) for p in sorted(ALIASES, key=len, reverse=True))
    + r")\b"
)


def codes(text):
    return {ALIASES[m.group()] for m in _PATTERN.finditer(canonical(text))}


def concept(text):
    # Never silently drop qualifiers such as a machine name, a version or a negation.
    text = canonical(text)
    found = codes(text)
    if len(found) == 1 and not set(_PATTERN.sub(" ", text).split()) - FILLER:
        return next(iter(found))
    return None


class Recent:
    def __init__(self, limit=128):
        self.items = OrderedDict()
        self.limit = limit
        self.lock = Lock()

    def get(self, key):
        with self.lock:
            if key in self.items:
                self.items.move_to_end(key)
                return self.items[key]

    def put(self, key, value):
        with self.lock:
            self.items[key] = value
            self.items.move_to_end(key)
            if len(self.items) > self.limit:
                self.items.popitem(last=False)
