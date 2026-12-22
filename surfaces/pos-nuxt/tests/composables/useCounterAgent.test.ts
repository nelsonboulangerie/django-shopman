import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { toast } from "vue-sonner";
import { computed, ref } from "vue";

import type { POSCashDrawerProjection, POSDeviceAgentProjection, POSProjection } from "~/types/pos";
import { useCounterAgent } from "~/composables/useCounterAgent";

import { makeProjection } from "./_posSaleHarness";

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

const AGENT: POSCashDrawerProjection = {
  adapter: "agent",
  can_kick: true,
  open_on_cash_sale: true,
  agent_url: "http://127.0.0.1:47811",
  token: "token-do-balcao",
  pulse: { pin: 0, on_ms: 50, off_ms: 500 },
};

/** A IMPRESSORA do balcão — capacidade própria, ligada à parte no Admin. */
const PRINTER: POSDeviceAgentProjection = {
  can_print: true,
  agent_url: "http://127.0.0.1:47811",
  token: "token-do-balcao",
};

// `null` = terminal que não declarou gaveta. Não use `undefined`: passar
// `undefined` para um parâmetro com default reativa o default (aqui, AGENT).
//
// A impressora acompanha a gaveta por default porque um terminal com gaveta
// por agente TEM agente — mas os dois lados são passáveis em separado, que é
// justamente a combinação que quebrava o balcão.
function makeDrawer(
  cash_drawer: POSCashDrawerProjection | null = AGENT,
  device_agent: POSDeviceAgentProjection | null = PRINTER,
) {
  const posValue = ref<POSProjection | null>(
    makeProjection({
      cash_drawer: cash_drawer ?? undefined,
      device_agent: device_agent ?? undefined,
    }),
  );
  return useCounterAgent(computed(() => posValue.value));
}

/** Balcão como o dono configurou: bobina ligada, gaveta de chave. */
function makePrinterOnlyCounter() {
  return makeDrawer({ adapter: "manual", can_kick: false, open_on_cash_sale: false }, PRINTER);
}

function stubFetch(impl: (url: string, init?: RequestInit) => unknown) {
  const spy = vi.fn((url: string, init?: RequestInit) => Promise.resolve(impl(url, init)));
  vi.stubGlobal("fetch", spy);
  return spy;
}

const okResponse = (body: unknown) => ({ ok: true, status: 200, json: () => Promise.resolve(body) });

