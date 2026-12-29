import { readdirSync, readFileSync } from "node:fs";

import { describe, expect, it } from "vitest";

import * as catalog from "../app/presentation/catalog";
import { refundDialogView, type OrderRefundPreview } from "../app/presentation/orderRefund";

// Uma conta só de dinheiro digitado no Gestor: `parseMoneyCell`, do kit (DEV-2026-1864).

const infinito = "9".repeat(400);

describe("preço em lote", () => {
  it("ponto e vírgula valem o mesmo; somar aceita reduzir, definir não", () => {
    expect(catalog.parseBulkPrice, "o lote lê pela conta da casa").toBeTypeOf("function");
    expect(catalog.parseBulkPrice("set", "15.00")).toBe(1500);
    expect(catalog.parseBulkPrice("set", "-1,00")).toBeNull();
    expect(catalog.parseBulkPrice("delta", "-0.50")).toBe(-50);
    expect(catalog.parseBulkPrice("delta", "+1,00")).toBe(100);
  });

  it("a porcentagem é inteira: 7.5 não vira 75 nem 8, e o campo diz o que cabe", () => {
    expect(catalog.bulkPriceError, "a recusa é dita no campo").toBeTypeOf("function");
    expect(catalog.parseBulkPrice("pct", "+10%")).toBe(10);
    expect(catalog.parseBulkPrice("pct", "-20,0")).toBe(-20);
    expect(catalog.parseBulkPrice("pct", "7.5")).toBeNull();
    expect(catalog.parseBulkPrice("pct", "7,5")).toBeNull();
    expect(catalog.bulkPriceError("pct", "7.5")).toBe(
      "Informe a porcentagem sem casas decimais, como 10 ou -20, até 1000.",
    );
    expect(catalog.bulkPriceError("delta", "1.250")).toBe("Informe o valor em reais, como 12,50.");
    expect(catalog.bulkPriceError("pct", "")).toBe("");
    expect(catalog.bulkPriceError("pct", "10")).toBe("");
  });

  it("número comprido é recusado nas três operações, nunca vira infinito", () => {
    expect(catalog.parseBulkPrice, "o lote lê pela conta da casa").toBeTypeOf("function");
    for (const op of ["set", "delta", "pct"] as const) {
      expect(catalog.parseBulkPrice(op, infinito)).toBeNull();
      expect(catalog.bulkPriceError(op, infinito)).not.toBe("");
    }
    expect(catalog.parseBulkPrice("pct", "1000")).toBe(1000);
    expect(catalog.parseBulkPrice("pct", "-1001")).toBeNull();
  });
});

describe("estorno", () => {
  const preview = {
    available_q: 125000,
    available_display: "R$ 1.250,00",
    paid_display: "R$ 1.250,00",
    action: { enabled: true },
  } as OrderRefundPreview;
  const typed = (amount: string) => refundDialogView(preview, { amount, confirmed: true });

  it("12.50 estorna R$ 12,50; ilegível e comprido não estornam", () => {
    expect(typed("12.50").amountQ).toBe(1250);
    expect(typed("1.250,00").amountQ).toBe(125000);
    for (const amount of ["", "0", "1O,00", infinito]) {
      expect(typed(amount).amountQ).toBeNull();
      expect(typed(amount).canConfirm).toBe(false);
    }
  });
});

describe("uma conta só", () => {
  it("nenhuma tela do Gestor converte dinheiro digitado por conta própria", () => {
    const root = new URL("../app/", import.meta.url);
    // Apagar o ponto de milhar, ou trocar a vírgula e multiplicar por cem, é refazer a conta.
    const own = readdirSync(root, { recursive: true })
      .map(String)
      .filter((file) => /\.(vue|ts)$/.test(file) && !file.startsWith("generated"))
      .filter((file) => {
        const source = readFileSync(new URL(file, root), "utf8");
        return (
          /\.replace(All)?\((\/\\\.\/g|"\."), ""\)/.test(source) ||
          (/\.replace\(",", "\."\)/.test(source) && /\* 100\b/.test(source))
        );
      });
    expect(own).toEqual([]);
  });
});
