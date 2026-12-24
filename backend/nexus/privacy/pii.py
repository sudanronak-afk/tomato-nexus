"""PII detection and request-scoped, reversible redaction.

The placeholder map lives only in process memory for the life of one request. It is never logged, cached,
traced or persisted. Detection is deliberately conservative: a checksum raises confidence but a failed checksum
does not clear a value that is formatted like an identifier.
"""
import json
import re
from dataclasses import dataclass, field

_DEVANAGARI = {chr(0x0966 + i): str(i) for i in range(10)}
_FULLWIDTH = {chr(0xFF10 + i): str(i) for i in range(10)}
_FOLD = str.maketrans({**_DEVANAGARI, **_FULLWIDTH, "＠": "@", "\u2010": "-", "\u2011": "-", "\u2013": "-", "\u2014": "-", "\u00a0": " ", "\u2009": " ", "\u202f": " "})
_ZERO_WIDTH = re.compile("[\u200b\u200c\u200d\u2060\ufeff]")

EMAIL = re.compile(r"(?<![\w.+-])[A-Za-z0-9][A-Za-z0-9._%+-]*@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,24}(?![\w-])")
EMAIL_SPOKEN = re.compile(
    r"\b[A-Za-z0-9][A-Za-z0-9._+-]*\s*(?:\(at\)|\[at\]|\s+at\s+|\s+एट\s+|\s+ऐट\s+)\s*[A-Za-z0-9-]+\s*(?:\(dot\)|\[dot\]|\s+dot\s+|\s+डॉट\s+)\s*(?:com|in|org|net|co\.in|co\s+dot\s+in)\b",
    re.I,
)
PAN = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{5}[ -]?[0-9]{4}[ -]?[A-Za-z](?![A-Za-z0-9])")
AADHAAR_GROUPED = re.compile(r"(?<![\d-])\d{4}[ -]\d{4}[ -]\d{4}(?![ -]?\d)")
AADHAAR_PLAIN = re.compile(r"(?<!\d)\d{12}(?!\d)")
PHONE = re.compile(r"(?<![\dA-Za-z])(?:\(?(?:\+|00)?91\)?[ .-]?|0)?[6-9]\d(?:[ .-]?\d){8}(?!\d)")

AADHAAR_CTX = re.compile(r"aadh?aa?r|adhaar|uidai|\buid\b|आधार", re.I)
PAN_CTX = re.compile(r"\bpan\b|permanent account|पैन", re.I)
PHONE_CTX = re.compile(r"phone|mobile|mob\b|call|whats\s?app|contact|number|फ़?ोन|फोन|मोबाइल|नंबर|नम्बर|कॉल|संपर्क|sampark|nambar", re.I)

# Digits spelled out in Hindi (Devanagari and transliterated) and English.
_WORDS = {
    "0": "zero|oh|shunya|shoonya|sifar|शून्य|ज़ीरो|जीरो", "1": "one|ek|एक|वन", "2": "two|do|दो|टू", "3": "three|teen|tin|तीन|थ्री",
    "4": "four|chaar|char|चार|फोर", "5": "five|paanch|panch|पांच|पाँच|फाइव", "6": "six|chhah|chhe|che|chah|छह|छः|छे|सिक्स",
    "7": "seven|saat|sat|सात|सेवन", "8": "eight|aath|ath|आठ|एट", "9": "nine|nau|नौ|नाइन",
}
_WORD_TO_DIGIT = {w: d for d, ws in _WORDS.items() for w in ws.split("|")}
_ONE_WORD = "(?:" + "|".join(sorted((re.escape(w) for w in _WORD_TO_DIGIT), key=len, reverse=True)) + ")"
_SEP = r"[\s,.\-]+"
SPOKEN_RUN = re.compile(rf"(?<![A-Za-z\u0900-\u097F]){_ONE_WORD}(?:{_SEP}{_ONE_WORD}){{9,13}}(?![A-Za-z\u0900-\u097F])", re.I)

_D = ("0123456789", "1234067895", "2340178956", "3401289567", "4012395678", "5987604321", "6598710432", "7659821043", "8765932104", "9876543210")
_P = ("0123456789", "1576283094", "5803796142", "8916043527", "9453126870", "4286573901", "2793806415", "7046913258")


def verhoeff_valid(digits: str) -> bool:
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = int(_D[c][int(_P[i % 8][int(ch)])])
    return c == 0


@dataclass
class Match:
    start: int
    end: int
    kind: str
    confidence: str  # high | medium


def _near(rx: re.Pattern, text: str, start: int, end: int, window: int = 40) -> bool:
    return bool(rx.search(text[max(0, start - window) : end + 20]))


