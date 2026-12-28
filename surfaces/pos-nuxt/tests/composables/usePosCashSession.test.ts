import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { toast } from "vue-sonner";
import { computed, ref } from "vue";

import type { Action, POSProjection } from "~/types/pos";
import { useCounterAgent } from "~/composables/useCounterAgent";
import { usePosCashSession } from "~/composables/usePosCashSession";
import { LOCAL_DEVICE_AGENT_NOT_RUNNING_MESSAGE } from "../../../operator-kit/app/utils/localDeviceAgent";

import { makeProjection } from "./_posSaleHarness";

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn() } }));

function makeCashSession(opts: {
  projection?: POSProjection | null;
  actionCall?: ReturnType<typeof vi.fn>;
} = {}) {
  const posValue = ref<POSProjection | null>(
    opts.projection === undefined ? makeProjection() : opts.projection,
  );
  const actionsValue = ref<Action[]>([]);
  const actionCall = opts.actionCall ?? vi.fn().mockResolvedValue({});
  const refresh = vi.fn().mockResolvedValue(undefined);
  const session = usePosCashSession({
    pos: computed(() => posValue.value),
    actions: computed(() => actionsValue.value),
    refresh,
    action: { call: actionCall },
  });
  return { session, posValue, actionCall, refresh };
}

describe("usePosCashSession — sessão de caixa (antesala)", () => {
  beforeEach(() => {
    vi.mocked(toast.error).mockClear();
  });

  it("movementKinds cai no default quando a capability não veio", () => {
    const { session } = makeCashSession();
    expect(session.movementKinds.value).toEqual(["sangria", "suprimento"]);
  });

  it("movementKinds lê a capability do contrato quando presente", () => {
    const projection = makeProjection({
      checkout: {
        intent_version: 1,
        capabilities: { cash_management: { movement_kinds: ["sangria"] } },
      } as POSProjection["checkout"],
    });
    const { session } = makeCashSession({ projection });
    expect(session.movementKinds.value).toEqual(["sangria"]);
  });

  it("shiftRequiredForSale segue o contrato (default seguro = exigido)", () => {
    const { session } = makeCashSession();
    expect(session.shiftRequiredForSale.value).toBe(true);
    const optOut = makeProjection({
      checkout: {
        intent_version: 1,
        capabilities: { cash_management: { requires_open_shift_for_sale: false } },
      } as POSProjection["checkout"],
    });
    const { session: relaxed } = makeCashSession({ projection: optOut });
    expect(relaxed.shiftRequiredForSale.value).toBe(false);
  });

  it("abrir caixa envia valor + terminal, dá refresh e devolve true", async () => {
    const { session, actionCall, refresh } = makeCashSession();
    const ok = await session.openCashShift("50,00");
    expect(ok).toBe(true);
    expect(actionCall).toHaveBeenCalledWith(
      "/api/v1/backstage/pos/cash/open/",
      { body: expect.objectContaining({ opening_amount: "50,00", terminal_ref: "T1" }) },
    );
    expect(refresh).toHaveBeenCalled();
  });

  it("abrir caixa guarda o fundo que ficou no livro, e não o digitado", async () => {
    const { session } = makeCashSession({ actionCall: vi.fn().mockResolvedValue({ ok: true, float_q: 8000 }) });
    await session.openCashShift("100,00");
    expect(session.recordedFloatQ.value).toBe(8000);
  });

  it("falha vira aviso no diálogo e devolve false (sem engolir silenciosamente)", async () => {
    const actionCall = vi.fn().mockRejectedValue(new Error("boom"));
    const { session, refresh } = makeCashSession({ actionCall });
    const ok = await session.closeCashShift({ amount: "10", notes: "" });
    expect(ok).toBe(false);
    // O diálogo do fechamento está aberto: o aviso mora nele, não num toast atrás do véu.
    expect(session.cashFailure.value?.gesture).toBe("close_shift");
    expect(session.cashFailure.value?.message).toContain("O caixa não fechou.");
    expect(toast.error).not.toHaveBeenCalled();
    expect(refresh).not.toHaveBeenCalled();
    expect(session.busy.value).toBe(false);
  });

  it("guarda de reentrância: busy bloqueia novo comando", async () => {
    const { session, actionCall } = makeCashSession();
    session.busy.value = true;
    const ok = await session.registerCashMovement({ kind: "sangria", amount: "5", reason: "troco" });
    expect(ok).toBe(false);
    expect(actionCall).not.toHaveBeenCalled();
  });

  // O "fechar turno bloqueante" saiu com a custódia da gaveta: não existe mais
  // turno de outra pessoa segurando o terminal, então não há o que destravar.
  // Fechar o caixa é um caminho só (`closeCashShift`), e é da gerência.

  it("venda sem conexão a conferir: o fechamento pede o gerente e reenvia com a assinatura", async () => {
    const actionCall = vi.fn()
      .mockRejectedValueOnce({
        status: 422,
        data: {
          detail: "1 venda sem conexão está a conferir: o caixa só fecha com o gerente.",
          error: { code: "manager_approval_required" },
        },
      })
      .mockResolvedValueOnce({});
    const { session } = makeCashSession({ actionCall });

    const refused = await session.closeCashShift({ amount: "100,01", notes: "" });
    expect(refused).toBe(false);
    expect(session.managerChallenge.value?.code).toBe("manager_approval_required");
    expect(toast.error).not.toHaveBeenCalled();

    const ok = await session.closeCashShift({
      amount: "100,01",
      notes: "",
      managerApproval: { username: "joyce", pin: "4321" },
    });
    expect(ok).toBe(true);
    expect(actionCall).toHaveBeenLastCalledWith(
      "/api/v1/backstage/pos/cash/close/",
      { body: expect.objectContaining({ closing_amount: "100,01", manager_approval: { username: "joyce", pin: "4321" } }) },
    );
  });

  it("as vendas a conferir vêm do turno da projeção", () => {
    const sale = {
      order_ref: "ORD-1", sku: "PAO", name: "Pão", qty_display: "1",
      catalog_price_display: "R$ 12,00", charged_price_display: "R$ 0,01", operator: "marina",
    };
    const projection = makeProjection();
    projection.cash_runtime = { ...(projection.cash_runtime as object), offline_review_sales: [sale] } as POSProjection["cash_runtime"];
    const { session } = makeCashSession({ projection });
    expect(session.offlineReviewSales.value).toEqual([sale]);
  });

  it("movimento envia kind/valor/motivo", async () => {
    const { session, actionCall } = makeCashSession();
    await session.registerCashMovement({ kind: "suprimento", amount: "20,00", reason: "troco" });
    expect(actionCall).toHaveBeenCalledWith(
      "/api/v1/backstage/pos/cash/movement/",
      { body: expect.objectContaining({ kind: "suprimento", amount: "20,00", reason: "troco" }) },
    );
  });
});

