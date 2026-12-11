from app.guardrails.pii import redact, valid_iban_pl, valid_id_card, valid_nip, valid_pesel


def make_pesel(first10: str) -> str:
    w = (1, 3, 7, 9, 1, 3, 7, 9, 1, 3)
    return first10 + str((10 - sum(int(a) * b for a, b in zip(first10, w, strict=True)) % 10) % 10)


def make_iban(bban24: str) -> str:
    check = 98 - int(bban24 + "252100") % 97
    return f"{check:02d}{bban24}"


PESEL = make_pesel("9001011234")
NIP = "1234563218"  # synthetic, valid checksum
IBAN = make_iban("109010140000071219812874")


def test_validators():
    assert valid_pesel(PESEL) and not valid_pesel(PESEL[:-1] + str((int(PESEL[-1]) + 1) % 10))
    assert valid_nip(NIP) and valid_nip("123-456-32-18") and not valid_nip("1234563219")
    assert valid_iban_pl(IBAN) and not valid_iban_pl(IBAN[:-1] + "0" if IBAN[-1] != "0" else IBAN[:-1] + "1")
    assert valid_id_card("ABA300000") and not valid_id_card("ABA300001")


def test_redacts_identifiers_and_contacts():
    spaced_iban = " ".join([IBAN[:2]] + [IBAN[i : i + 4] for i in range(2, 26, 4)])
    text = (
        f"Mój PESEL {PESEL}, NIP firmy 123-456-32-18, konto PL{spaced_iban}, "
        "mail jan.kowalski@example.com, tel. +48 600 123 456, dowód ABA300000."
    )
    r = redact(text)
    assert PESEL not in r.text and "123-456-32-18" not in r.text and "example.com" not in r.text
    assert "600 123 456" not in r.text and "ABA300000" not in r.text and IBAN[-4:] not in r.text
    assert dict(r.found) == {"PESEL": 1, "NIP": 1, "IBAN": 1, "EMAIL": 1, "TELEFON": 1, "DOWOD": 1}


def test_labelled_but_invalid_number_is_still_redacted():
    assert redact("PESEL: 12345678901").found["PESEL"] == 1


def test_amounts_and_tax_numbers_are_not_redacted():
    text = (
        "Mam 240 000 zł przychodu, 500 000 000 zł obrotu, limit 85528 zł, stawka 19 %, "
        "art. 21 ust. 1 pkt 148, rok 2026, 12345678901 sztuk."
    )
    r = redact(text)
    assert r.text == text and not r.redacted