describe("useCounterAgent — o caminho físico da gaveta", () => {
  beforeEach(() => vi.mocked(toast.error).mockClear());
  afterEach(() => vi.unstubAllGlobals());

  it("manda token, motivo e o pulso que o terminal configurou", async () => {
    const fetchSpy = stubFetch(() => okResponse({ ok: true, queue: "TM-T20" }));
    const drawer = makeDrawer();

    expect(await drawer.kick("cash_sale")).toBe(true);

    const [url, init] = fetchSpy.mock.calls[0]!;
    expect(url).toBe("http://127.0.0.1:47811/kick");
    expect(JSON.parse(init!.body as string)).toEqual({
      token: "token-do-balcao",
      reason: "cash_sale",
      pulse: { pin: 0, on_ms: 50, off_ms: 500 },
    });
  });

  it("balcão de gaveta com chave não bate no agente", async () => {
    const fetchSpy = stubFetch(() => okResponse({ ok: true }));
    const drawer = makeDrawer({ adapter: "manual", can_kick: false, open_on_cash_sale: false });

    expect(await drawer.kick("cash_sale")).toBe(false);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("terminal sem gaveta configurada não bate no agente", async () => {
    const fetchSpy = stubFetch(() => okResponse({ ok: true }));
    const drawer = makeDrawer(null);

    expect(await drawer.kick("cash_sale")).toBe(false);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("gaveta que não abriu AVISA — falha calada é o operador culpando a chave", async () => {
    stubFetch(() => ({ ok: false, status: 502, json: () => Promise.resolve({ error: "fila inexistente" }) }));
    const drawer = makeDrawer();

    expect(await drawer.kick("cash_sale")).toBe(false);
    expect(vi.mocked(toast.error).mock.calls[0]![0]).toContain("fila inexistente");
  });

  it("agente desligado vira instrução, não nome de exceção", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new TypeError("Failed to fetch"))));
    const drawer = makeDrawer();

    expect(await drawer.kick("cash_sale")).toBe(false);
    expect(vi.mocked(toast.error).mock.calls[0]![0]).toContain("não está ligado neste computador");
  });

  it("nunca lança: a venda já aconteceu, e a tela não pode cair junto", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new Error("qualquer coisa"))));
    const drawer = makeDrawer();

    await expect(drawer.kick("cash_sale")).resolves.toBe(false);
  });

  it("opensOnCashSale respeita o dono que desligou a abertura automática", () => {
    expect(makeDrawer({ ...AGENT, open_on_cash_sale: false }).opensOnCashSale.value).toBe(false);
    expect(makeDrawer().opensOnCashSale.value).toBe(true);
  });

  it("a sonda relata a fila, sem prometer que a gaveta abriu", async () => {
    stubFetch(() => okResponse({ ok: true, queue: "TM-T20" }));
    const drawer = makeDrawer();

    const result = await drawer.probe();
    expect(result.ok).toBe(true);
    expect(result.message).toContain("TM-T20");
  });

  it("a sonda devolve o motivo do CUPS quando a fila não aceita trabalho", async () => {
    stubFetch(() => okResponse({ ok: false, reason: "fila pausada" }));
    const drawer = makeDrawer();

    expect(await drawer.probe()).toEqual({ ok: false, message: "fila pausada" });
  });

  it("sondar um balcão sem agente nenhum explica as DUAS capacidades que faltam", async () => {
    // A sonda é do AGENTE, não da gaveta: a frase precisa dizer o que falta de
    // cada lado, senão o operador conserta o periférico errado.
    const drawer = makeDrawer({ adapter: "manual", can_kick: false, open_on_cash_sale: false }, null);
    const message = (await drawer.probe()).message;
    expect(message).toContain("Impressora");
    expect(message).toContain("Gaveta");
  });

  it("balcão de bobina e gaveta de chave AINDA sonda — o agente existe lá", async () => {
    const fetchSpy = stubFetch(() => okResponse({ ok: true, queue: "TM-T20" }));
    const result = await makePrinterOnlyCounter().probe();

    expect(result.ok).toBe(true);
    expect(result.message).toContain("TM-T20");
    expect(fetchSpy.mock.calls[0]![0]).toBe("http://127.0.0.1:47811/health");
  });
});

