"""Polish text normalisation for lexical (full-text) search.

Managed Postgres (e.g. Azure Flexible Server) cannot load custom ispell dictionaries, so we stem in Python
with Stempel (polimorf model) and store the result in a `tsvector` built with the `simple` config.
The same function is applied to queries, so documents and queries meet in the same stemmed space.
"""

import contextlib
import io
import re
from functools import lru_cache

_TOKEN_RE = re.compile(r"[0-9]+[a-zA-Ząćęłńóśźż]*|[a-zA-ZąćęłńóśźżĄĆĘŁŃÓŚŹŻ]+")

# Function words + legal boilerplate that carries no retrieval signal.
STOPWORDS = frozenset(
    """
    a aby albo ale ani bez bo by być był była było były co czy dla do gdy gdzie go i ich ile im
    innych jak jaki jakie jako je jego jej jest jeśli jeżeli już ją kiedy kto która które którego
    której który których którym ku lub ma mi mnie może można mu na nad nie niej nim nich no o od
    oraz po pod przez przy się są ta tak tam te tego tej ten to tu tym tylko w we z za ze że żeby
    mowa art ust pkt lit poz r dz u zm czym jaka jakim muszę mam moje mój
    """.split()
)


@lru_cache(maxsize=1)
def _stemmer():
    from pystempel import Stemmer

    # Loading prints a tqdm progress bar to stderr; keep logs clean.
    with contextlib.redirect_stderr(io.StringIO()):
        return Stemmer.polimorf()


@lru_cache(maxsize=200_000)
def stem(token: str) -> str:
    """Stem a single lower-cased token. Tokens with digits, short tokens and acronyms are kept as-is
    (Stempel mangles them, e.g. "30c" -> "30córka")."""
    if len(token) < 4 or not token.isalpha():
        return token
    result = _stemmer()(token)
    return (result or token).lower()


def tokenize(text: str) -> list[str]:
    return [t.lower() for t in _TOKEN_RE.findall(text)]


def stem_tokens(text: str, *, drop_stopwords: bool = True) -> list[str]:
    out = []
    for tok in tokenize(text):
        if drop_stopwords and tok in STOPWORDS:
            continue
        # Keep acronyms (VAT, ZUS, PIT) intact but lower-cased.
        out.append(stem(tok))
    return out


def stemmed_text(text: str) -> str:
    """Document-side representation fed to `to_tsvector('simple', ...)`."""
    return " ".join(stem_tokens(text))


def tsquery_or(text: str) -> str | None:
    """Query-side representation: OR of unique stems, for `to_tsquery('simple', ...)`.
    OR (ranked by ts_rank_cd) gives better recall than AND for natural-language questions."""
    seen: dict[str, None] = {}
    for s in stem_tokens(text):
        s = re.sub(r"[^0-9a-ząćęłńóśźż]", "", s)
        if s:
            seen.setdefault(s, None)
    return " | ".join(seen) or None


def approx_tokens(text: str) -> int:
    """Cheap token estimate (Polish averages ~3 chars/token for most LLM tokenizers)."""
    return max(1, len(text) // 3)
