"""Registry of ingested sources and downloader for ISAP (Sejm ELI API).

We use the Kancelaria Sejmu "ujednolicony" (U) PDF: a consolidated text kept up to date with amendments
published after the last official tekst jednolity, so it reflects the law as it stands today.
"""

import logging
from dataclasses import dataclass
from pathlib import Path

import httpx

log = logging.getLogger(__name__)

ELI_API = "https://api.sejm.gov.pl/eli/acts"


@dataclass(frozen=True)
class ActSource:
    key: str
    eli: str  # latest official tekst jednolity, e.g. "DU/2026/592"
    title: str
    short_name: str  # nominative, for display: "ustawa o PIT"
    citation_suffix: str  # genitive, for citations: "ustawy o PIT"

    @property
    def isap_url(self) -> str:
        _, year, pos = self.eli.split("/")
        return f"https://isap.sejm.gov.pl/isap.nsf/DocDetails.xsp?id=WDU{year}{int(pos):07d}"


ACTS: dict[str, ActSource] = {
    a.key: a
    for a in [
        ActSource(
            key="pit",
            eli="DU/2026/592",
            title="Ustawa z dnia 26 lipca 1991 r. o podatku dochodowym od osób fizycznych",
            short_name="ustawa o PIT",
            citation_suffix="ustawy o PIT",
        ),
        ActSource(
            key="ryczalt",
            eli="DU/2025/843",
            title=(
                "Ustawa z dnia 20 listopada 1998 r. o zryczałtowanym podatku dochodowym od niektórych "
                "przychodów osiąganych przez osoby fizyczne"
            ),
            short_name="ustawa o ryczałcie",
            citation_suffix="ustawy o ryczałcie",
        ),
        ActSource(
            key="vat",
            eli="DU/2026/1263",
            title="Ustawa z dnia 11 marca 2004 r. o podatku od towarów i usług",
            short_name="ustawa o VAT",
            citation_suffix="ustawy o VAT",
        ),
        ActSource(
            key="sus",
            eli="DU/2026/1474",
            title="Ustawa z dnia 13 października 1998 r. o systemie ubezpieczeń społecznych",
            short_name="ustawa o systemie ubezpieczeń społecznych",
            citation_suffix="ustawy o systemie ubezpieczeń społecznych",
        ),
        ActSource(
            key="zdrowotna",
            eli="DU/2025/1461",
            title=(
                "Ustawa z dnia 27 sierpnia 2004 r. o świadczeniach opieki zdrowotnej finansowanych ze środków "
                "publicznych"
            ),
            short_name="ustawa o świadczeniach opieki zdrowotnej",
            citation_suffix="ustawy o świadczeniach opieki zdrowotnej",
        ),
        ActSource(
            key="pp",
            eli="DU/2026/1484",
            title="Ustawa z dnia 6 marca 2018 r. – Prawo przedsiębiorców",
            short_name="Prawo przedsiębiorców",
            citation_suffix="Prawa przedsiębiorców",
        ),
        ActSource(
            key="kc",
            eli="DU/2026/795",
            title="Ustawa z dnia 23 kwietnia 1964 r. – Kodeks cywilny",
            short_name="Kodeks cywilny",
            citation_suffix="Kodeksu cywilnego",
        ),
    ]
}


def download_act_pdf(source: ActSource, dest_dir: Path, *, refresh: bool = False) -> Path:
    """Download the 'U' (ujednolicony) PDF of an act; cached in `dest_dir/<key>.pdf`."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{source.key}.pdf"
    if dest.exists() and not refresh:
        return dest

    with httpx.Client(timeout=120, follow_redirects=True) as client:
        meta = client.get(f"{ELI_API}/{source.eli}").raise_for_status().json()
        texts = {t["type"]: t["fileName"] for t in meta.get("texts", [])}
        # U = ujednolicony (most current); fall back to the official text (I/O).
        for text_type in ("U", "I", "O"):
            if text_type in texts:
                break
        else:
            raise RuntimeError(f"No PDF text available for {source.eli}")
        url = f"{ELI_API}/{source.eli}/text/{text_type}/{texts[text_type]}"
        log.info("Downloading %s (%s)", source.key, url)
        resp = client.get(url).raise_for_status()
        dest.write_bytes(resp.content)
    return dest