// ── Gaveta ────────────────────────────────────────────────────────────────

const AGENT_DRAWER = {
  adapter: "agent",
  can_kick: true,
  open_on_cash_sale: true,
  agent_url: "http://127.0.0.1:47811",
  token: "token-do-balcao",
  pulse: { pin: 0, on_ms: 50, off_ms: 500 },
} satisfies POSProjection["cash_drawer"];

/** A IMPRESSORA do balcão — o comprovante de caixa sai por ela, não pela gaveta. */
const AGENT_PRINTER = {
  can_print: true,
  agent_url: "http://127.0.0.1:47811",
  token: "token-do-balcao",
} satisfies POSProjection["device_agent"];

function makeDrawerSession(opts: { actionCall?: ReturnType<typeof vi.fn> } = {}) {
  const kicks: string[] = [];
  vi.stubGlobal("fetch", vi.fn((_url: string, init?: RequestInit) => {
    kicks.push(JSON.parse(init!.body as string).reason);
    return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ ok: true }) });
  }));
  const made = makeCashSession({
    projection: makeProjection({ cash_drawer: AGENT_DRAWER, device_agent: AGENT_PRINTER }),
    actionCall: opts.actionCall,
  });
  return { ...made, kicks };
}

describe("usePosCashSession — a gaveta nos momentos que não imprimem nada", () => {
  beforeEach(() => vi.mocked(toast.error).mockClear());
  afterEach(() => vi.unstubAllGlobals());

  it("sangria abre a gaveta — é onde o gancho do driver nunca chegaria", async () => {
    const { session, kicks } = makeDrawerSession();
    await session.registerCashMovement({ kind: "sangria", amount: "50", reason: "cofre" });
    expect(kicks).toEqual(["sangria"]);
  });

  it("suprimento abre a gaveta", async () => {
    const { session, kicks } = makeDrawerSession();
    await session.registerCashMovement({ kind: "suprimento", amount: "50", reason: "troco" });
    expect(kicks).toEqual(["suprimento"]);
  });

  it("movimento RECUSADO não abre a gaveta", async () => {
    // Gaveta aberta por um lançamento que o servidor negou (PIN errado, caixa
    // fechado) é dinheiro exposto sem nada justificando.
    const actionCall = vi.fn().mockRejectedValue(new Error("recusado"));
    const { session, kicks } = makeDrawerSession({ actionCall });
    await session.registerCashMovement({ kind: "sangria", amount: "50", reason: "cofre" });
    expect(kicks).toEqual([]);
  });

  it("abrir sem venda REGISTRA antes de chutar", async () => {
    const { session, actionCall, kicks } = makeDrawerSession();
    expect(await session.openDrawerWithoutSale("Troco")).toBe(true);
    expect(actionCall).toHaveBeenCalledWith(
      "/api/v1/backstage/pos/cash/drawer-open/",
      { body: expect.objectContaining({ reason: "Troco" }) },
    );
    expect(kicks).toEqual(["no_sale"]);
  });

  it("se o registro falhar, a gaveta NÃO abre — senão volta o buraco da chave", async () => {
    const actionCall = vi.fn().mockRejectedValue(new Error("sem turno"));
    const { session, kicks } = makeDrawerSession({ actionCall });
    expect(await session.openDrawerWithoutSale("Troco")).toBe(false);
    expect(kicks).toEqual([]);
  });

  // DEV-2026-1498 (#5637): o Balcão com o programa da impressora caído não é tablet. Abrir
  // sem venda ali vai pelo chute local, que diz na hora por que a gaveta não abriu; o
  // tablet (onde o agente nunca respondeu) segue pelo relay.
  function relayCounter(answeredBefore: boolean) {
    const values = new Map<string, string>();
    vi.stubGlobal("localStorage", {
      getItem: (key: string) => values.get(key) ?? null,
      setItem: (key: string, value: string) => values.set(key, value),
      removeItem: (key: string) => values.delete(key),
    });
    const answering = { now: answeredBefore };
    vi.stubGlobal("fetch", vi.fn(() => answering.now
      ? Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ ok: true, queue: "TM-T20" }) })
      : Promise.reject(new TypeError("Failed to fetch"))));
    const projection = makeProjection({
      cash_drawer: AGENT_DRAWER,
      device_agent: AGENT_PRINTER,
      drawer_relay: { available: true, online: false, terminal_label: "Balcão", reason: "" },
    });
    const actionCall = vi.fn().mockResolvedValue({ ok: true });
    return { projection, answering, ...makeCashSession({ projection, actionCall }) };
  }
  const vias = (actionCall: ReturnType<typeof vi.fn>) =>
    actionCall.mock.calls.map(([, init]) => (init as { body: Record<string, unknown> }).body.via);

  it("no Balcão com o programa caído, abrir sem venda diz na hora a frase do programa desligado", async () => {
    const { session, projection, answering, actionCall } = relayCounter(true);
    // A sonda de saúde do Balcão: o agente respondeu aqui; depois o programa caiu.
    expect((await useCounterAgent(computed(() => projection)).probe()).ok).toBe(true);
    answering.now = false;
    expect(await session.openDrawerWithoutSale("Troco")).toBe(false);
    expect(vias(actionCall)).toEqual(["local"]);
    expect(session.cashFailure.value?.message).toBe(
      `A gaveta não abriu: ${LOCAL_DEVICE_AGENT_NOT_RUNNING_MESSAGE} A abertura ficou registrada no turno. Tente de novo ou abra com a chave.`,
    );
  });

  it("no tablet (o agente nunca respondeu aqui), abrir sem venda segue pelo relay", async () => {
    const { session, actionCall } = relayCounter(false);
    await session.openDrawerWithoutSale("Troco");
    expect(vias(actionCall)).toEqual(["relay"]);
  });

  it("balcão de gaveta com chave não oferece o botão", () => {
    const { session } = makeCashSession({
      projection: makeProjection({
        cash_drawer: { adapter: "manual", can_kick: false, open_on_cash_sale: false },
      }),
    });
    expect(session.canOpenDrawer.value).toBe(false);
  });
});

