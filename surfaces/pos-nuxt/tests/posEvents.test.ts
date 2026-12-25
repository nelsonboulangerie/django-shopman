import { describe, expect, it } from "vitest";

import { mergeAvailability, openTabKitchenReread, refreshScopeForChannel, shouldConnectSse } from "../app/presentation/events";
import { mergeKitchenState } from "../app/presentation/kitchen";

describe("refreshScopeForChannel — o aviso de comanda relê só o quadro", () => {
  it("o stream das comandas relê só o quadro", () => {
    expect(refreshScopeForChannel("/sse/tabs")).toBe("tabs");
  });

  it("o stream de estoque relê só os selos da grade (WP-E4)", () => {
    expect(refreshScopeForChannel("/sse/stock")).toBe("availability");
    expect(refreshScopeForChannel("/sse/stock", "stock-update")).toBe("availability");
    // Pausa e mutação do canal mudam quem está na grade: releitura inteira (#2586).
    expect(refreshScopeForChannel("/sse/stock", "product-paused")).toBe("all");
    expect(refreshScopeForChannel("/sse/stock", "listing-changed")).toBe("all");
  });

  it("caixa, poll e volta à aba relêem a projeção inteira", () => {
    expect(refreshScopeForChannel("/sse/cash")).toBe("all");
    expect(refreshScopeForChannel(undefined)).toBe("all");
  });
});


describe("shouldConnectSse — o SSE só conecta com a estação identificada (F3)", () => {
  it("por padrão (sem gate) conecta", () => {
    expect(shouldConnectSse(undefined)).toBe(true);
  });

  it("com o gate desabilitado, não conecta — o poll de fallback cobre", () => {
    expect(shouldConnectSse(false)).toBe(false);
  });

  it("estação identificada e desbloqueada conecta", () => {
    expect(shouldConnectSse(true)).toBe(true);
  });
});

describe("mergeAvailability — o selo troca sem ninguém tocar (WP-E4)", () => {
  const grid = [
    { sku: "BAGUETE", name: "Baguete", price_q: 1200, sold_out: false, sold_out_reason: "" },
    { sku: "CAIXA-NATAL", name: "Caixa de Natal", price_q: 9000, sold_out: false, sold_out_reason: "" },
    { sku: "CROISSANT", name: "Croissant", price_q: 900, sold_out: true, sold_out_reason: "" },
  ];

  it("outro balcão vendeu a última unidade: o tile vira Esgotado, o resto do tile fica igual", () => {
    const next = mergeAvailability(grid, [
      { sku: "BAGUETE", sold_out: true, sold_out_reason: "" },
      { sku: "CAIXA-NATAL", sold_out: false, sold_out_reason: "" },
      { sku: "CROISSANT", sold_out: true, sold_out_reason: "" },
    ]);
    expect(next).not.toBe(grid);
    expect(next[0]).toEqual({ ...grid[0], sold_out: true, sold_out_reason: "", units_left: null, running_low: false, shelf_left: null, batch_ready_at: "" });
    // O tile que não mudou é o MESMO objeto: o Vue não redesenha o que não mexeu.
    expect(next[1]).toBe(grid[1]);
    expect(next[2]).toBe(grid[2]);
  });

  it("o lote entrou: o esgotado volta a vender", () => {
    const next = mergeAvailability(grid, [{ sku: "CROISSANT", sold_out: false, sold_out_reason: "" }]);
    expect(next[2]!.sold_out).toBe(false);
  });

  it("a caixa física do kit acabou: o motivo chega junto (Sem caixa)", () => {
    const next = mergeAvailability(grid, [{ sku: "CAIXA-NATAL", sold_out: true, sold_out_reason: "Sem caixa" }]);
    expect(next[1]).toMatchObject({ sold_out: true, sold_out_reason: "Sem caixa" });
  });

  it("aviso que não muda selo nenhum devolve a MESMA lista (a grade não redesenha)", () => {
    expect(mergeAvailability(grid, [{ sku: "BAGUETE", sold_out: false, sold_out_reason: "" }])).toBe(grid);
    expect(mergeAvailability(grid, [])).toBe(grid);
  });

  it("SKU fora da leitura atual (sem preço, fora da grade) é ignorado", () => {
    expect(mergeAvailability(grid, [{ sku: "FARINHA", sold_out: true, sold_out_reason: "" }])).toBe(grid);
  });
});

describe("openTabKitchenReread: qual comanda aberta relê a cozinha", () => {
  it("o aviso da cozinha diz a comanda; o salvar de outro balcão, o caixa e o estoque não", () => {
    expect(openTabKitchenReread("/sse/tabs", "backstage-tabs-update", '{"kind":"kitchen","session_key":"s1"}')).toBe("s1");
    expect(openTabKitchenReread("/sse/tabs", "backstage-tabs-update", { kind: "kitchen", session_key: "s1" })).toBe("s1");
    expect(openTabKitchenReread("/sse/tabs", "backstage-tabs-update", '{"kind":"changed","session_key":"s1"}')).toBeNull();
    expect(openTabKitchenReread("/sse/tabs", "backstage-tabs-update", "não é json")).toBeNull();
    expect(openTabKitchenReread("/sse/cash", "backstage-cash-update", "{}")).toBeNull();
    expect(openTabKitchenReread("/sse/stock", "stock-update", "{}")).toBeNull();
  });

  it("sem aviso nomeado (poll, volta à aba, stream de comandas que reabriu), a aberta relê", () => {
    expect(openTabKitchenReread(undefined, undefined, undefined)).toBe("");
    expect(openTabKitchenReread("/sse/tabs", undefined, undefined)).toBe("");
    expect(openTabKitchenReread("/sse/cash", undefined, undefined)).toBeNull();
  });
});

describe("mergeKitchenState: só o que é da cozinha entra na linha", () => {
  const line = { line_id: "L1", sku: "CROQUE", name: "Croque", price_q: 2500, qty: 2, notes: "sem queijo", fired: true, kitchen_status: "pending" };
  it("muda o estado da cozinha e preserva o que o operador lançou", () => {
    const items = [line, { ...line, line_id: "L2", fired: false, kitchen_status: "" }];
    const merged = mergeKitchenState(items, [{ ...line, qty: 1, notes: "", kitchen_status: "done" }]);
    expect(merged).not.toBe(items);
    expect(merged[0]).toMatchObject({ qty: 2, notes: "sem queijo", kitchen_status: "done" });
    expect(merged[1]).toBe(items[1]);
  });
  it("nada mudou: a mesma lista", () => {
    const items = [line];
    expect(mergeKitchenState(items, [{ ...line, kitchen_tickets: [] }])).toBe(items);
  });
});

