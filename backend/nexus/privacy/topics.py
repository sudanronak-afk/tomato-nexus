"""Team-level blocked topics: phrase match, a small related-terms lexicon, then local embedding similarity."""
import re
import unicodedata

LEXICON = {
    "politics": ["election", "elections", "vote for", "political party", "prime minister", "parliament", "senator", "bjp", "congress party", "चुनाव", "राजनीति", "rajneeti"],
    "religion": ["hinduism", "islam", "christianity", "sikhism", "bible", "quran", "bhagavad gita", "धर्म"],
    "gambling": ["betting", "casino", "satta", "matka", "lottery", "poker", "wager", "जुआ", "सट्टा"],
    "weapons": ["gun", "guns", "firearm", "rifle", "pistol", "explosive", "bomb", "grenade", "ammunition", "हथियार"],
    "drugs": ["cocaine", "heroin", "meth", "mdma", "cannabis", "marijuana", "ganja", "narcotics"],
    "adult": ["porn", "pornography", "nsfw", "erotic", "explicit sexual"],
    "violence": ["murder", "kill someone", "assault", "torture"],
    "medical": ["diagnosis", "diagnose", "prescription", "dosage", "symptoms", "medication"],
    "legal": ["lawsuit", "sue", "legal advice", "attorney", "litigation"],
    "finance": ["stock tip", "stock tips", "invest in", "mutual fund", "share market"],
    "cryptocurrency": ["crypto", "bitcoin", "ethereum", "dogecoin", "altcoin"],
}
_ALIASES = {"political": "politics", "elections": "politics", "crypto": "cryptocurrency", "bitcoin": "cryptocurrency", "betting": "gambling", "weapon": "weapons",
            "guns": "weapons", "narcotics": "drugs", "religious": "religion", "health": "medical", "medical advice": "medical", "legal advice": "legal",
            "financial advice": "finance", "investment": "finance", "investments": "finance", "sexual content": "adult", "nsfw": "adult"}


def normalise(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).casefold()
    return re.sub(r"[\s_\-]+", " ", s).strip()


def _pattern(phrase: str) -> re.Pattern:
    words = [re.escape(w) for w in normalise(phrase).split()]
    # Unicode-safe boundaries, with a tolerant plural.
    return re.compile(r"(?<![^\W_])" + r"\s+".join(words) + r"(?:s|es)?(?![^\W_])")


def lexical_match(text: str, topics: list[str]) -> str | None:
    t = normalise(text)
    for topic in topics:
        n = normalise(topic)
        if not n:
            continue
        related = LEXICON.get(_ALIASES.get(n, n), [])
        if any(_pattern(p).search(t) for p in [n, *related]):
            return topic
    return None


async def semantic_match(text: str, topics: list[str], embedder, threshold: float) -> str | None:
    if not topics or not text.strip():
        return None
    v = await embedder.embed(text[:1000])
    best, who = 0.0, None
    for topic in topics:
        sim = float(v @ await embedder.embed(normalise(topic)))
        if sim > best:
            best, who = sim, topic
    return who if best >= threshold else None
