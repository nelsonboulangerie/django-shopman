import { describe, expect, it } from "vitest";

import { PRODUCT_CODE_FORMAT } from "~/presentation/productScan";
import { EMPTY_SCAN, SCAN_KEY_GAP_MAX_MS, scanKey, scanTimeout, type ScanStep } from "../../operator-kit/app/presentation/codeScan";

const EAN = "7891234567895";

/** Alimenta as teclas com o mesmo intervalo; devolve o que sobrou retido e os passos. */
function feed(keys: string[], gapMs: number): { held: string; steps: ScanStep[] } {
  let state = EMPTY_SCAN;
  const steps = keys.map((key, index) => {
    const result = scanKey(PRODUCT_CODE_FORMAT, state, key, index === 0 ? Number.POSITIVE_INFINITY : gapMs);
    state = result.state;
    return result.step;
  });
  return { held: state.buffer, steps };
}
const silence = (held: string) => scanTimeout(PRODUCT_CODE_FORMAT, { buffer: held });

describe("código de produto lido fora da busca", () => {
  it.each(["78912342", EAN, "20012000280512345678"])("a rajada %s fecha no Enter, e nenhuma tecla escapa", (code) => {
    const { held, steps } = feed([...code, "Enter"], 15);
    expect(steps.slice(0, -1).every((step) => step.kind === "hold")).toBe(true);
    expect(steps.at(-1)).toEqual({ kind: "code", code });
    expect(held).toBe("");
  });

  it("o leitor sem Enter também fecha, no silêncio", () => {
    expect(silence(feed([...EAN], 15).held)).toMatchObject({ code: EAN, release: "" });
  });

  it("código com letra no fim é lido inteiro", () => {
    expect(feed([..."12345678-AB", "Enter"], 15).steps.at(-1)).toEqual({ kind: "code", code: "12345678-AB" });
  });

  it("os dígitos do meio do código da Via Cozinha não são um código de produto", () => {
    const { held, steps } = feed([..."KT-1234-ABCDEFGHIJ", "Enter"], 15);
    expect(steps.every((step) => step.kind === "pass")).toBe(true);
    expect(held).toBe("");
  });
});

describe("o que vem antes da leitura", () => {
  it.each(["Escape", "Enter", "Backspace", "F3"])("%s 50 ms antes: o primeiro dígito já é do leitor", (key) => {
    expect(feed([key, "7"], 50).steps.at(-1)).toEqual({ kind: "hold" });
  });

  it("dígitos depois de letra na mesma rajada são de outro código, mesmo com dígito na frente", () => {
    expect(feed([..."12A12345678", "Enter"], 15).steps.some((step) => step.kind === "code")).toBe(false);
  });

  it("o Enter do outro código libera a leitura seguinte", () => {
    expect(feed([..."KT-1234-ABC", "Enter", ...EAN, "Enter"], 15).steps.at(-1)).toEqual({ kind: "code", code: EAN });
  });
});

describe("dedo digitando quantidade: nenhum dígito se perde", () => {
  it("um dígito e silêncio: volta", () => {
    expect(silence(feed(["3"], 15).held)).toMatchObject({ code: "", release: "3" });
  });

  it("dois dígitos rápidos voltam juntos, na ordem", () => {
    expect(silence(feed(["1", "2"], 60).held)).toMatchObject({ code: "", release: "12" });
  });

  it.each(["Enter", "Backspace", "Escape", "F4", "a"])("%s logo depois do dígito: o dígito volta antes", (key) => {
    expect(feed(["3", key], 15)).toEqual({ held: "", steps: [{ kind: "hold" }, { kind: "release", text: "3" }] });
  });

  it("o dígito que chega tarde não emenda no anterior", () => {
    expect(feed(["1", "2"], SCAN_KEY_GAP_MAX_MS + 1).steps.at(-1)).toEqual({ kind: "release", text: "1" });
  });
});
