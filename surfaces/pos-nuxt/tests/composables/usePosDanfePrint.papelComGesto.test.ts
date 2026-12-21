import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { computed } from "vue";
import { toast } from "vue-sonner";
import { mockNuxtImport } from "@nuxt/test-utils/runtime";

import { useCounterAgent } from "~/composables/useCounterAgent";
import { paperNoticeId, usePosDanfePrint } from "~/composables/usePosDanfePrint";
import { danfePaperLine } from "~/presentation/saleResult";

import { makeProjection } from "./_posSaleHarness";

// DEV-2026-1496 (fotos do passo a passo do dono, 21/12/2026). Dois defeitos do
// papel da DANFE vistos na tela de verdade:
// - a impressora que não confirma o papel saía num aviso VERDE com o sinal de
//   feito: o operador lia sucesso. Sem confirmação o tom é de atenção e a tela
//   diz o gesto: conferir a bobina e, se não saiu, Imprimir de novo;
// - o agente fora do ar dizia "O agente da estação não está rodando.": termo
//   interno, sem saída. A frase diz o que está desligado e o que fazer.

const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn() }));

mockNuxtImport("$fetch", () => fetchMock);
mockNuxtImport("useRuntimeConfig", () => () => ({ app: { baseURL: "/" }, public: { djangoBaseUrl: "" } }));

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn(), dismiss: vi.fn() } }));

const AGENT = { agent_url: "http://127.0.0.1:47811", token: "token-do-balcao" };

function server() {
  fetchMock.mockImplementation((url: string) => {
    if (String(url).endsWith("/print-outcome/")) return Promise.resolve({ ok: true });
    return Promise.resolve({ payload_b64: "QQ==", title: "DANFE" });
  });
}

function reported() {
  return fetchMock.mock.calls
    .filter(([url]) => String(url).endsWith("/print-outcome/"))
    .map(([, init]) => (init as { body: unknown }).body);
}

/** O balcão de verdade: a DANFE vai pelo `useCounterAgent` até o agente na loopback. */
function counter(lineShows?: (orderRef: string) => boolean) {
  const pos = computed(() => makeProjection({ device_agent: { can_print: true, ...AGENT } }));
  const agent = useCounterAgent(pos);
  return usePosDanfePrint(pos, agent, { lineShows });
}

function agentAnswers(paper: "confirmed" | "unconfirmed") {
  vi.stubGlobal("fetch", vi.fn(() => Promise.resolve({
    ok: true, status: 200, json: () => Promise.resolve({ ok: true, paper, paper_reason: "" }),
  })));
}

describe("o papel da DANFE diz o gesto quando não está provado", () => {
  beforeEach(() => {
    fetchMock.mockReset();
    vi.mocked(toast.error).mockReset();
    vi.mocked(toast.success).mockReset();
    vi.mocked(toast.warning).mockReset();
  });
  afterEach(() => vi.unstubAllGlobals());

  it("impressora que não confirma o papel: atenção com Imprimir de novo, nunca o aviso de sucesso", async () => {
    server();
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve({
      ok: true,
      status: 200,
      json: () => Promise.resolve({ ok: true, paper: "unconfirmed", paper_reason: "a impressora não informa o estado nesta estação" }),
    })));
    const danfe = counter();

    await danfe.printNow("NB-2002");

    expect(toast.success).not.toHaveBeenCalled();
    expect(toast.warning).toHaveBeenCalledWith(
      "DANFE de NB-2002 enviada à impressora, sem confirmação de papel. Confira se o papel saiu; se não saiu, toque em Imprimir de novo.",
      expect.objectContaining({ id: paperNoticeId("NB-2002"), action: expect.objectContaining({ label: "Imprimir de novo" }) }),
    );
    expect(danfePaperLine(danfe.papers["NB-2002"] ?? null)?.tone).toBe("check");
    // O servidor segue sabendo que foi enviada sem papel confirmado.
    expect(reported()).toEqual([
      { document: "danfe", status: "sent", detail: "a impressora não informa o estado nesta estação" },
    ]);
  });

  it("papel confirmado: só então o aviso de sucesso", async () => {
    server();
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve({
      ok: true, status: 200, json: () => Promise.resolve({ ok: true, paper: "confirmed", paper_reason: "" }),
    })));
    const danfe = counter();

    await danfe.printNow("NB-2001");

    expect(toast.success).toHaveBeenCalledWith("DANFE de NB-2001 impressa.");
    expect(toast.warning).not.toHaveBeenCalled();
    expect(danfePaperLine(danfe.papers["NB-2001"] ?? null)).toEqual({ text: "DANFE impressa.", tone: "ok" });
  });

  it("agente fora do ar: a frase diz o que está desligado e o gesto, na língua do balcão", async () => {
    server();
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new TypeError("Failed to fetch"))));
    const danfe = counter();

    await danfe.printNow("NB-2004");

    const line = danfePaperLine(danfe.papers["NB-2004"] ?? null);
    expect(line).toEqual({
      text: "A DANFE não saiu na impressora: O programa da impressora não está ligado neste computador. Reinicie o computador ou chame o gerente.",
      tone: "failed",
    });
    expect(line?.text).not.toMatch(/agente|estação/);
    expect(toast.error).toHaveBeenCalledWith(
      expect.stringContaining("Reinicie o computador ou chame o gerente."),
      expect.objectContaining({ action: expect.objectContaining({ label: "Imprimir de novo" }) }),
    );
  });

  // O aviso num lugar só (dono, 21/12/2026: "o aviso vai ficar em 2 lugares na tela?").
  it("na tela do pedido, a falha é só a linha; ao sair da tela sem agir, vira o aviso sem prazo", async () => {
    server();
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new TypeError("Failed to fetch"))));
    let shown = "NB-3001";
    const danfe = counter((orderRef) => orderRef === shown);

    await danfe.printNow("NB-3001");

    expect(danfePaperLine(danfe.papers["NB-3001"] ?? null)?.tone).toBe("failed");
    expect(toast.error).not.toHaveBeenCalled();

    shown = "";
    danfe.leftScreen("NB-3001");
    expect(toast.error).toHaveBeenCalledWith(
      expect.stringContaining("A DANFE de NB-3001 não saiu na impressora"),
      expect.objectContaining({ duration: Infinity, action: expect.objectContaining({ label: "Imprimir de novo" }) }),
    );
  });

  it("na tela, o papel sem confirmação e o impresso ficam só na linha; o já visto não vira aviso ao sair", async () => {
    server();
    const danfe = counter(() => true);

    agentAnswers("unconfirmed");
    await danfe.printNow("NB-3002");
    agentAnswers("confirmed");
    await danfe.printNow("NB-3003");
    danfe.leftScreen("NB-3002");
    danfe.leftScreen("NB-3003");

    expect(danfePaperLine(danfe.papers["NB-3002"] ?? null)?.tone).toBe("check");
    expect(danfePaperLine(danfe.papers["NB-3003"] ?? null)?.tone).toBe("ok");
    expect(toast.warning).not.toHaveBeenCalled();
    expect(toast.success).not.toHaveBeenCalled();
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("a falha resolvida na tela não volta como aviso ao sair", async () => {
    server();
    const danfe = counter(() => true);
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new TypeError("Failed to fetch"))));
    await danfe.printNow("NB-3004");
    agentAnswers("confirmed");
    await danfe.printNow("NB-3004");

    danfe.leftScreen("NB-3004");

    expect(toast.error).not.toHaveBeenCalled();
  });
});
