import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { mountSuspended } from "@nuxt/test-utils/runtime";
import { describe, expect, it } from "vitest";

import OperatorLiveStatus from "../../app/components/OperatorLiveStatus.vue";

// O selo de leitura nunca corta a hora (#5147, item 1). A largura do selo sai de uma
// estimativa do texto; sem posicionamento subpixel (o Chromium no Linux e no Windows) o
// avanço de cada glifo é arredondado a pixel inteiro, e "12h27" pedia 36 px numa caixa
// de 35: saía "12h…". Este aceite confere a conta do selo contra os avanços MEDIDOS no
// Chromium da CI em 14/12/2026 (Instrument Sans 500, corpo de 12 px, vinte repetições
// por glifo), em todos os minutos do dia, nos dois formatos de hora da suíte.
const CI_ADVANCE_PX: Record<string, number> = {
  "0": 9, "1": 5, "2": 8, "3": 7, "4": 7, "5": 7, "6": 8, "7": 8, "8": 8, "9": 8, h: 7, ":": 3,
};
const BADGE_FONT_PX = 12;
const ROOT_FONT_PX = 16;
// Respiro do selo com o ponto: `px-2` dos dois lados, o ponto de 10 px e o `gap-1`.
const LEAD_PX = 8 + 8 + 10 + 4;

const drawn = (text: string) => [...text].reduce((sum, glyph) => sum + CI_ADVANCE_PX[glyph]!, 0);

/** A caixa que o selo reserva para o texto, em px, lida do estilo que o componente escreve. */
function reserved(style: string): number {
  const full = /--op-fit-full:\s*calc\(([\d.]+)em \+ ([\d.]+)rem(?: \+ ([\d.]+)px)?\)/.exec(style);
  expect(full, `--op-fit-full não foi achado em "${style}"`).not.toBeNull();
  const [, em, rem, px] = full!;
  // O invólucro tem a largura do completo mais um quarto de pixel.
  return Number(em) * BADGE_FONT_PX + Number(rem) * ROOT_FONT_PX + Number(px ?? 0) + 0.25 - LEAD_PX;
}

const pad = (value: number) => String(value).padStart(2, "0");

describe("selo de leitura: a hora cabe com o dígito arredondado a pixel (#5147)", () => {
  it.each(["h", ":"])("nenhum minuto do dia corta, no formato 12%s27", async (separator) => {
    const wrapper = await mountSuspended(OperatorLiveStatus, {
      props: { tone: "live", time: `12${separator}27`, label: "Ao vivo" },
    });
    const cut: string[] = [];
    for (let minute = 0; minute < 24 * 60; minute += 1) {
      const time = `${pad(Math.floor(minute / 60))}${separator}${pad(minute % 60)}`;
      await wrapper.setProps({ time });
      const box = reserved(wrapper.get("[data-live-fit]").attributes("style") ?? "");
      if (box < drawn(time)) cut.push(`${time}: caixa ${box.toFixed(2)} px, texto ${drawn(time)} px`);
    }
    wrapper.unmount();
    expect(cut).toEqual([]);
  });

  it("a folga é só dos dígitos: texto sem número segue com a conta de antes", async () => {
    const wrapper = await mountSuspended(OperatorLiveStatus, { props: { tone: "off", label: "Sem conexão" } });
    expect(wrapper.get("[data-live-fit]").attributes("style")).toMatch(/--op-fit-full:\s*calc\([\d.]+em \+ 1\.875rem\);/);
    wrapper.unmount();
  });

  it("a sonda da Produção não declara mais nenhum corte conhecido", () => {
    const surfacesDir = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..", "..");
    const spec = readFileSync(join(surfacesDir, "production-nuxt", "tests", "e2e", "clippedText.spec.ts"), "utf8");
    const block = /const KNOWN: readonly KnownClippedText\[\] = \[([\s\S]*?)\];/.exec(spec);
    expect(block, "a lista KNOWN não foi achada").not.toBeNull();
    expect((block?.[1] ?? "").split("\n").filter((line) => line.trim().startsWith("{"))).toEqual([]);
  });
});
