// A comanda mudou em outro dispositivo (ensaio de 27/12/2026, dois terminais no mesmo
// caixa): Pagamento e Enviar à cozinha recusam até a pessoa atualizar. A tela mandava
// "Tente de novo", que nunca dava certo, e o botão que resolve ficava atrás do aviso da
// trava da gaveta, em "e mais 1 aviso".
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";
import { toast } from "vue-sonner";

import { makeProjection, makeSale } from "./_posSaleHarness";

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn() } }));

const REFUSAL = {
  status: 409,
  data: {
    detail: "Esta comanda mudou em outro dispositivo. Seus dados continuam na tela; confira a versão atual antes de salvar.",
    error: { code: "tab_revision_conflict" },
  },
};

/** O mesmo 409 sem o código: a tela o lê igual. */
const REFUSAL_WITHOUT_CODE = { status: 409, data: { detail: "Outra estação alterou a comanda." } };

const INVALID_CPF = {
  status: 422,
  data: { detail: "CPF/CNPJ inválido: confira os dígitos.", error: { code: "invalid_customer_tax_id", field: "customer_tax_id" } },
};

type Sale = ReturnType<typeof makeSale>["sale"];
const payment = (sale: Sale) => sale.prepareCheckout();
const fire = (sale: Sale) => sale.fireTab();

function openSale(actionCall: ReturnType<typeof vi.fn>) {
  const h = makeSale({ projection: makeProjection(), actionCall });
  h.sale.cart.tabRef = "00001008";
  h.sale.cart.tabDisplay = "1008";
  h.sale.cart.tabSessionKey = "sess-1";
  h.sale.cart.expectedRevision = "v1:velha";
  h.sale.addProduct(h.handles.posValue.value!.products[0]!);
  return h;
}

async function said(tap: () => Promise<unknown>): Promise<string> {
  vi.mocked(toast.error).mockClear();
  await tap();
  await nextTick();
  return vi.mocked(toast.error).mock.calls.map(([message]) => String(message)).join(" | ");
}

describe("a comanda mudou em outro dispositivo", () => {
  it.each([
    ["Pagamento", payment, REFUSAL], ["Enviar à cozinha", fire, REFUSAL],
    ["Pagamento, sem o código", payment, REFUSAL_WITHOUT_CODE], ["Enviar à cozinha, sem o código", fire, REFUSAL_WITHOUT_CODE],
  ])(
    "%s aponta o botão que resolve, no primeiro toque e no seguinte",
    async (_gesture, tap, refusal) => {
      const h = openSale(vi.fn().mockRejectedValue(refusal));
      for (const words of [await said(() => tap(h.sale)), await said(() => tap(h.sale))]) {
        expect(words).toContain("toque em Descartar minhas alterações e atualizar");
        expect(words).not.toContain("Tente de novo");
      }
      expect(h.sale.tabConflict.value).toBe(true);
      expect(h.sale.cart.items).toHaveLength(1);
      h.handles.dispose();
    },
  );

  it.each([REFUSAL, REFUSAL_WITHOUT_CODE])("a recusa que chega no envio, depois de a conta gravar, também prende a comanda e aponta o botão", async (refusal) => {
    const h = openSale(vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/tabs/fire/")) throw refusal;
      return { revision: "v2" };
    }));
    expect(await said(() => fire(h.sale))).toContain("toque em Descartar minhas alterações e atualizar");
    expect(h.sale.tabConflict.value).toBe(true);
    h.handles.dispose();
  });

  it("a recusa do envio que chega com outra comanda na tela não aponta aviso que não existe", async () => {
    const h = openSale(vi.fn().mockImplementation(async (path: string) => {
      if (!String(path).includes("/tabs/fire/")) return { revision: "v2" };
      h.sale.cart.tabSessionKey = "sess-2";
      throw REFUSAL;
    }));
    expect(await said(() => fire(h.sale))).not.toContain("aviso do topo");
    expect(h.sale.tabConflict.value).toBe(false);
    h.handles.dispose();
  });

  it.each([["Pagamento", payment], ["Enviar à cozinha", fire]])(
    "%s com o CPF recusado diz o CPF, não prende a comanda, e corrigido grava",
    async (_gesture, tap) => {
      const answers = vi.fn().mockRejectedValueOnce(INVALID_CPF).mockResolvedValue({ revision: "v2" });
      const h = openSale(answers);
      const words = await said(() => tap(h.sale));
      expect(words).toContain("CPF/CNPJ inválido");
      expect(words).not.toContain("outro dispositivo");
      expect(h.sale.tabConflict.value).toBe(false);
      const refused = answers.mock.calls.length;
      await tap(h.sale);
      expect(answers.mock.calls.length, "o toque seguinte volta ao servidor").toBeGreaterThan(refused);
      expect(h.sale.cart.expectedRevision).toBe("v2");
      h.handles.dispose();
    },
  );

  it("o aviso com o botão vem antes dos que não prendem a venda", () => {
    // Nenhum teste monta `pages/index.vue` inteira; o cabeçalho mostra só o primeiro da lista.
    const page = readFileSync(resolve(process.cwd(), "app/pages/index.vue"), "utf8");
    const at = (needle: string) => {
      const index = page.indexOf(needle);
      expect(index, needle).toBeGreaterThan(-1);
      return index;
    };
    expect(at('id: "close-guard"')).toBeLessThan(at('id: "tab-conflict"'));
    expect(at('id: "tab-conflict"')).toBeLessThan(at("list.push(drawerOff)"));
    expect(at('label: "Descartar minhas alterações e atualizar"')).toBeLessThan(at("list.push(drawerOff)"));
  });
});