describe("useCounterAgent — impressora e gaveta são capacidades SEPARADAS", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("imprime num balcão com bobina e gaveta de chave", async () => {
    // A regressão inteira mora aqui: `can_kick: false` recusava recibo, DANFE,
    // ficha e comprovante de caixa num terminal cuja impressora estava sã.
    const fetchSpy = stubFetch(() => okResponse({ ok: true, job_id: "42" }));
    const counter = makePrinterOnlyCounter();

    expect(counter.canKick.value).toBe(false);
    expect(counter.canPrint.value).toBe(true);

    const outcome = await counter.print("Zm9v", "recibo");

    expect(outcome.status).toBe("printed");
    const [url, init] = fetchSpy.mock.calls[0]!;
    expect(url).toBe("http://127.0.0.1:47811/print");
    expect(JSON.parse(init!.body as string)).toMatchObject({
      token: "token-do-balcao",
      payload_b64: "Zm9v",
      title: "recibo",
    });
  });

  it("sem impressora a recusa fala de IMPRESSORA, nunca de gaveta", async () => {
    // Frase de gaveta num balcão que só não tem bobina mandava o operador
    // procurar defeito no periférico errado.
    const fetchSpy = stubFetch(() => okResponse({ ok: true }));
    const counter = makeDrawer(AGENT, null);

    const outcome = await counter.print("Zm9v", "recibo");

    expect(outcome.status).toBe("skipped");
    expect(outcome.detail).toContain("Impressora");
    expect(outcome.detail).not.toContain("Gaveta");
    expect(counter.printUnavailableReason.value).toBe("Impressora não configurada neste balcão. Chame o gerente.");
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("a recusa do servidor chega inteira, sem ser trocada pela da gaveta", async () => {
    const counter = makeDrawer(AGENT, {
      can_print: false,
      reason: "A impressora deste terminal está sem token. Salve o terminal no gestor para gerar um.",
    });

    expect((await counter.print("Zm9v", "recibo")).detail).toContain("sem token");
  });

  it("gaveta por agente segue chutando com o bloco dela, não com o da impressora", async () => {
    const fetchSpy = stubFetch(() => okResponse({ ok: true }));
    expect(await makePrinterOnlyCounter().kick("cash_sale")).toBe(false);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("hasAgent é a união: qualquer uma das duas capacidades acende o card", () => {
    expect(makePrinterOnlyCounter().hasAgent.value).toBe(true);
    expect(makeDrawer(AGENT, null).hasAgent.value).toBe(true);
    expect(makeDrawer(null, null).hasAgent.value).toBe(false);
  });
});

describe("useCounterAgent — a tela diz por que não dá", () => {
  it("usa o motivo que o servidor mandou", () => {
    const drawer = makeDrawer({
      adapter: "manual", can_kick: false, open_on_cash_sale: false,
      reason: "Este balcão abre a gaveta com a chave: o PDV não tem como abrir.",
    });
    expect(drawer.unavailableReason.value).toContain("chave");
  });

  it("terminal que não mandou motivo ainda assim explica algo útil", () => {
    // Card mudo é pior que card ausente: o operador fica sem próximo passo.
    // Quem lê é o balcão: o próximo passo é chamar o gerente (beta 05/11, PDV-11).
    expect(makeDrawer(null).unavailableReason.value).toBe("Gaveta não configurada neste balcão. Chame o gerente.");
  });
});

describe("useCounterAgent — versão do agente no balcão", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("a sonda mostra a versão que a estação roda", () => {
    // Sem rede nem pendrive, comparar com o Admin é a única forma de saber se
    // a máquina do caixa está atrasada.
    stubFetch(() => okResponse({ ok: true, queue: "TM-T20", build: "a1b2c3d4" }));
    return makeDrawer().probe().then((r) => {
      expect(r.ok).toBe(true);
      expect(r.message).toContain("a1b2c3d4");
    });
  });

  it("agente antigo, sem carimbo, não quebra a sonda", () => {
    stubFetch(() => okResponse({ ok: true, queue: "TM-T20" }));
    return makeDrawer().probe().then((r) => {
      expect(r.ok).toBe(true);
      expect(r.message).toContain("TM-T20");
    });
  });
});

describe("agente velho — o defeito tem que se explicar sozinho", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("traduz o 404 do agente em reinstalar o programa, não repete 'rota desconhecida'", async () => {
    // O agente responde 404 com o próprio jargão quando não conhece a rota. Foi
    // o que aconteceu no balcão: agente anterior ao /print, e a tela mandava o
    // operador procurar defeito na impressora.
    stubFetch(() => ({
      ok: false,
      status: 404,
      json: () => Promise.resolve({ ok: false, error: "rota desconhecida" }),
    }));
    const drawer = makeDrawer();

    const outcome = await drawer.print("Zm9v", "comprovante:sangria");

    expect(outcome.status).toBe("failed");
    expect(outcome.detail).toContain("desatualizado");
    expect(outcome.detail).toContain("reinstalar o programa");
    expect(outcome.detail).not.toContain("rota desconhecida");
  });

  it("erro que NÃO é 404 continua chegando com o motivo do agente", async () => {
    // Fila pausada, cabo solto, token errado: aí a frase do agente é a
    // informação útil, e trocá-la por "reinstale" mandaria o operador refazer
    // uma instalação que está correta.
    stubFetch(() => ({
      ok: false,
      status: 502,
      json: () => Promise.resolve({ ok: false, error: "fila 'TM-T20' não aceita trabalho" }),
    }));
    const drawer = makeDrawer();

    const outcome = await drawer.print("Zm9v", "comprovante:sangria");

    expect(outcome.status).toBe("failed");
    expect(outcome.detail).toContain("não aceita trabalho");
    expect(outcome.detail).not.toContain("desatualizado");
  });
});

// ── readState: a gaveta está aberta AGORA? ────────────────────────────────

describe("useCounterAgent — readState nunca chuta", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("lê pelo GET /drawer, sem token, e devolve o que o agente MEDIU", async () => {
    const fetchSpy = stubFetch(() => okResponse({ known: true, open: true, raw: "0x12" }));
    const drawer = makeDrawer();

    expect(await drawer.readState()).toEqual({ known: true, open: true, raw: "0x12" });

    const [url, init] = fetchSpy.mock.calls[0]!;
    expect(url).toBe("http://127.0.0.1:47811/drawer");
    expect(init!.method).toBe("GET");
    expect(init!.body).toBeUndefined();
  });

  it("gaveta fechada é sabidamente fechada", async () => {
    stubFetch(() => okResponse({ known: true, open: false, raw: "0x16" }));
    expect(await makeDrawer().readState()).toEqual({ known: true, open: false, raw: "0x16" });
  });

  it("estação que nunca mediu diz 'não sei' com o motivo, não um palpite", async () => {
    stubFetch(() => okResponse({ known: false, reason: "esta estacao nunca mediu a gaveta." }));
    const state = await makeDrawer().readState();
    expect(state.known).toBe(false);
    expect(state).toMatchObject({ reason: expect.stringContaining("nunca mediu") });
  });

  it("agente fora do ar é 'não sei', nunca exceção: a trava não pode parar o balcão", async () => {
    stubFetch(() => { throw new TypeError("Failed to fetch"); });
    const state = await makeDrawer().readState();
    expect(state.known).toBe(false);
  });

  it("agente antigo (404 na rota) é 'não sei'", async () => {
    stubFetch(() => ({ ok: false, status: 404, json: () => Promise.resolve({ error: "rota desconhecida" }) }));
    const state = await makeDrawer().readState();
    expect(state.known).toBe(false);
  });

  it("balcão de gaveta com chave não bate no agente e não sabe", async () => {
    const fetchSpy = stubFetch(() => okResponse({ known: true, open: true }));
    const state = await makeDrawer({ adapter: "manual", can_kick: false, open_on_cash_sale: false }).readState();
    expect(state.known).toBe(false);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("resposta malformada (known sem open) é 'não sei'", async () => {
    stubFetch(() => okResponse({ known: true }));
    expect((await makeDrawer().readState()).known).toBe(false);
  });
});

// DEV-2026-1483: a medição da gaveta pela tela, com token, sem nunca lançar.
describe("useCounterAgent — calibrate liga a trava pela tela", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("manda o passo com o token ao agente e devolve ok", async () => {
    const fetchSpy = stubFetch(() => okResponse({ ok: true, step: "closed" }));

    expect(await makeDrawer().calibrate("closed")).toEqual({ ok: true, reason: "" });

    const [url, init] = fetchSpy.mock.calls[0]!;
    expect(url).toBe("http://127.0.0.1:47811/drawer/calibrate");
    expect(JSON.parse(String(init!.body))).toEqual({ token: "token-do-balcao", step: "closed" });
  });

  it("impressora que não informa a gaveta é resposta com o motivo, não exceção", async () => {
    stubFetch(() => okResponse({ ok: false, readable: false, reason: "a impressora nao devolveu nada" }));
    expect(await makeDrawer().calibrate("open")).toEqual({ ok: false, reason: "a impressora nao devolveu nada" });
  });
});
