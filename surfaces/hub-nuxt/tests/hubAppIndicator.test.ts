import { readFileSync } from "node:fs";

import { describe, expect, it } from "vitest";

import {
  hubPushAlert,
  hubPushState,
  hubFooterParts,
  hubVersionLabel,
  serverClockOffset,
  tileAriaLabel,
  tileAttentionCount,
} from "../app/presentation/hub";
import type { HubTileProjection } from "../app/types/hub";

// A lista de apps simples (dono, 04/11/2026: "Simplifique! Só algum indicador mais
// simples"): cada app é o ícone e o nome, e no máximo UM indicador, o número no canto
// superior direito do ícone, só quando algo pede alguém. O detalhe mora dentro do app.

const tile = (over: Partial<HubTileProjection> = {}): HubTileProjection => ({
  ref: "gestor",
  label: "Gestor de Pedidos",
  description: "Fila e acompanhamento",
  icon: "square-kanban",
  url: "https://gestor.example.test/",
  kind: "launch",
  status_attention: "",
  attention_count: 0,
  status_summary: "",
  status_positive: "",
  ...over,
});

const app = readFileSync(new URL("../app/app.vue", import.meta.url), "utf8");
const template = app.slice(app.indexOf("<template>"));

describe("o indicador do app", () => {
  it("é o número do que pede alguém; em dia, nada", () => {
    expect(tileAttentionCount(tile({ attention_count: 3 }))).toBe(3);
    expect(tileAttentionCount(tile())).toBe(0);
    expect(tileAttentionCount(tile({ attention_count: -1 }))).toBe(0);
  });

  it("tem nome falado: o app e o que o número conta, por extenso", () => {
    expect(tileAriaLabel(tile({ status_attention: "1 para aceitar", attention_count: 1 }))).toBe(
      "Gestor de Pedidos, 1 para aceitar",
    );
    expect(tileAriaLabel(tile({ status_attention: "1 para aceitar · 2 avisos", attention_count: 3 }))).toBe(
      "Gestor de Pedidos, 1 para aceitar, 2 avisos",
    );
    // Em dia, só o nome: o estado calmo ("11 ativos") mora dentro do app.
    expect(tileAriaLabel(tile({ status_summary: "11 ativos", status_positive: "Caixa aberto" }))).toBe("Gestor de Pedidos");
    expect(tileAriaLabel(tile({ label: "Loja online", kind: "external" }))).toBe("Loja online. Abre em outra janela");
  });

  it("conta pela hora do servidor: o relógio errado do dispositivo não muda o dia", () => {
    const now = Date.parse("2026-10-03T10:00:00-03:00");
    expect(serverClockOffset(new Date(now).toISOString(), now - 90_000)).toBe(90_000);
    expect(serverClockOffset("", now)).toBe(0);
  });
});

describe("a grade de apps", () => {
  it("um desenho só para toda largura: ícone, nome e o chip no canto do ícone", () => {
    expect(template.match(/data-hub-apps\b/g)?.length).toBe(1);
    expect(template).toContain("<NuxtChip");
    expect(template).toContain('position="top-right"');
    expect(template).toContain("appIconCountChipProps(");
  });

  it("nada do que saiu volta: linha de estado, ponto, pendência, contador de apps, nota", () => {
    expect(template).not.toMatch(/data-tile-status|data-tile-tone|data-hub-app-next|next_item|status_summary/);
    expect(template).not.toContain("<OperatorCountChip");
    expect(template).not.toContain("<NuxtPageCard");
    expect(app).not.toContain("APPS_HINT_COPY");
  });

  it("a ordem é a do registro: o ícone não troca de lugar quando a pendência muda", () => {
    expect(template).toMatch(/v-for="tile in tiles"/);
  });

  it("o texto da casa quebra, nunca corta", () => {
    expect(app).not.toMatch(/\btruncate\b|line-clamp-\d|text-ellipsis/);
    expect(app).toContain("<MoreBelow");
  });
});

// O rodapé de 04/11 saiu ("esse rodapé horroroso"): ele carregava o estado dos avisos.
// O estado dos avisos do dispositivo só aparece quando pede um gesto, como aviso da tela.
// Em 01/12/2026 o dono escolheu a opção B da prévia: um rodapé fino de uma linha, só com
// o posto deste dispositivo e a versão (nada de aviso nele).
describe("avisos neste dispositivo", () => {
  const base = { read: true, supported: true, active: false, permission: "default", unavailableReason: "" };

  it("só pede gesto quando há gesto: desligados, bloqueados, ou o navegador que não entrega", () => {
    expect(hubPushState(base)).toBe("off");
    expect(hubPushState({ ...base, active: true, permission: "granted" })).toBe("");
    expect(hubPushState({ ...base, permission: "denied" })).toBe("blocked");
    expect(hubPushState({ ...base, supported: false, unavailableReason: "browser" })).toBe("browser");
    // Instalação sem chave de envio não é gesto do operador.
    expect(hubPushState({ ...base, supported: false, unavailableReason: "deploy" })).toBe("");
    // Antes de ler o navegador e a lista de dispositivos, nada (não pisca "desligados").
    expect(hubPushState({ ...base, read: false })).toBe("");
  });

  it("cada estado tem a sua frase, curta, sem travessão e sem nota de engenheiro", () => {
    for (const state of ["off", "blocked", "browser"] as const) {
      const alert = hubPushAlert(state)!;
      expect(alert.id).toBe(`push:${state}`);
      const text = `${alert.title} ${alert.description}`;
      expect(text).not.toMatch(/—|–|ícone à esquerda|endereço/);
    }
    expect(hubPushAlert("blocked")?.color).toBe("warning");
    expect(hubPushAlert("")).toBeNull();
  });

  it("o rodapé é o posto e a versão, com o nome do app; sem posto, só a versão", () => {
    expect(hubVersionLabel("20261104-1800-abc1234")).toBe("Versão da Central: 20261104-1800-abc1234");
    expect(hubVersionLabel("")).toBe("Versão da Central: local");
    expect(hubFooterParts({ stationLabel: "Posto Balcão", version: "x1" })).toEqual([
      "Posto Balcão",
      "Versão da Central: x1",
    ]);
    expect(hubFooterParts({ stationLabel: "", version: "x1" })).toEqual(["Versão da Central: x1"]);
  });

  it("os avisos pelo cabeçalho, nunca no rodapé; o ⋮ sem Atualizar (a tela se atualiza sozinha)", () => {
    const footer = template.slice(template.indexOf("<footer"), template.indexOf("</footer>"));
    expect(footer).toContain("footerParts");
    expect(footer).not.toMatch(/push|alert/i);
    expect(app).not.toMatch(/label: "Atualizar"/);
    expect(template).not.toContain('variant="line"');
    expect(template).toContain(':alerts="alerts"');
    expect(app).toContain("hubPushAlert(");
  });
});
