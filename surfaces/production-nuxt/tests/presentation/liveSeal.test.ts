import { describe, expect, it, vi } from "vitest";
import { productionLiveSeal, staleReadAlert } from "~/presentation/liveSeal";

describe("productionLiveSeal — 'Ao vivo' só onde é verdade (WP-F15, P1-17)", () => {
  it("canal aberto: Ao vivo", () => {
    expect(productionLiveSeal({ stale: false, realtime: "live", pollMs: 30_000 })).toMatchObject({
      tone: "live",
      label: "Ao vivo",
    });
  });

  it("canal caído ou abrindo: diz a cadência, nunca Ao vivo", () => {
    for (const realtime of ["polling", "connecting"] as const) {
      const seal = productionLiveSeal({ stale: false, realtime, pollMs: 30_000 });
      expect(seal.tone).toBe("calm");
      expect(seal.label).toBe("Atualiza sozinho a cada 30 s");
      expect(seal.shortLabel).toBe("A cada 30 s");
    }
  });

  it("Django parado sem dado na tela: Sem conexão, mesmo com o canal tendo estado aberto", () => {
    expect(productionLiveSeal({ stale: false, offline: true, realtime: "live" })).toMatchObject({
      tone: "off",
      label: "Sem conexão",
    });
  });

  it("dado velho na tela: Sem atualizar", () => {
    expect(productionLiveSeal({ stale: true, realtime: "live" })).toMatchObject({
      tone: "late",
      label: "Sem atualizar",
    });
  });

  // #3670: a tela sem canal nunca diz "Ao vivo" (os Relatórios e os Timers diziam).
  it("a tela sem canal nem releitura diz que não atualiza sozinha (Relatórios)", () => {
    expect(productionLiveSeal({ stale: false })).toEqual({
      tone: "calm",
      label: "Não atualiza sozinha",
      shortLabel: "",
      detail: "Para ler de novo, use Atualizar no menu da tela.",
    });
  });

  it("a tela sem canal que relê sozinha diz a cadência, em minutos acima de 60 s (Timers)", () => {
    expect(productionLiveSeal({ stale: false, pollMs: 300_000 })).toEqual({
      tone: "calm",
      label: "Atualiza sozinho a cada 5 min",
      shortLabel: "A cada 5 min",
      detail: "A tela lê de novo nesse intervalo.",
    });
  });

  it("a cadência: minutos só quando passa de 60 s e é minuto inteiro", () => {
    const label = (pollMs: number) => productionLiveSeal({ stale: false, realtime: "polling", pollMs }).label;
    expect(label(30_000)).toBe("Atualiza sozinho a cada 30 s");
    expect(label(60_000)).toBe("Atualiza sozinho a cada 60 s");
    expect(label(90_000)).toBe("Atualiza sozinho a cada 90 s");
    expect(label(300_000)).toBe("Atualiza sozinho a cada 5 min");
    // Abaixo de meio segundo, nunca "0 s": o menor que se diz é 1 s.
    expect(label(1)).toBe("Atualiza sozinho a cada 1 s");
  });

  it("cadência que a tela não declara, ou que não é positiva, não existe: Não atualiza sozinha", () => {
    const ausentes = [null, undefined] as const;
    const invalidas = [0, -1000, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY] as const;
    for (const pollMs of [...ausentes, ...invalidas] as const) {
      for (const realtime of [undefined, "polling", "connecting"] as const) {
        const seal = productionLiveSeal({ stale: false, realtime, pollMs });
        expect(seal.tone).toBe("calm");
        expect(seal.label).toBe("Não atualiza sozinha");
        expect(seal.shortLabel).toBe("");
        expect(seal.detail).toBe("Para ler de novo, use Atualizar no menu da tela.");
      }
    }
  });

  it("canal caído na grade: a cadência de reserva, 60 s", () => {
    expect(productionLiveSeal({ stale: false, realtime: "polling", pollMs: 60_000 })).toMatchObject({
      tone: "calm",
      label: "Atualiza sozinho a cada 60 s",
      shortLabel: "A cada 60 s",
    });
  });

  it("nenhum texto do selo usa travessão", () => {
    const seals = [
      productionLiveSeal({ stale: false, offline: true }),
      productionLiveSeal({ stale: true }),
      productionLiveSeal({ stale: false, realtime: "polling", pollMs: 60_000 }),
      productionLiveSeal({ stale: false }),
      productionLiveSeal({ stale: false, pollMs: 300_000 }),
    ];
    for (const seal of seals) expect(`${seal.label} ${seal.shortLabel} ${seal.detail}`).not.toMatch(/[—–]/);
  });
});

describe("staleReadAlert — dado velho nos avisos do cabeçalho (P2-07)", () => {
  it("é um aviso do kit, com a saída que resolve: Tentar de novo relê", () => {
    const retry = vi.fn();
    const alert = staleReadAlert("os lotes", retry, "Confira antes de fechar.");
    expect(alert).toMatchObject({
      id: "stale-read",
      color: "warning",
      title: "Sem atualizar: a tela mostra os lotes da última leitura",
      description: "Confira antes de fechar.",
    });
    expect(alert.action?.label).toBe("Tentar de novo");
    alert.action?.onSelect?.(new Event("click"));
    expect(retry).toHaveBeenCalledTimes(1);
  });
});