def detect(text: str) -> list[Match]:
    """Offsets refer to `text`. Folding is one-to-one, so offsets survive digit normalisation."""
    t = text.translate(_FOLD)
    found: list[Match] = []

    def add(m: re.Match, kind: str, conf: str) -> None:
        if not any(m.start() < f.end and f.start < m.end() for f in found):
            found.append(Match(m.start(), m.end(), kind, conf))

    for m in EMAIL.finditer(t):
        add(m, "EMAIL", "high")
    for m in EMAIL_SPOKEN.finditer(t):
        add(m, "EMAIL", "medium")
    for m in PAN.finditer(t):
        raw = re.sub(r"[ -]", "", m.group())
        ctx = _near(PAN_CTX, t, m.start(), m.end())
        # Fourth letter encodes the holder type. Lower case or split forms need context to avoid product codes.
        if raw[3].upper() in "ABCFGHJLPTEK" and (raw.isupper() or ctx) and (raw == m.group() or ctx):
            add(m, "PAN", "high")
        elif ctx:
            add(m, "PAN", "medium")
    for m in AADHAAR_GROUPED.finditer(t):
        add(m, "AADHAAR", "high" if verhoeff_valid(re.sub(r"\D", "", m.group())) else "medium")
    for m in AADHAAR_PLAIN.finditer(t):
        d = m.group()
        if d.startswith("91") and d[2] in "6789" and not _near(AADHAAR_CTX, t, m.start(), m.end()):
            continue  # 91 + mobile number; the phone rule takes it
        if _near(AADHAAR_CTX, t, m.start(), m.end()) or (d[0] not in "01" and verhoeff_valid(d)):
            add(m, "AADHAAR", "high" if verhoeff_valid(d) else "medium")
    for m in PHONE.finditer(t):
        add(m, "PHONE", "high")
    for m in SPOKEN_RUN.finditer(t):
        words = re.findall(_ONE_WORD, m.group(), re.I)
        digits = "".join(_WORD_TO_DIGIT.get(w.lower(), "") for w in words)
        if len(digits) == 12 and not digits.startswith("91"):
            add(m, "AADHAAR", "medium")
        elif len(digits) >= 10 and digits[-10] in "6789":
            add(m, "PHONE", "medium")
    return sorted(found, key=lambda f: f.start)


@dataclass
class Redactor:
    """Consistent placeholders within one request: the same value always maps to the same token."""

    forward: dict[tuple[str, str], str] = field(default_factory=dict)
    reverse: dict[str, str] = field(default_factory=dict, repr=False)
    counts: dict[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return len(self.reverse)

    def redact(self, text: str) -> str:
        if not text:
            return text
        text = _ZERO_WIDTH.sub("", text)
        out, last = [], 0
        for m in detect(text):
            raw = text[m.start : m.end]
            key = (m.kind, self._canonical(m.kind, raw))
            token = self.forward.get(key)
            if token is None:
                self.counts[m.kind] = self.counts.get(m.kind, 0) + 1
                token = f"[{m.kind}_{self.counts[m.kind]}]"
                self.forward[key] = token
                self.reverse[token] = raw
            out += [text[last : m.start], token]
            last = m.end
        out.append(text[last:])
        return "".join(out)

    def redact_json(self, raw: str) -> str:
        """Redacts inside JSON without breaking it: a bare number that is an identifier becomes a quoted token."""
        try:
            doc = json.loads(raw)
        except ValueError:
            return self.redact(raw)
        if not isinstance(doc, dict | list):
            return self.redact(raw)

        def walk(v, key=""):
            if isinstance(v, dict):
                return {k: walk(x, k) for k, x in v.items()}
            if isinstance(v, list):
                return [walk(x, key) for x in v]
            if isinstance(v, str):
                return self.redact(v)
            if isinstance(v, int) and not isinstance(v, bool) and v > 10**9:
                red = self.redact(f"{key} {v}")
                return red[len(key) + 1 :] if red != f"{key} {v}" else v
            return v

        out = walk(doc)
        return raw if out == doc else json.dumps(out, ensure_ascii=False)

    @staticmethod
    def _canonical(kind: str, raw: str) -> str:
        t = raw.translate(_FOLD)
        if kind in ("PHONE", "AADHAAR"):
            d = re.sub(r"\D", "", t)
            return d[-10:] if kind == "PHONE" and d else (d or t.lower())
        return re.sub(r"[ -]", "", t).lower()

    def restore(self, text: str) -> str:
        if not self.reverse or "[" not in text:
            return text
        return TOKEN.sub(lambda m: self.reverse.get(m.group(), m.group()), text)


TOKEN = re.compile(r"\[(?:PHONE|EMAIL|AADHAAR|PAN)_\d+\]")


class StreamRestorer:
    """Restores placeholders that a provider may split across several stream chunks."""

    MAX_TOKEN = 14

    def __init__(self, redactor: Redactor):
        self.r, self.buf = redactor, ""

    def feed(self, text: str) -> str:
        self.buf += text
        cut = self.buf.rfind("[")
        if cut == -1 or "]" in self.buf[cut:] or len(self.buf) - cut > self.MAX_TOKEN:
            out, self.buf = self.buf, ""
        else:
            out, self.buf = self.buf[:cut], self.buf[cut:]
        return self.r.restore(out)

    def flush(self) -> str:
        out, self.buf = self.buf, ""
        return self.r.restore(out)


def scrub(text: str) -> str:
    """One-way redaction for logs and stored transcripts."""
    return Redactor().redact(text)
