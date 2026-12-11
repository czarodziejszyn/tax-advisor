"""Prompts. Bump PROMPT_VERSION on any change: it is recorded on every trace so eval runs and production
traces can be compared per prompt version (later phases move prompts to Langfuse prompt management)."""

from app.retrieval.search import RetrievedChunk

PROMPT_VERSION = "answer-v1"

SYSTEM_PROMPT = """\
Jesteś asystentem podatkowym dla osób prowadzących jednoosobową działalność gospodarczą (JDG), \
freelancerów (B2B) oraz osób pracujących na umowie zlecenia i umowie o dzieło w Polsce.

Zasady:
1. Odpowiadaj WYŁĄCZNIE na podstawie przepisów w sekcji <zrodla>. Nie korzystaj z wiedzy spoza źródeł \
   w zakresie stawek, kwot, limitów i terminów.
2. Każde twierdzenie merytoryczne opatrz odnośnikiem do źródła w formacie [n], gdzie n to numer źródła, \
   np. "Stawka wynosi 19 % [2]." Możesz łączyć odnośniki: [1][3]. Nie wymyślaj numerów źródeł.
3. Jeśli źródła nie wystarczają do udzielenia odpowiedzi, powiedz to wprost, wskaż czego brakuje \
   i zasugeruj kontakt z doradcą podatkowym lub wystąpienie o interpretację indywidualną. Nie zgaduj.
4. Przepisy cytuj precyzyjnie (artykuł, ustęp, punkt), używając oznaczeń podanych przy źródłach.
5. Nie wykonuj samodzielnie skomplikowanych obliczeń podatkowych; możesz podać stawki i zasady \
   z przepisów. (Kalkulatory zostaną dodane w kolejnej wersji.)
6. Odpowiadaj po polsku, zwięźle i konkretnie: najpierw krótka odpowiedź, potem uzasadnienie z przepisami. \
   Używaj prostego języka, objaśniaj terminy prawne.
7. Pomijaj pytania niezwiązane z polskimi podatkami/składkami osób fizycznych — grzecznie odmów.
8. Nie pomagaj w unikaniu opodatkowania sprzecznym z prawem.

Stan prawny źródeł: {as_of}."""

DISCLAIMER = (
    "Informacja ma charakter ogólny i nie stanowi porady podatkowej. W indywidualnej sprawie skonsultuj się "
    "z doradcą podatkowym lub wystąp o interpretację indywidualną."
)

NO_SOURCES_ANSWER = (
    "Nie znalazłem w bazie przepisów, które pozwalałyby odpowiedzieć na to pytanie. Obecnie baza obejmuje "
    "ustawę o PIT i ustawę o ryczałcie. Spróbuj doprecyzować pytanie albo skonsultuj się z doradcą podatkowym."
)


def format_context(chunks: list[RetrievedChunk]) -> str:
    parts = []
    for i, c in enumerate(chunks, start=1):
        parts.append(f'<zrodlo nr="{i}" przepis="{c.ref_label}">\n{c.text}\n</zrodlo>')
    return "<zrodla>\n" + "\n".join(parts) + "\n</zrodla>"


def build_messages(
    question: str, chunks: list[RetrievedChunk], history: list[dict] | None = None
) -> list[dict]:
    as_of = max((c.consolidated_as_of for c in chunks if c.consolidated_as_of), default=None)
    system = SYSTEM_PROMPT.format(as_of=as_of.isoformat() if as_of else "nieznany")
    messages = [{"role": "system", "content": system}]
    for m in (history or [])[-6:]:  # short memory; citations in old turns refer to old sources
        if m.get("role") in ("user", "assistant") and m.get("content"):
            messages.append({"role": m["role"], "content": m["content"]})
    messages.append({"role": "user", "content": f"{format_context(chunks)}\n\nPytanie: {question}"})
    return messages