describe("usePosCashSession — o comprovante sai sozinho e o resultado é registrado", () => {
  beforeEach(() => vi.mocked(toast.error).mockClear());
  afterEach(() => vi.unstubAllGlobals());

  function makeReceiptSession(opts: { agentFails?: boolean; paper?: "confirmed" | "unconfirmed"; resultFails?: number } = {}) {
    let resultFailures = opts.resultFails ?? 0;
    const agentCalls: string[] = [];
    vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
      agentCalls.push(String(url));
      // Agente fora: a sonda `no-cors` do diagnóstico também não acha ninguém na porta.
      if (opts.agentFails && (String(url).endsWith("/print") || init?.mode === "no-cors")) {
        return Promise.reject(new TypeError("Failed to fetch"));
      }
      const paper = opts.paper ?? "confirmed";
      const answer = { ok: true, job_id: "42", paper, paper_reason: paper === "confirmed" ? "" : "a impressora não informa o papel" };
      return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(answer) });
    }));

    const servidor: { path: string; body?: Record<string, unknown>; method?: string }[] = [];
    const actionCall = vi.fn((path: string, opts2?: { method?: string; body?: Record<string, unknown> }) => {
      servidor.push({ path, body: opts2?.body, method: opts2?.method });
      // `includes`, não `endsWith`: o GET agora carrega query (`terminal_ref`,
      // e `reprint=1` na segunda via).
      if (path.includes("/receipt/") && opts2?.method === "GET") {
        return Promise.resolve({ payload_b64: "SEVMTE8=", title: "comprovante:sangria:77" });
      }
      if (path.endsWith("/receipt/") && opts2?.body && resultFailures > 0) {
        resultFailures -= 1;
        return Promise.reject(new Error("rede caiu"));
      }
      if (path.includes("/cash/movement/")) {
        return Promise.resolve({ ok: true, entry_id: 77 });
      }
      return Promise.resolve({ ok: true, entry_id: 77 });
    });

    const made = makeCashSession({
      projection: makeProjection({ cash_drawer: AGENT_DRAWER, device_agent: AGENT_PRINTER }),
      actionCall,
    });
    return { ...made, servidor, agentCalls };
  }

  it("sangria imprime sozinha — testemunha não pode depender de clique", async () => {
    const { session, servidor, agentCalls } = makeReceiptSession();
    await session.registerCashMovement({ kind: "sangria", amount: "50", reason: "cofre" });
    await new Promise((r) => setTimeout(r, 10));

    expect(agentCalls.some((u) => u.endsWith("/print"))).toBe(true);
    // O comprovante sai da LINHA do livro (`entry_id`), não de um "movimento".
    expect(servidor.some((c) => c.path === "/api/v1/backstage/pos/cash/entry/77/receipt/")).toBe(true);
    const registro = servidor.find((c) => c.path.endsWith("/receipt/") && c.body);
    expect(registro?.body).toMatchObject({ status: "printed" });
  });

  it("papel sem confirmação da impressora vai ao livro como sent, nunca printed (#5652)", async () => {
    const { session, servidor } = makeReceiptSession({ paper: "unconfirmed" });
    await session.registerCashMovement({ kind: "sangria", amount: "50", reason: "cofre" });
    await new Promise((r) => setTimeout(r, 10));

    const registros = servidor.filter((c) => c.path.endsWith("/receipt/") && c.body);
    expect(registros.map((c) => c.body?.status)).toEqual(["sent"]);
    expect(registros[0]?.body).toMatchObject({ job_id: "42", paper_reason: "a impressora não informa o papel", reprint: false });
  });

  // O estado do reenvio é a verdade (#5652): o aviso da tela deriva dele, nunca de um toast.
  const registrosDoPapel = (servidor: { path: string; body?: unknown }[]) =>
    servidor.filter((c) => c.path.endsWith("/receipt/") && c.body);
  const estados = (session: { receiptLedger?: { value: Record<string, { state: string }> } }) =>
    Object.values(session.receiptLedger?.value ?? {}).map((item) => item.state);

  it("o resultado do papel que a rede derrubou chega ao livro na terceira tentativa, sem aviso (#5652)", async () => {
    vi.useFakeTimers();
    try {
      const { session, servidor } = makeReceiptSession({ resultFails: 2 });
      if (session.receiptLedger) session.receiptLedger.value = {};
      void session.reprintMovementReceipt(77);
      await vi.advanceTimersByTimeAsync(10_000);

      expect(registrosDoPapel(servidor)).toHaveLength(3);
      expect(estados(session)).toEqual(["done"]);
      expect(session.receiptLedgerAlerts?.value).toEqual([]);
    } finally {
      vi.useRealTimers();
    }
  });

  it("o resultado que nunca chega ao livro vira aviso da tela com Enviar de novo, que não envia em dobro (#5652)", async () => {
    vi.useFakeTimers();
    try {
      const { session, servidor } = makeReceiptSession({ resultFails: 4 });
      if (session.receiptLedger) session.receiptLedger.value = {};
      void session.reprintMovementReceipt(77);
      await vi.advanceTimersByTimeAsync(10_000);

      expect(registrosDoPapel(servidor)).toHaveLength(3);
      expect(estados(session)).toEqual(["failed"]);
      const [aviso] = session.receiptLedgerAlerts?.value ?? [];
      expect(aviso?.color).toBe("warning");
      expect(aviso?.title).toContain("O livro-caixa não recebeu o resultado do comprovante");
      expect(aviso?.action).toMatchObject({ label: "Enviar de novo", disabled: false });

      // Enviando: o gesto fica desligado no aviso, e o segundo toque não chama o servidor.
      aviso?.action?.onSelect?.(new Event("click"));
      expect(estados(session)).toEqual(["sending"]);
      expect(session.receiptLedgerAlerts?.value[0]?.action).toMatchObject({ loading: true, disabled: true });
      session.receiptLedgerAlerts?.value[0]?.action?.onSelect?.(new Event("click"));
      await vi.advanceTimersByTimeAsync(1_500);
      // A quarta falhou, a quinta (depois de 1 s) passou: duas chamadas, nunca três.
      expect(registrosDoPapel(servidor)).toHaveLength(5);
      expect(estados(session)).toEqual(["done"]);
      // O aviso some porque o estado mudou; a notícia curta não tem ação nem dura para sempre.
      expect(session.receiptLedgerAlerts?.value).toEqual([]);
      expect(vi.mocked(toast.success).mock.calls.at(-1)).toEqual(["Resultado do comprovante registrado no livro-caixa."]);
    } finally {
      vi.useRealTimers();
    }
  });

  it("papel que NÃO saiu vira registro de falha, com motivo", async () => {
    // Sem isto, papel que faltou pareceria papel que alguém escondeu.
    const { session, servidor } = makeReceiptSession({ agentFails: true });
    await session.registerCashMovement({ kind: "sangria", amount: "50", reason: "cofre" });
    await new Promise((r) => setTimeout(r, 10));

    const registro = servidor.find((c) => c.path.endsWith("/receipt/") && c.body);
    expect(registro?.body?.status).toBe("failed");
    expect(String(registro?.body?.detail)).toContain("não está ligado neste computador");
    expect(vi.mocked(toast.error)).toHaveBeenCalled();
  });

  it("a falha de impressão NÃO desfaz o movimento", async () => {
    // O dinheiro já saiu e o registro já existe; travar o caixa porque a
    // impressora emperrou é remédio pior que a doença.
    const { session } = makeReceiptSession({ agentFails: true });
    const ok = await session.registerCashMovement({ kind: "sangria", amount: "50", reason: "cofre" });
    expect(ok).toBe(true);
  });

  it("movimento RECUSADO não imprime nada", async () => {
    // Comprovante de sangria que o servidor negou (PIN errado, caixa fechado)
    // seria papel atestando dinheiro que não saiu.
    const agentCalls: string[] = [];
    vi.stubGlobal("fetch", vi.fn((url: string) => {
      agentCalls.push(String(url));
      return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ ok: true }) });
    }));
    const actionCall = vi.fn().mockRejectedValue(new Error("recusado"));
    const { session } = makeCashSession({
      projection: makeProjection({ cash_drawer: AGENT_DRAWER, device_agent: AGENT_PRINTER }),
      actionCall,
    });

    const ok = await session.registerCashMovement({ kind: "sangria", amount: "50", reason: "cofre" });
    await new Promise((r) => setTimeout(r, 10));

    expect(ok).toBe(false);
    expect(agentCalls).toEqual([]);
  });

  it("a segunda via pede ?reprint=1 na linha do livro, imprime e registra", async () => {
    // A porta que a promessa "pode ser reimpresso depois" não tinha: o servidor
    // já aceitava `?reprint=1` e ninguém chamava.
    const { session, servidor, agentCalls } = makeReceiptSession();

    const ok = await session.reprintMovementReceipt(77);
    await new Promise((r) => setTimeout(r, 10));

    expect(ok).toBe(true);
    const pedido = servidor.find((c) => c.method === "GET");
    expect(pedido?.path).toContain("/cash/entry/77/receipt/");
    expect(pedido?.path).toContain("reprint=1");
    // A busca fica presa à GAVETA desta superfície, não ao primeiro terminal.
    expect(pedido?.path).toContain("terminal_ref=T1");
    expect(agentCalls.some((u) => u.endsWith("/print"))).toBe(true);
    const registro = servidor.find((c) => c.path.endsWith("/receipt/") && c.body);
    expect(registro?.body).toMatchObject({ status: "printed", reprint: true, job_id: "42" });
  });

  it("o toast de falha oferece 'Tentar de novo' — falha sem porta é beco", async () => {
    // Mesmo dialeto dos comprovantes de venda (PosRecentSales): rótulo e
    // instrução de reinício do agente vieram do #312; a porta da segunda via
    // (`reprint`) é daqui — o retry repete as MESMAS opções.
    const { session } = makeReceiptSession({ agentFails: true });
    await session.registerCashMovement({ kind: "sangria", amount: "50", reason: "cofre" });
    await new Promise((r) => setTimeout(r, 10));

    const calls = vi.mocked(toast.error).mock.calls;
    const options = calls[calls.length - 1]?.[1] as { action?: { label?: unknown } } | undefined;
    expect(options?.action?.label).toBe("Tentar de novo");
  });

  it("balcão com bobina e gaveta de CHAVE imprime o comprovante", async () => {
    // A regressão: a impressão do comprovante pendurava no flag da gaveta, e
    // este balcão — impressora ligada no Admin, gaveta de chave — não imprimia
    // nada. O dono configurou a impressora e o PDV disse que não havia uma.
    const agentCalls: string[] = [];
    vi.stubGlobal("fetch", vi.fn((url: string) => {
      agentCalls.push(String(url));
      return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ ok: true }) });
    }));
    const actionCall = vi.fn((path: string, opts?: { method?: string }) =>
      path.includes("/receipt/") && opts?.method === "GET"
        ? Promise.resolve({ payload_b64: "SEVMTE8=", title: "comprovante:sangria:77" })
        : Promise.resolve({ ok: true, entry_id: 77 }),
    );
    const { session } = makeCashSession({
      projection: makeProjection({
        cash_drawer: { adapter: "manual", can_kick: false, open_on_cash_sale: false },
        device_agent: AGENT_PRINTER,
      }),
      actionCall,
    });

    expect(session.canOpenDrawer.value).toBe(false);
    expect(session.canPrintReceipt.value).toBe(true);

    await session.registerCashMovement({ kind: "sangria", amount: "50", reason: "cofre" });
    await new Promise((r) => setTimeout(r, 10));

    expect(agentCalls.some((u) => u.endsWith("/print"))).toBe(true);
  });

  it("estação SEM impressora não fica calada — 'skipped' era falha muda", async () => {
    // O comprovante simplesmente não saía e ninguém ficava sabendo: só
    // `failed` virava toast. O operador ia procurar o papel na bobina.
    vi.mocked(toast.warning).mockClear();
    const actionCall = vi.fn((path: string, opts?: { method?: string }) =>
      path.includes("/receipt/") && opts?.method === "GET"
        ? Promise.resolve({ payload_b64: "SEVMTE8=", title: "comprovante:sangria:77" })
        : Promise.resolve({ ok: true, entry_id: 77 }),
    );
    const { session, actionCall: call } = makeCashSession({
      projection: makeProjection({
        cash_drawer: { adapter: "manual", can_kick: false, open_on_cash_sale: false },
      }),
      actionCall,
    });

    await session.registerCashMovement({ kind: "sangria", amount: "50", reason: "cofre" });
    await new Promise((r) => setTimeout(r, 10));

    const aviso = vi.mocked(toast.warning).mock.calls.at(-1);
    expect(String(aviso?.[0])).toContain("Impressora");
    // E o movimento continua registrado: avisar não pode virar desfazer.
    const registro = call.mock.calls.find(([path, o]) =>
      String(path).endsWith("/receipt/") && (o as { body?: unknown })?.body);
    expect((registro?.[1] as { body: { status: string } }).body.status).toBe("skipped");
  });
});

