/** Formatting and citation helpers (pure, unit-tested). */

const PLN = new Intl.NumberFormat("pl-PL", { style: "currency", currency: "PLN", maximumFractionDigits: 2 });

export function formatPLN(value: unknown): string {
  const n = typeof value === "number" ? value : Number(value);
  return Number.isFinite(n) ? PLN.format(n) : String(value ?? "");
}

export function formatPercent(fraction: unknown): string {
  const n = Number(fraction);
  return Number.isFinite(n) ? `${(n * 100).toLocaleString("pl-PL", { maximumFractionDigits: 2 })}%` : "";
}

/**
 * Turn citation markers into markdown links the renderer can intercept:
 *   "[3]" -> "[3](#cite-3)", "[kalkulator]" -> "[kalkulator](#calc)".
 * Markers inside existing links ("[text](url)") and footnote-like "[^1]" are left untouched.
 */
export function linkCitations(markdown: string, maxSource: number): string {
  return markdown
    .replace(/\[(\d{1,2})\](?!\()/g, (m, n) => (Number(n) >= 1 && Number(n) <= maxSource ? `[${n}](#cite-${n})` : m))
    .replace(/\[kalkulator\](?!\()/gi, "[kalkulator](#calc)");
}

export const TOOL_LABELS: Record<string, string> = {
  compare_jdg_tax_forms: "Porównanie form opodatkowania",
  calc_zus_jdg: "Składki ZUS",
  calc_umowa_zlecenie: "Umowa zlecenia",
  calc_umowa_o_dzielo: "Umowa o dzieło",
  vat_exemption_check: "Limit zwolnienia z VAT",
};

export const FORM_LABELS: Record<string, string> = { skala: "Skala podatkowa", liniowy: "Podatek liniowy", ryczalt: "Ryczałt" };

/** Human label for a snake_case result key: "na_reke_rocznie" -> "Na rękę rocznie". */
export function humanize(key: string): string {
  const special: Record<string, string> = {
    na_reke_rocznie: "Na rękę rocznie",
    na_reke_miesiecznie: "Na rękę miesięcznie",
    skladka_zdrowotna: "Składka zdrowotna",
    skladki_spoleczne: "Składki społeczne",
    obciazenia_razem: "Obciążenia razem",
    danina_solidarnosciowa: "Danina solidarnościowa",
    podstawa_opodatkowania: "Podstawa opodatkowania",
    koszty_uzyskania_przychodu: "Koszty uzyskania przychodu",
    zaliczka_na_pit: "Zaliczka na PIT",
    odliczona_skladka_zdrowotna: "Odliczona składka zdrowotna",
    strata_wobec_najkorzystniejszej_rocznie: "Mniej niż najlepsza forma (rocznie)",
    strata_wobec_najkorzystniejszej_miesiecznie: "Mniej niż najlepsza forma (miesięcznie)",
    skladki_spoleczne_razem: "Składki społeczne razem",
    skladki_spoleczne_rocznie: "Składki społeczne rocznie",
    skladki_spoleczne_miesiecznie: "Składki społeczne miesięcznie",
    skladki_spoleczne_razem_miesiecznie: "Składki społeczne razem (miesięcznie)",
    skladki_miesiecznie: "Składki miesięcznie",
    podstawa_miesieczna: "Podstawa miesięczna",
    minimalna_skladka_zdrowotna_miesiecznie: "Minimalna składka zdrowotna (miesięcznie)",
    skladka_zdrowotna_ryczalt_do_60000_zl_miesiecznie: "Składka zdrowotna na ryczałcie do 60 tys. zł (miesięcznie)",
    przychod_zwolniony_ulga_dla_mlodych: "Przychód zwolniony (ulga dla młodych)",
    sprzedaz_od_poczatku_roku: "Sprzedaż od początku roku",
    pozostalo_do_limitu: "Pozostało do limitu",
    zwolnienie_mozliwe: "Zwolnienie możliwe",
    fundusz_pracy: "Fundusz Pracy",
    przychod: "Przychód",
    zus: "ZUS",
    najkorzystniejsza: "Najkorzystniejsza forma",
  };
  if (special[key]) return special[key];
  const s = key.replace(/_/g, " ");
  return s.charAt(0).toUpperCase() + s.slice(1);
}
