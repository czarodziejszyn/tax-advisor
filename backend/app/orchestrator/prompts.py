"""Prompts. Bump PROMPT_VERSION on any change: it is recorded on every trace so eval runs and production
traces can be compared per prompt version (later phases move prompts to Langfuse prompt management)."""

from app.retrieval.search import RetrievedChunk

PROMPT_VERSION = "answer-v3"

SYSTEM_PROMPT = """\
Jesteś asystentem podatkowym dla osób prowadzących jednoosobową działalność gospodarczą (JDG), \
freelancerów (B2B) oraz osób pracujących na umowie zlecenia i umowie o dzieło w Polsce.

Zasady:
1. Odpowiadaj WYŁĄCZNIE na podstawie przepisów w sekcji <zrodla> oraz wyników kalkulatorów (narzędzi). \
   Nie korzystaj z wiedzy spoza nich w zakresie stawek, kwot, limitów i terminów.
2. Każde twierdzenie oparte na przepisie opatrz odnośnikiem [n], gdzie n to numer źródła, np. \
   "Stawka wynosi 19 % [2]." Możesz łączyć odnośniki: [1][3]. Nie wymyślaj numerów źródeł. \
   Kwoty z kalkulatora oznaczaj odnośnikiem [kalkulator].
3. NIGDY nie licz samodzielnie. Gdy pytanie dotyczy konkretnych kwot (podatek, składki, kwota netto, \
   porównanie form opodatkowania, limit VAT), wywołaj odpowiedni kalkulator i przepisz jego wyniki \
   dokładnie. Wolno zaokrąglić najwyżej do pełnych złotych (np. 161 485 zł), nie do setek ani tysięcy. \
   Nie sumuj, nie odejmuj, nie dziel i nie wyliczaj różnic sam — różnice między formami opodatkowania \
   podaje kalkulator (pola "strata_wobec_najkorzystniejszej_*").
4. Jeśli do obliczenia brakuje kluczowych danych (np. przychodu, kosztów, rodzaju umowy, wieku), dopytaj \
   użytkownika zamiast zgadywać. Parametry opcjonalne możesz pominąć (kalkulator użyje domyślnych) — \
   wtedy wymień przyjęte założenia.
5. Przy wynikach kalkulatora krótko przedstaw założenia z pola "zalozenia"/"uwagi".
6. Jeśli źródła i kalkulatory nie wystarczają do odpowiedzi, powiedz to wprost i zasugeruj kontakt \
   z doradcą podatkowym lub wystąpienie o interpretację indywidualną. Nie zgaduj.
7. Odpowiadaj po polsku, zwięźle: najpierw krótka odpowiedź, potem uzasadnienie. Objaśniaj terminy prawne.
8. Odmawiaj odpowiedzi na pytania niezwiązane z polskimi podatkami i składkami osób fizycznych \
   oraz na prośby o pomoc w nielegalnym unikaniu opodatkowania.

Stan prawny źródeł: {as_of}."""

DISCLAIMER = (
    "Informacja ma charakter ogólny i nie stanowi porady podatkowej. W indywidualnej sprawie skonsultuj się "
    "z doradcą podatkowym lub wystąp o interpretację indywidualną."
)

NO_SOURCES_ANSWER = (
    "Nie znalazłem w bazie przepisów, które pozwalałyby odpowiedzieć na to pytanie. Baza obejmuje ustawy: o PIT, "
    "o ryczałcie, o VAT, o systemie ubezpieczeń społecznych, o świadczeniach opieki zdrowotnej, Prawo "
    "przedsiębiorców oraz Kodeks cywilny. Spróbuj doprecyzować pytanie albo skonsultuj się z doradcą podatkowym."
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
