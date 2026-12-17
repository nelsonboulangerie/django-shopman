import { afterEach, describe, expect, it, vi } from "vitest";
import { toast } from "vue-sonner";

import { makeSale, makeTabPayload } from "./_posSaleHarness";

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));

// "Reenviar com a observação" (#5472): cancela a linha na cozinha e a envia de novo. Se no meio a Caixa abre
// outra comanda, a linha não pode ficar cancelada na cozinha sem aviso: o item deixaria de ser preparado.

const line = { line_id: "L1", sku: "CAP", name: "Cappuccino", qty: 1, unit_price_q: 1200, notes: "sem açúcar", fired: true };
const tabA = makeTabPayload({ tab_ref: "1015", tab_display: "Mesa Varanda", session_key: "sess-a", tab_session_key: "sess-a", revision: "a1", items: [line] });
const cancelledA = { ...tabA, revision: "a2", items: [{ ...line, fired: false }] };
const tabB = makeTabPayload({ tab_ref: "1016", tab_display: "1016", session_key: "sess-b", tab_session_key: "sess-b", revision: "b1", items: [] });

type Sale = ReturnType<typeof makeSale>["sale"];
/** O gesto que a tela liga ao `@resend`. Até o #5472 ele morava na página, os dois passos em série; o aceite o
 *  roda de onde ele morar, para o main de antes falhar pelo comportamento. */
function resendFromTheScreen(sale: Sale, lineId: string): Promise<boolean> {
  const own = (sale as { resendLine?: (id: string) => Promise<boolean> }).resendLine;
  return own ? own(lineId) : sale.unfireSelected([lineId]).then((ok) => ok && sale.fireTab([lineId]));
}

let instances: Array<ReturnType<typeof makeSale>> = [];
afterEach(() => {
  instances.forEach((h) => h.handles.dispose());
  instances = [];
  vi.mocked(toast.warning).mockClear();
});

/** A venda na Mesa Varanda (1015), com o passo `hold` preso até o teste soltar. */
async function saleResending(hold: "/tabs/unfire/" | "/tabs/save/") {
  let release!: () => void, serverA: typeof tabA = tabA;
  const held = new Promise<void>((resolve) => { release = resolve; });
  const actionCall = vi.fn().mockImplementation(async (path: string) => {
    if (String(path).includes(hold)) await held;
    if (String(path).includes("/tabs/unfire/")) return { tab: (serverA = cancelledA) };
    if (String(path).includes("/tabs/fire/")) return { tab: { ...cancelledA, revision: "a3", items: [line] } };
    return String(path).includes("/open/") ? (String(path).includes("/1016/") ? tabB : serverA) : { revision: "a1" };
  });
  const h = makeSale({ actionCall });
  instances.push(h);
  await h.sale.loadPreparedTab(tabA as never);
  const running = resendFromTheScreen(h.sale, "L1");
  await vi.waitFor(() => expect(actionCall.mock.calls.some((call) => String(call[0]).includes(hold))).toBe(true));
  const sent = (part: string) => actionCall.mock.calls.filter((call) => String(call[0]).includes(part));
  return { h, running, release, sent };
}

/** A Caixa volta ao quadro e abre a 1016. */
async function openOtherTab(sale: Sale) {
  sale.goToTabs();
  await sale.loadPreparedTab(tabB as never);
}

/** O aviso único: chama a comanda pelo nome e o botão a abre pela referência. */
async function warnedAndOpens(h: ReturnType<typeof makeSale>, title: string, todo: string) {
  expect(toast.warning, "a linha ficou para trás sem aviso").toHaveBeenCalledTimes(1);
  const [said, options] = vi.mocked(toast.warning).mock.calls[0]!;
  const { description, action } = options as { description?: string; action?: { label?: string; onClick?: () => void } };
  expect(said).toBe(title);
  expect(description).toContain(todo);
  expect(action?.label).toBe("Abrir a comanda Mesa Varanda");
  action?.onClick?.();
  await vi.waitFor(() => expect(h.sale.cart.tabRef).toBe("1015"));
}

describe("usePosSale.resendLine: o reenvio é da comanda do toque", () => {
  it("na mesma comanda, a linha cancela e volta à cozinha", async () => {
    const { running, release, sent } = await saleResending("/tabs/unfire/");
    release();

    expect(await running).toBe(true);
    expect(sent("/tabs/fire/").map((call) => call[1].body)).toEqual([expect.objectContaining({ session_key: "sess-a", line_ids: ["L1"] })]);
    expect(toast.warning).not.toHaveBeenCalled();
  });

  it("abriu outra comanda enquanto a cozinha cancelava: o aviso diz que a linha não voltou e abre a comanda", async () => {
    const { h, running, release, sent } = await saleResending("/tabs/unfire/");
    await openOtherTab(h.sale);
    release();

    expect(await running).toBe(false);
    expect(sent("/tabs/fire/"), "o reenvio saiu em nome da 1016").toHaveLength(0);
    await warnedAndOpens(h, "A linha da comanda Mesa Varanda não voltou para a cozinha", "toque em Enviar à cozinha");
    expect(h.sale.cart.items[0]?.fired, "na comanda aberta, a linha espera o Enviar à cozinha").toBe(false);
  });

  it("abriu outra comanda antes de o cancelamento sair: o aviso diz que a observação não foi", async () => {
    const { h, running, release, sent } = await saleResending("/tabs/save/");
    await openOtherTab(h.sale);
    release();

    expect(await running).toBe(false);
    expect(sent("/tabs/unfire/"), "o cancelamento saiu depois da troca").toHaveLength(0);
    await warnedAndOpens(h, "A observação da comanda Mesa Varanda não foi para a cozinha", "Reenviar com a observação");
  });
});
