// A virada do dia (WP-F19, P1-09): toda tela sabe que dia é hoje à meia-noite, e a
// data que ela mostra acompanha se estava em hoje. A regra é a mesma do Letreiro
// (`resolveDayRollover`); aqui se prova o composable que todas as telas usam.
import { afterEach, describe, expect, it, vi } from "vitest";
import { ref } from "vue";

import { useProductionDay } from "~/composables/useProductionDay";
import {
  dayMonthLabel,
  otherDayLotNotice,
  previousOpenTitle,
} from "~/presentation/production";

// 23h57 e 0h01 em São Paulo (UTC-3).
const BEFORE_MIDNIGHT = new Date("2026-11-24T02:57:00Z");
const AFTER_MIDNIGHT = new Date("2026-11-24T03:01:00Z");

describe("useProductionDay: o hoje vira à meia-noite", () => {
  afterEach(() => vi.useRealTimers());

  it("às 0h01 o hoje passa ao dia novo, e a data que estava em hoje vai junto", () => {
    vi.useFakeTimers({ now: BEFORE_MIDNIGHT });
    const day = useProductionDay();
    const shown = ref(day.todayISO.value);
    day.follow(shown);
    expect(day.todayISO.value).toBe("2026-11-23");

    day.tick(AFTER_MIDNIGHT);

    expect(day.todayISO.value).toBe("2026-11-24");
    expect(shown.value).toBe("2026-11-24");
    expect(day.yesterdayISO.value).toBe("2026-11-23");
  });

  it("quem espiava outro dia continua nele", () => {
    vi.useFakeTimers({ now: BEFORE_MIDNIGHT });
    const day = useProductionDay();
    const shown = ref("2026-11-21");
    day.follow(shown);

    day.tick(AFTER_MIDNIGHT);

    expect(shown.value).toBe("2026-11-21");
  });

  it("antes da meia-noite nada muda", () => {
    vi.useFakeTimers({ now: BEFORE_MIDNIGHT });
    const day = useProductionDay();
    const shown = ref(day.todayISO.value);
    day.follow(shown);

    day.tick(new Date("2026-11-24T02:59:59Z"));

    expect(day.todayISO.value).toBe("2026-11-23");
    expect(shown.value).toBe("2026-11-23");
  });
});

describe("as frases da virada", () => {
  it("o lote de ontem ainda em produção, numa linha só", () => {
    expect(previousOpenTitle(8, "2026-11-23", "2026-11-24")).toBe("8 lotes de ontem ainda em produção");
    expect(previousOpenTitle(1, "2026-11-23", "2026-11-24")).toBe("1 lote de ontem ainda em produção");
    expect(previousOpenTitle(3, "2026-11-21", "2026-11-24")).toBe("3 lotes de 21/11 ainda em produção");
    expect(previousOpenTitle(0, "", "2026-11-24")).toBe("");
  });

  it("a virada do mês e do ano ainda diz ontem", () => {
    expect(previousOpenTitle(2, "2026-11-30", "2026-12-01")).toBe("2 lotes de ontem ainda em produção");
    expect(previousOpenTitle(2, "2026-12-31", "2027-01-01")).toBe("2 lotes de ontem ainda em produção");
  });

  it("o lote de outro dia diz de que dia é; o de hoje não diz nada", () => {
    expect(otherDayLotNotice("2026-11-23", "2026-11-24")).toBe("Este lote é de 23/11.");
    expect(otherDayLotNotice("2026-11-24", "2026-11-24")).toBe("");
    expect(otherDayLotNotice("", "2026-11-24")).toBe("");
    expect(dayMonthLabel("2026-01-05")).toBe("05/01");
  });

  it("nunca a nomenclatura vencida", () => {
    const lines = [previousOpenTitle(8, "2026-11-23", "2026-11-24"), otherDayLotNotice("2026-11-23", "2026-11-24")];
    for (const line of lines) expect(line).not.toMatch(/abert|fechad/i);
  });
});
