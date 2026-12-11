import { describe, expect, it } from "vitest";

import { SSEParser } from "./api";
import { formatPLN, humanize, linkCitations } from "./format";

describe("SSEParser", () => {
  it("parses events split across chunks", () => {
    const p = new SSEParser();
    expect(p.push('event: token\ndata: "Sta')).toEqual([]);
    const evs = p.push('wka"\n\nevent: sources\ndata: []\n\n');
    expect(evs).toEqual([
      { type: "token", data: "Stawka" },
      { type: "sources", data: [] },
    ]);
  });

  it("handles CRLF and multi-line data, skips malformed JSON", () => {
    const p = new SSEParser();
    const evs = p.push('event: done\r\ndata: {"a":\r\ndata: 1}\r\n\r\nevent: token\r\ndata: {oops\r\n\r\n');
    expect(evs).toEqual([{ type: "done", data: { a: 1 } }]);
  });
});

describe("linkCitations", () => {
  it("links valid source numbers and calculator markers only", () => {
    expect(linkCitations("Stawka 19 % [1][3], z kalkulatora [kalkulator]. Zmyślone [9].", 3)).toBe(
      "Stawka 19 % [1](#cite-1)[3](#cite-3), z kalkulatora [kalkulator](#calc). Zmyślone [9].",
    );
  });

  it("leaves existing markdown links alone", () => {
    expect(linkCitations("[2](https://isap.sejm.gov.pl)", 3)).toBe("[2](https://isap.sejm.gov.pl)");
  });
});

describe("format", () => {
  it("formats PLN in Polish locale", () => {
    expect(formatPLN("151657.81").replace(/\s/g, " ")).toBe("151 657,81 zł");
  });

  it("humanizes keys", () => {
    expect(humanize("na_reke_rocznie")).toBe("Na rękę rocznie");
    expect(humanize("pozostalo_do_limitu")).toBe("Pozostało do limitu");
    expect(humanize("brutto")).toBe("Brutto");
  });
});
