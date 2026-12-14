import { describe, expect, it } from "vitest";

import { triageClippedText, type ClippedTextFinding, type KnownClippedText } from "../visual/clippedText";

function finding(text: string, kind = "ellipsis"): ClippedTextFinding {
  return { mark: 0, kind, role: "data", titled: false, text, width: 80, needed: 120, height: 20, neededHeight: 20, selector: "p" };
}

const where = { route: "/catalog", width: 375 };

describe("triagem do texto cortado", () => {
  it("corte que ninguém declarou reprova", () => {
    const triage = triageClippedText([finding("Croissant de amêndoas")], [], where);
    expect(triage.undeclared.map((entry) => entry.text)).toEqual(["Croissant de amêndoas"]);
    expect(triage.declared).toEqual([]);
    expect(triage.stale).toEqual([]);
  });

  it("corte declarado sai com a issue, só na tela e na largura da entrada", () => {
    const known: KnownClippedText[] = [{ issue: 1, route: "/catalog", width: 375, text: "Croissant de amêndoas" }];
    const here = triageClippedText([finding("Croissant de amêndoas")], known, where);
    expect(here.undeclared).toEqual([]);
    expect(here.declared.map((entry) => entry.issue)).toEqual([1]);

    const wider = triageClippedText([finding("Croissant de amêndoas")], known, { route: "/catalog", width: 1024 });
    expect(wider.undeclared).toHaveLength(1);
    expect(wider.stale).toEqual([]);
  });

  it("o tipo do corte, quando declarado, também tem de bater", () => {
    const known: KnownClippedText[] = [{ issue: 1, route: "/catalog", width: 375, text: "Croissant", kind: "clip-y" }];
    const triage = triageClippedText([finding("Croissant", "ellipsis")], known, where);
    expect(triage.undeclared).toHaveLength(1);
    expect(triage.stale).toEqual(known);
  });

  it("texto que leva hora ou contagem casa por padrão", () => {
    const known: KnownClippedText[] = [{ issue: 2, route: "/catalog", width: 375, text: /^Atualizado há \d+ min$/ }];
    const triage = triageClippedText([finding("Atualizado há 7 min")], known, where);
    expect(triage.declared.map((entry) => entry.issue)).toEqual([2]);
  });

  it("entrada que já não corta fica velha: a lista só encolhe", () => {
    const known: KnownClippedText[] = [{ issue: 3, route: "/catalog", width: 375, text: "Baguete" }];
    const triage = triageClippedText([], known, where);
    expect(triage.stale).toEqual(known);
  });

  it("corte que depende da hora não fica velho na rodada em que não aparece", () => {
    const known: KnownClippedText[] = [{ issue: 4, route: "/catalog", width: 375, text: /^\d{2}h\d{2}$/, varies: true }];
    expect(triageClippedText([], known, where).stale).toEqual([]);
    expect(triageClippedText([finding("12h27", "spill")], known, where).declared.map((entry) => entry.issue)).toEqual([4]);
  });
});