// ── Pedido de troco ───────────────────────────────────────────────────────
//
// O operador pede troco em vez de atravessar a loja com dinheiro até o cofre. O
// gerente traz, assina, a gaveta abre e a troca acontece no balcão.
//
// ⚠️ A regra que não pode cair: trocar é NET ZERO. Nenhuma destas chamadas pode
// virar movimento de caixa — o esperado do fechamento não pode sentir nada.

describe("usePosCashSession — pedido de troco (o dinheiro fica no balcão)", () => {
  beforeEach(() => vi.mocked(toast.error).mockClear());
  afterEach(() => vi.unstubAllGlobals());

  it("pedir troco envia valor, denominações e observação", async () => {
    const { session, actionCall } = makeCashSession();
    const ok = await session.requestChange({
      amount: "100,00", denominations: [500, 50], note: "acabou moeda",
    });
    expect(ok).toBe(true);
    expect(actionCall).toHaveBeenCalledWith(
      "/api/v1/backstage/pos/cash/change-request/",
      { body: expect.objectContaining({ amount: "100,00", denominations: [500, 50], note: "acabou moeda" }) },
    );
  });

  it("a antesala lê os pendentes do cash_runtime", () => {
    const { session } = makeCashSession({
      projection: makeProjection({
        cash_runtime: {
          pending_change_requests: [
            { ref: "a1", amount_q: 10000, amount_display: "R$ 100,00", denominations: [50], note: "", requested_by: "marina", requested_at: "" },
          ],
        } as POSProjection["cash_runtime"],
      }),
    });
    expect(session.pendingChangeRequests.value).toHaveLength(1);
    expect(session.pendingChangeRequests.value[0]!.ref).toBe("a1");
  });

  it("pendentes ausentes viram lista vazia, não explosão", () => {
    const { session } = makeCashSession();
    expect(session.pendingChangeRequests.value).toEqual([]);
  });

  it("atender manda o PIN do gerente para a ref do pedido", async () => {
    const { session, actionCall } = makeCashSession();
    await session.serveChangeRequest({ ref: "a1", managerApproval: { username: "pablo", pin: "4321" } });
    expect(actionCall).toHaveBeenCalledWith(
      "/api/v1/backstage/pos/cash/change-request/a1/serve/",
      { body: expect.objectContaining({ manager_approval: { username: "pablo", pin: "4321" } }) },
    );
  });

  it("atender abre a gaveta — é onde a troca acontece", async () => {
    const { session, kicks } = makeDrawerSession();
    await session.serveChangeRequest({ ref: "a1", managerApproval: { username: "pablo", pin: "4321" } });
    expect(kicks).toEqual(["change_request"]);
  });

  it("atendimento RECUSADO não abre a gaveta", async () => {
    // Gaveta aberta por um atendimento que o servidor negou (PIN errado, pedido
    // já resolvido) é dinheiro exposto sem nada justificando.
    const actionCall = vi.fn().mockRejectedValue(new Error("recusado"));
    const { session, kicks } = makeDrawerSession({ actionCall });
    await session.serveChangeRequest({ ref: "a1", managerApproval: { username: "pablo", pin: "4321" } });
    expect(kicks).toEqual([]);
  });

  it("cancelar bate na rota do pedido, sem corpo de dinheiro", async () => {
    const { session, actionCall } = makeCashSession();
    const ok = await session.cancelChangeRequest("a1");
    expect(ok).toBe(true);
    // "Sem corpo de dinheiro" continua valendo: nenhum campo de valor vai junto.
    // A chave de replay não é dinheiro — é a identidade DESTE gesto.
    const [, options] = actionCall.mock.calls[0]!;
    expect(Object.keys(options.body as object)).toEqual(["client_request_id"]);
  });

  it("todo comando de caixa carrega a chave de replay", async () => {
    // Sem ela o servidor não tem o que travar, e a sangria em dobro volta.
    const { session, actionCall } = makeCashSession();
    await session.registerCashMovement({ kind: "sangria", amount: "50", reason: "cofre" });
    const [, options] = actionCall.mock.calls[0]!;
    expect((options.body as Record<string, unknown>).client_request_id).toMatch(/^pos-cash:/);
  });

  it("o RETRY do mesmo lançamento reusa a chave — é o que impede a linha dobrada", async () => {
    // O caminho real: o servidor gravou, a resposta se perdeu, o operador toca de
    // novo. Chave igual = o servidor reconhece o replay e devolve o mesmo resultado.
    const actionCall = vi.fn().mockRejectedValue(new Error("timeout"));
    const { session } = makeCashSession({ actionCall });
    const movement = { kind: "sangria", amount: "200", reason: "cofre" };

    await session.registerCashMovement(movement);
    await session.registerCashMovement(movement);

    const first = (actionCall.mock.calls[0]![1].body as Record<string, unknown>).client_request_id;
    const second = (actionCall.mock.calls[1]![1].body as Record<string, unknown>).client_request_id;
    expect(second).toBe(first);
  });

  it("o reenvio ASSINADO pelo gerente, e o retry depois da rede cortada, usam a MESMA chave (P1-5)", async () => {
    // Sem gerente o servidor pede a assinatura; com ela a resposta se perde; a
    // Caixa toca de novo, agora sem a assinatura. Os três são um lançamento só.
    const actionCall = vi.fn().mockRejectedValue(new Error("timeout"));
    const { session } = makeCashSession({ actionCall });
    const movement = { kind: "sangria", amount: "50,00", reason: "Sangria" };

    await session.registerCashMovement(movement);
    await session.registerCashMovement({ ...movement, managerApproval: { username: "joyce", pin: "1234" } });
    await session.registerCashMovement(movement);

    const keys = actionCall.mock.calls.map((call) => (call[1].body as Record<string, unknown>).client_request_id);
    expect(new Set(keys).size).toBe(1);
    expect(actionCall.mock.calls[1]![1].body.manager_approval).toEqual({ username: "joyce", pin: "1234" });
  });

  it("o aviso da saída aparece na falha e some quando a repetição confirma", async () => {
    const actionCall = vi
      .fn()
      .mockRejectedValueOnce(new Error("rede caiu"))
      .mockResolvedValueOnce({ entry_id: 7 })
      .mockResolvedValue({ payload_b64: "", title: "" });
    const { session } = makeCashSession({ actionCall });
    const movement = { kind: "sangria", amount: "50,00", reason: "Sangria" };

    expect(await session.registerCashMovement(movement)).toBe(false);
    expect(session.cashFailure.value).toEqual({
      gesture: "movement",
      message: expect.stringContaining("Tente de novo agora"),
    });
    expect(toast.error).not.toHaveBeenCalled();

    expect(await session.registerCashMovement(movement)).toBe(true);
    expect(session.cashFailure.value).toBeNull();
  });

  it("depois do SUCESSO a chave é descartada — duas sangrias iguais são duas linhas", async () => {
    // É o outro lado, e sem ele a trava viraria uma porta fechada: o operador que
    // precisa fazer a mesma sangria duas vezes de propósito não conseguiria.
    const { session, actionCall } = makeCashSession();
    const movement = { kind: "sangria", amount: "200", reason: "cofre" };

    await session.registerCashMovement(movement);
    await session.registerCashMovement(movement);

    const first = (actionCall.mock.calls[0]![1].body as Record<string, unknown>).client_request_id;
    const second = (actionCall.mock.calls[1]![1].body as Record<string, unknown>).client_request_id;
    expect(second).not.toBe(first);
  });

  it("NENHUMA ação de troco encosta em movimento de caixa nem imprime comprovante", async () => {
    // A prova da regra, do lado da tela: se qualquer uma destas passar por
    // `cash/movement/`, o esperado do fechamento cai por um dinheiro que nunca
    // saiu e o turno fecha com falta fantasma (o defeito desfeito no PR #178).
    const { session, actionCall } = makeCashSession();
    await session.requestChange({ kind: "amount", amount: "50,00", note: "" });
    await session.serveChangeRequest({ ref: "a1", managerApproval: { username: "pablo", pin: "4321" } });
    await session.cancelChangeRequest("a2");
    await new Promise((r) => setTimeout(r, 10));

    const caminhos = actionCall.mock.calls.map((c) => String(c[0]));
    expect(caminhos.some((p) => p.includes("/cash/movement/"))).toBe(false);
    expect(caminhos.some((p) => p.includes("/receipt/"))).toBe(false);
    for (const caminho of caminhos) expect(caminho).toContain("/cash/change-request/");
  });
});

