"""Read a relative date in a question, such as "ten days ago" or "last Tuesday"."""

import math
import re
from datetime import date, timedelta

NUMBERS = {
    word: n
    for n, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve".split()
    )
} | {"a": 1, "an": 1, "couple": 2, "few": 3}
DAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
_NUMBER = "|".join(NUMBERS)
_DAY = "|".join(DAYS)
_AGO = re.compile(
    rf"\b(\d{{1,4}}|{_NUMBER})(?: of)?(?: couple(?: of)?)? (day|week|month|year)s? ago\b"
)
_PHRASE = re.compile(
    rf"(?i)[, ]*\b(?:about |around |exactly )?(?:(?:a |the )?(?:couple of|\d+|{_NUMBER}) "
    rf"(?:days?|weeks?|months?|years?) ago|yesterday|last (?:week|weekend|month|year|{_DAY})"
    r"|(?:in|over|during|within) the (?:past|last) [\w ]{0,12}?(?:days?|weeks?|months?|years?))\b"
)


def window(question, today):
    """Return (centre date, tolerance in days), or None without a relative date."""
    text = question.casefold()
    found = _AGO.search(text)
    try:
        if found:
            n = int(found[1]) if found[1].isdigit() else NUMBERS[found[1]]
            if "couple" in found[0]:
                n = 2
            unit = found[2]
            days = {"day": 1, "week": 7, "month": 30.4, "year": 365}[unit] * n
            centre = today - timedelta(days=round(days))
            named = re.search(rf"\b({_DAY})\b", text)
            if named and unit != "day":
                # "On the Wednesday two months ago" names the day itself.
                shift = (DAYS.index(named[1]) - centre.weekday()) % 7
                return centre + timedelta(days=shift - 7 if shift > 3 else shift), 1
            return centre, {
                "day": max(1, n * 0.15),
                "week": max(2, n * 0.8),
                "month": max(6, n * 4),
                "year": 45,
            }[unit]
        if "yesterday" in text:
            return today - timedelta(days=1), 1
        named = re.search(rf"\blast ({_DAY})\b", text)
        if named:
            back = (today.weekday() - DAYS.index(named[1])) % 7 or 7
            return today - timedelta(days=back), 1
        if re.search(r"\blast weekend\b", text):
            return today - timedelta(days=(today.weekday() - 5) % 7 or 7), 2
        if re.search(r"\b(?:last|past) week\b", text):
            return today - timedelta(days=5), 4
        if re.search(r"\b(?:last|past) month\b", text):
            return today - timedelta(days=25), 16
    except OverflowError:
        pass
    return None


def closeness(created, span):
    """1 on the date the question points at, falling towards 0 away from it."""
    try:
        day = date.fromisoformat(str(created)[:10])
    except ValueError:
        return 0.0
    return math.exp(-(((day - span[0]).days / span[1]) ** 2) / 2)


def without_date(question):
    """The subject of the question. The date is matched separately, not by meaning."""
    text = re.sub(r"\s+([?.,!])", r"\1", _PHRASE.sub("", question)).strip()
    return text if re.search(r"\w", text) else question
