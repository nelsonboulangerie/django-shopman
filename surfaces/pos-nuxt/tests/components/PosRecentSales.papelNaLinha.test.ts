import { mockNuxtImport, mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { toast } from "vue-sonner";

import type { POSProjection } from "~/types/pos";
import PosRecentSales from "~/components/PosRecentSales.vue";
import { LOCAL_DEVICE_AGENT_NOT_RUNNING_MESSAGE } from "../../../operator-kit/app/utils/localDeviceAgent";

import { makeProjection } from "../composables/_posSaleHarness";

// DEV-2026-1505 (#5644): a DANFE reimpressa sem confirmação saía VERDE, o recibo "enviado" como sucesso,
// e o aviso do topo fica atrás do véu do painel aberto, sem toque. O papel mora na linha da venda.

const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn() }));
mockNuxtImport("$fetch", () => fetchMock);
mockNuxtImport("useRuntimeConfig", () => () => ({ app: { baseURL: "/" }, public: { djangoBaseUrl: "https://gestor.test" } }));
vi.mock("vue-sonner", async (importOriginal) => ({
  ...(await importOriginal<typeof import("vue-sonner")>()),
  toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn(), dismiss: vi.fn() },
}));

const GESTO = "sem confirmação de papel. Confira se o papel saiu; se não saiu, toque em Imprimir de novo.";
const AGENT = { can_print: true, agent_url: "http://127.0.0.1:47811", token: "token-do-balcao" };
const SALE = {
  order_ref: "PDV-042", status: "completed", created_at_display: "10:12", total_display: "42,00", payment_label: "Pix",
  customer_name: "", fiscal_status: "authorized", fiscal_label: "", fiscal_state: "authorized", fiscal_links: [],
  nfce_number: "", email_sent: false, receipt_email: "", can_print_danfe: true, can_resend_email: false,
  can_requeue_fiscal: false, can_cancel: false,
};

let agentPrints = 0;
function agent(answer: "unconfirmed" | "down") {
  agentPrints = 0;
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
    if (String(url).endsWith("/print")) agentPrints += 1;
    if (answer === "down" && (String(url).endsWith("/print") || init?.mode === "no-cors")) {
      return Promise.reject(new TypeError("Failed to fetch"));
    }
    const body = { ok: true, paper: "unconfirmed", paper_reason: "a impressora não informa o estado nesta estação" };
    return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) });
  }));
}

async function tap(label: "DANFE" | "Recibo", pos: Partial<POSProjection> = {}) {
  fetchMock.mockImplementation((url: string) =>
    Promise.resolve(String(url).includes("/recent-sales/") ? { sales: [SALE] } : { ok: true, payload_b64: "QQ==", title: "papel" }));
  const w = await mountSuspended(PosRecentSales, {
    props: { open: false, pos: makeProjection({ device_agent: AGENT, ...pos } as Partial<POSProjection>) },
  });
  await w.setProps({ open: true });
  await vi.waitFor(() => expect(document.body.querySelectorAll("[data-fiscal-chip]").length).toBe(1));
  const button = Array.from(document.body.querySelectorAll("button")).find((el) => el.textContent?.trim() === label);
  button!.click();
  await vi.waitFor(() => expect(agentPrints).toBe(1));
  return w;
}

/** A linha do papel da venda, dentro do painel. */
async function line(kind: "danfe" | "receipt") {
  await vi.waitFor(() => expect(document.body.querySelector(`[data-${kind}-paper]`)).not.toBeNull());
  const el = document.body.querySelector<HTMLElement>(`[data-${kind}-paper]`)!;
  const buttons = Array.from(el.querySelectorAll("button"));
  return { tone: el.getAttribute(`data-${kind}-paper`), text: el.querySelector("span")?.textContent?.trim(), buttons };
}

/** Nenhum aviso de papel atrás do painel: o lugar é a linha. */
const noToastBehindPanel = () => [toast.success, toast.warning, toast.error].forEach((fn) => expect(fn).not.toHaveBeenCalled());

/** O gesto de verdade: Imprimir de novo da linha manda a via outra vez ao agente. */
async function reprintFromLine(buttons: HTMLButtonElement[]) {
  const reprint = buttons.find((b) => b.textContent?.trim() === "Imprimir de novo");
  expect(reprint, "a linha leva Imprimir de novo").toBeTruthy();
  reprint!.click();
  await vi.waitFor(() => expect(agentPrints).toBe(2));
}