describe("usePosCashSession — devolução em dinheiro de venda cancelada (cancelar não é devolver)", () => {
  beforeEach(() => vi.mocked(toast.error).mockClear());
  afterEach(() => vi.unstubAllGlobals());

  it("a antesala lê as devoluções pendentes do cash_runtime", () => {
    const { session } = makeCashSession({
      projection: makeProjection({
        cash_runtime: {
          pending_cash_refunds: [
            { order_ref: "A01", amount_q: 1200, amount_display: "R$ 12,00", customer_name: "Ana", cancelled_at: "" },
          ],
        } as POSProjection["cash_runtime"],
      }),
    });
    expect(session.pendingCashRefunds.value).toHaveLength(1);
    expect(session.pendingCashRefunds.value[0]!.order_ref).toBe("A01");
  });

  it("pendentes ausentes viram lista vazia", () => {
    const { session } = makeCashSession();
    expect(session.pendingCashRefunds.value).toEqual([]);
  });

  it("devolver manda o PIN do gerente para a rota do pedido", async () => {
    const { session, actionCall } = makeCashSession();
    await session.refundCash({ orderRef: "A01", amountQ: 1200, managerApproval: { username: "pablo", pin: "4321" } });
    expect(actionCall).toHaveBeenCalledWith(
      "/api/v1/backstage/pos/cash/refund/A01/",
      { body: expect.objectContaining({ amount_q: 1200, manager_approval: { username: "pablo", pin: "4321" } }) },
    );
  });

  it("devolver abre a gaveta: é de onde as notas saem", async () => {
    const { session, kicks } = makeDrawerSession();
    await session.refundCash({ orderRef: "A01", amountQ: 1200, managerApproval: { username: "pablo", pin: "4321" } });
    expect(kicks).toEqual(["cash_refund"]);
  });

  it("devolução RECUSADA não abre a gaveta", async () => {
    const actionCall = vi.fn().mockRejectedValue(new Error("recusado"));
    const { session, kicks } = makeDrawerSession({ actionCall });
    await session.refundCash({ orderRef: "A01", amountQ: 1200, managerApproval: { username: "pablo", pin: "4321" } });
    expect(kicks).toEqual([]);
  });
});
