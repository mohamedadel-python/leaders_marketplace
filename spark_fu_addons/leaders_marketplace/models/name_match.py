"""Matching names a vendor types against the names the marketplace already has.

A vendor writes 'مولدات كهربائيه' for 'مولدات كهربائية', 'P110 5' for 'P110-5' or 'Atlass' for 'Atlas'. These
helpers read the difference in the spelling that does not matter as the same name, and find the names that are
close enough to be the one he meant, so a typing mistake never becomes a new record by itself.
"""
import difflib
import re
import unicodedata

_ARABIC = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ئ": "ي", "ؤ": "و", "ة": "ه"})
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
NEAR_RATIO = 0.75


def fold(text):
    """The key of a name: letters and digits only, one case, one form of the Arabic letters that are written
    in two ways (hamza, ta marbuta, alef maksura), no diacritics, no spaces or punctuation."""
    text = unicodedata.normalize("NFKC", text or "").lower()
    text = re.sub("[\u064b-\u065f\u0670\u0640]", "", text)
    text = text.translate(_ARABIC).translate(_DIGITS)
    return re.sub(r"[\W_]", "", text)


def similarity(a, b):
    return difflib.SequenceMatcher(None, a, b).ratio()


def is_near(typed, existing):
    """The two names are not the same name, yet one is probably a mistake for the other."""
    a, b = fold(typed), fold(existing)
    if not a or not b or a == b:
        return False
    short, long_ = sorted((a, b), key=len)
    if len(short) >= 3 and short in long_:
        return True
    return similarity(a, b) >= NEAR_RATIO


def closest(typed, names, limit=3):
    """Up to ``limit`` of ``names`` (display names, closest first) that ``typed`` may be a mistake for."""
    scored = {}
    for name in names:
        if name and is_near(typed, name):
            scored[name] = max(scored.get(name, 0), similarity(fold(typed), fold(name)))
    return [name for name, _score in sorted(scored.items(), key=lambda item: -item[1])][:limit]


def digits(text):
    """The digits of a name, in order: two names with other digits are two things, not one typed twice."""
    return "".join(ch for ch in fold(text) if ch.isdigit())
