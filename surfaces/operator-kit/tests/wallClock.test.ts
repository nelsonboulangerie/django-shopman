import { readFileSync } from "node:fs";

import { describe, expect, it } from "vitest";

import { wallClock, wallDayLabel } from "../app/presentation/wallClock";

// A hora em destaque da suíte (dono, 01/12/2026): a do KDS, agora peça do kit, também na
// Central com o dia embaixo.
describe("o relógio de parede", () => {
  const nowMs = Date.parse("2026-10-03T10:03:00-03:00");

  it("a hora da casa e o dia por extenso, com a inicial maiúscula", () => {
    expect(wallClock(nowMs, 0, "America/Sao_Paulo")).toEqual({ time: "10h03", day: "Sábado, 3 de outubro" });
    expect(wallDayLabel(nowMs, "America/Sao_Paulo")).toBe("Sábado, 3 de outubro");
  });

  it("conta pela hora do servidor quando o dispositivo está atrasado", () => {
    expect(wallClock(nowMs - 120_000, 120_000, "America/Sao_Paulo").time).toBe("10h03");
  });

  it("sem leitura, nada (nunca uma hora inventada)", () => {
    expect(wallClock(Number.NaN)).toEqual({ time: "", day: "" });
    expect(wallDayLabel(Number.NaN)).toBe("");
  });

  it("o KDS usa a peça do kit, sem relógio próprio", () => {
    const kds = readFileSync(new URL("../../kds-nuxt/app/pages/[ref].vue", import.meta.url), "utf8");
    expect(kds).toContain("<OperatorClock");
    expect(kds).not.toMatch(/clockTimer|clockTime/);
  });

  it("mostra uma parte só para quem monta a linha em volta: a hora herda a letra, o dia é miúdo", () => {
    const clock = readFileSync(new URL("../app/components/OperatorClock.vue", import.meta.url), "utf8");
    expect(clock).toMatch(/part\?: "time" \| "day"/);
    expect(clock).toMatch(/part === 'time'[^>]*class="tabular-nums"/);
    expect(clock).toMatch(/part === 'day'[\s\S]{0,40}class="op-micro whitespace-nowrap text-muted"/);
  });
});