beforeEach(() => {
  fetchMock.mockReset();
  for (const fn of [toast.error, toast.success, toast.warning, toast.dismiss]) vi.mocked(fn).mockReset();
});
afterEach(() => vi.unstubAllGlobals());

describe("Últimas vendas: o papel reimpresso mora na linha da venda", () => {
  it.each([
    ["DANFE", "danfe", "DANFE enviada à impressora"],
    ["Recibo", "receipt", "Recibo enviado à impressora"],
  ] as const)("%s sem confirmação: atenção com o gesto e Imprimir de novo, na linha, nunca o verde", async (label, kind, sent) => {
    agent("unconfirmed");
    const w = await tap(label);
    const paper = await line(kind);
    expect(paper.tone).toBe("check");
    expect(paper.text).toBe(`${sent}, ${GESTO}`);
    noToastBehindPanel();
    await reprintFromLine(paper.buttons);
    w.unmount();
  });

  it("DANFE que não saiu: o motivo, Imprimir de novo e a nota na tela, na linha", async () => {
    agent("down");
    const w = await tap("DANFE", { danfe_screen_allowed: true } as Partial<POSProjection>);
    const danfe = await line("danfe");
    expect(danfe.tone).toBe("failed");
    expect(danfe.text).toBe(`A DANFE não saiu na impressora: ${LOCAL_DEVICE_AGENT_NOT_RUNNING_MESSAGE}`);
    expect(danfe.buttons.map((b) => b.textContent?.trim())).toEqual(["Imprimir de novo", "Ver a nota na tela"]);
    noToastBehindPanel();
    await reprintFromLine(danfe.buttons);
    w.unmount();
  });

  it("Recibo que não saiu: o motivo sem o ponto dobrado e Imprimir de novo, na linha", async () => {
    agent("down");
    const w = await tap("Recibo");
    const recibo = await line("receipt");
    expect(recibo.tone).toBe("failed");
    expect(recibo.text).toBe(`O recibo não saiu na impressora: ${LOCAL_DEVICE_AGENT_NOT_RUNNING_MESSAGE}`);
    noToastBehindPanel();
    await reprintFromLine(recibo.buttons);
    w.unmount();
  });

  it("fechando o painel, a falha vira o aviso sem prazo; reabrindo, volta à linha", async () => {
    agent("down");
    const w = await tap("DANFE");
    await line("danfe");
    await w.setProps({ open: false });
    await vi.waitFor(() => expect(toast.error).toHaveBeenCalled());
    const [said, options] = vi.mocked(toast.error).mock.calls[0] as [string, { id: string; duration: number; action: { label: string } }];
    expect(said).toBe(`A DANFE de PDV-042 não saiu na impressora: ${LOCAL_DEVICE_AGENT_NOT_RUNNING_MESSAGE}`);
    expect(options).toMatchObject({ duration: Infinity, action: { label: "Imprimir de novo" } });
    // A chave é a da DANFE em todo o PDV, num id que nunca foi dispensado (o vue-sonner
    // perde o aviso recriado logo depois do dispensar do mesmo id, medido no PDV montado).
    expect(options.id).toMatch(/^pos-paper-PDV-042#/);
    expect(vi.mocked(toast.dismiss).mock.calls.map(([id]) => id)).not.toContain(options.id);
    // Imprimir de novo pelo aviso: o novo tira este e entra com id novo.
    vi.mocked(toast.error).mockClear();
    (options.action as unknown as { onClick: () => void }).onClick();
    await vi.waitFor(() => expect(toast.error).toHaveBeenCalled());
    expect(toast.dismiss).toHaveBeenCalledWith(options.id);
    const again = (vi.mocked(toast.error).mock.calls[0]![1] as { id: string }).id;
    expect(again).toMatch(/^pos-paper-PDV-042#/);
    // Reabrir o painel: a falha volta à linha, e o aviso atrás do véu (sem toque) sai.
    await w.setProps({ open: true });
    expect((await line("danfe")).tone).toBe("failed");
    expect(toast.dismiss).toHaveBeenCalledWith(again);
    w.unmount();
  });
});
