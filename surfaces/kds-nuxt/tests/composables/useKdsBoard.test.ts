import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import { ref } from "vue";
import { installNuxtGlobals } from "../../../operator-kit/tests/support/composableEnv";
import {
  KDS_ALERT,
  KDS_CHANGE_ALERT,
  kdsAttentionDecision,
  kdsAttentionIds,
  kdsChangeDecision,
  kdsChangeIds,
  useKdsBoard,
} from "~/composables/useKdsBoard";
import { boardView } from "~/presentation/board";
import type { KDSBoardProjection, KDSTicketProjection } from "~/types/kds";

const env = installNuxtGlobals();
// A sessão do operador que o shell já buscou (chave `operator-session`): quem age.
const operatorSession = ref<{ operator: { id: number } | null } | null>({ operator: { id: 42 } });
vi.stubGlobal("useNuxtData", () => ({ data: operatorSession }));

function ticket(over: Partial<KDSTicketProjection> = {}): KDSTicketProjection {
  return {
    pk: 1,
    order_ref: "WEB-0007",
    channel_icon: "language",
    customer_name: "Ana",
    fulfillment_icon: "storefront",
    created_at_display: "08:00",
    elapsed_seconds: 30,
    target_seconds: 600,
    timer_class: "timer-ok",
    items: [
      {
        sku: "A",
        name: "Pão",
        qty: 1,
        notes: "",
        stock_warning: "",
      },
    ],
    status: "in_progress",
    previous_tab_ref: "",
    status_label: "",
    is_cancelled: false,
    cancelled_at_display: "",
    completed_at_display: "",
    kitchen_note: "",
    customer_note: "",
    test_order_label: "",
    finish_block_label: "",
    finish_block_reason: "",
    volumes: 0,
    volumes_order_ref: "",
    volumes_revision: "",
    started_by: "",
    started_at_display: "",
    is_preorder: false,
    due_time_display: "",
    due_clock_display: "",
    due_in_seconds: null,
    seen: false,
    changes: [],
    change_ticket_pks: [],
    ...over,
  };
}

function board(over: Record<string, unknown> = {}) {
  return {
    board: {
      instance_ref: "bancada",
      instance_name: "Bancada",
      instance_type: "prep",
      tickets: [ticket()],
      counts: { total: 1 },
      cancelled_tickets: [],
      recent_done: [],
      density: "cozy",
      sound_enabled: true,
      ...over,
    },
  };
}

describe("useKdsBoard — read derivations", () => {
  beforeEach(() => env.reset());

  it("derives board + view (cards, total) from the projection", () => {
    env.fetchData.value = board();
    const { board: b, view } = useKdsBoard("bancada");
    expect(b.value?.instance_ref).toBe("bancada");
    expect(view.value?.total).toBe(1);
    expect(view.value?.cards).toHaveLength(1);
  });

  it("pede o board PROFUNDO: o toque otimista muta o ticket por dentro", () => {
    // Nuxt 4 devolve `data` raso por padrão — mutar `ticket.status` não re-renderiza,
    // e o toque só aparecia na reconciliação. Este harness usa ref profundo e não
    // enxerga isso; o que dá para travar aqui é a opção pedida.
    env.fetchData.value = board();
    useKdsBoard("bancada");
    expect(env.useFetchMock).toHaveBeenCalledWith(
      expect.anything(),
      expect.objectContaining({ deep: true }),
    );
  });

  it("degrades to null view when there is no board", () => {
    env.fetchData.value = null;
    const { board: b, view } = useKdsBoard("bancada");
    expect(b.value).toBeNull();
    expect(view.value).toBeNull();
  });

  it("404 é estação que não existe mais, não queda de conexão", () => {
    // Depois de um reseed o kiosk seguia pedindo /kds/lanches/ e mostrava
    // "Tentando de novo" para sempre (SHOPMAN-7).
    env.fetchError.value = { status: 404, data: { detail: "Estação de KDS não encontrada." } };
    const { stationMissing } = useKdsBoard("lanches");
    expect(stationMissing.value).toBe(true);
  });

  it("falha transitória não vira estação inexistente", () => {
    env.fetchError.value = { status: 502, data: null };
    const { stationMissing } = useKdsBoard("bancada");
    expect(stationMissing.value).toBe(false);
  });
});

describe("useKdsBoard — start (optimistic + rollback)", () => {
  beforeEach(() => env.reset());

  it("puts the ticket in progress on the spot and POSTs /start/", async () => {
    env.fetchData.value = board({ tickets: [ticket({ status: "pending" })] });
    const { start, view } = useKdsBoard("bancada");
    start(1);
    expect((env.fetchData.value as any).board.tickets[0].status).toBe("in_progress");
    expect(view.value?.counts.in_progress).toBe(1);
    await flushPromises();
    expect(env.fetchMock).toHaveBeenCalledWith(
      "/api/v1/backstage/kds/tickets/1/start/",
      expect.objectContaining({ method: "POST" }),
    );
  });

  it("reverts to pending and toasts when the POST fails", async () => {
    env.fetchData.value = board({ tickets: [ticket({ status: "pending" })] });
    env.fetchMock.mockRejectedValueOnce({ data: { detail: "Falhou" } });
    const { start } = useKdsBoard("bancada");
    start(1);
    await flushPromises();
    expect((env.fetchData.value as any).board.tickets[0].status).toBe("pending");
    expect(env.sonner.error).toHaveBeenCalled();
    expect(env.refresh).toHaveBeenCalled();
  });

  it("a ticket already in progress is not started again", async () => {
    env.fetchData.value = board();
    const { start } = useKdsBoard("bancada");
    start(1);
    await flushPromises();
    expect(env.fetchMock).not.toHaveBeenCalled();
  });
});

describe("useKdsBoard: quem embalou declara os volumes na estação", () => {
  beforeEach(() => env.reset());

  it("usa a porta do Gestor com o protocolo de intenção e diz que veio da Cozinha", async () => {
    const t = ticket({ volumes: 0, volumes_order_ref: "WEB-261004-0007", volumes_revision: "rev-1" });
    env.fetchData.value = board({ tickets: [t] });
    const { declareVolumes } = useKdsBoard("bancada");
    expect(await declareVolumes(t, 3)).toBe(true);
    expect(env.fetchMock).toHaveBeenCalledWith(
      "/api/v1/backstage/orders/WEB-261004-0007/volumes/",
      expect.objectContaining({
        method: "POST",
        body: expect.objectContaining({
          volumes: 3, surface: "kds", expected_actor_id: 42, base_revision: "rev-1", idempotency_key: expect.any(String),
        }),
      }),
    );
    expect(env.refresh).toHaveBeenCalled();
  });

  it("ticket de comanda (sem pedido) não declara", async () => {
    const t = ticket({ volumes_order_ref: "", volumes_revision: "" });
    env.fetchData.value = board({ tickets: [t] });
    const { declareVolumes } = useKdsBoard("bancada");
    expect(await declareVolumes(t, 2)).toBe(false);
    expect(env.fetchMock).not.toHaveBeenCalled();
  });

  it("recusa do servidor avisa e relê", async () => {
    const t = ticket({ volumes_order_ref: "WEB-1", volumes_revision: "rev" });
    env.fetchData.value = board({ tickets: [t] });
    env.fetchMock.mockRejectedValueOnce({ status: 409, data: { detail: "Os volumes deste pedido mudaram." } });
    const { declareVolumes } = useKdsBoard("bancada");
    expect(await declareVolumes(t, 2)).toBe(false);
    expect(env.sonner.error).toHaveBeenCalled();
    expect(env.refresh).toHaveBeenCalled();
  });
});

describe("useKdsBoard — finish com janela de desfazer", () => {
  beforeEach(() => {
    env.reset();
    vi.useFakeTimers();
  });
  afterEach(() => vi.useRealTimers());

  it("tira o card do TRABALHO na hora, mas o deixa na grade, e só POSTa quando a janela fecha", async () => {
    env.fetchData.value = board();
    const { finish, view } = useKdsBoard("bancada");
    finish(1);
    // O card fica desenhado: é ele que carrega o "Desfazer", onde o dedo tocou.
    expect(view.value?.cards).toHaveLength(1);
    expect(view.value?.finishingPks.has(1)).toBe(true);
    expect(view.value?.total).toBe(0);
    expect(view.value?.nextPk).toBeNull();
    // Sem toast: o aviso no topo da tela não se alcança com a mão ocupada, e dois
    // caminhos para o mesmo desfazer é um caminho a mais para errar.
    expect(env.sonner.success).not.toHaveBeenCalled();
    await flushPromises();
    expect(env.fetchMock).not.toHaveBeenCalled();

    vi.advanceTimersByTime(5000);
    await flushPromises();
    expect(env.fetchMock).toHaveBeenCalledWith(
      "/api/v1/backstage/kds/tickets/1/done/",
      expect.objectContaining({ method: "POST" }),
    );
  });

  it("Desfazer devolve o card ao trabalho e nada vai ao servidor", async () => {
    env.fetchData.value = board();
    const { finish, undoFinish, view } = useKdsBoard("bancada");
    finish(1);
    undoFinish(1);
    expect(view.value?.cards).toHaveLength(1);
    expect(view.value?.finishingPks.has(1)).toBe(false);
    expect(view.value?.total).toBe(1);
    vi.advanceTimersByTime(10_000);
    await flushPromises();
    expect(env.fetchMock).not.toHaveBeenCalled();
  });

  it("um refresh durante a janela não devolve o card ao trabalho", () => {
    env.fetchData.value = board();
    const { finish, view } = useKdsBoard("bancada");
    finish(1);
    env.fetchData.value = board(); // poll/SSE trouxe o servidor, que ainda o tem aberto
    expect(view.value?.finishingPks.has(1)).toBe(true);
    expect(view.value?.total).toBe(0);
  });

  it("saindo da página, o Pronto sai NA HORA, por fetch keepalive, sem esperar a fila (beta 05/11, KDS-02)", async () => {
    env.fetchData.value = board({ tickets: [ticket({ pk: 1, status: "pending" }), ticket({ pk: 5 })] });
    const original = globalThis.fetch;
    const nativeFetch = vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({}) });
    globalThis.fetch = nativeFetch as unknown as typeof fetch;
    try {
      // Um POST anterior ainda em voo na fila serial (o "Iniciar" tocado antes).
      env.fetchMock.mockReturnValueOnce(new Promise(() => {}));
      const { start, finish, flushFinishes } = useKdsBoard("bancada");
      start(1);
      finish(5);
      flushFinishes({ unloading: true });
      // Síncrono: dentro do handler, antes de qualquer microtask.
      expect(nativeFetch).toHaveBeenCalledWith(
        "/api/v1/backstage/kds/tickets/5/done/",
        expect.objectContaining({ method: "POST", keepalive: true, credentials: "same-origin" }),
      );
      // A janela fechou: o temporizador não manda de novo.
      vi.advanceTimersByTime(5000);
      await flushPromises();
      expect(nativeFetch).toHaveBeenCalledTimes(1);
      expect(env.fetchMock).not.toHaveBeenCalledWith("/api/v1/backstage/kds/tickets/5/done/", expect.anything());
    } finally {
      globalThis.fetch = original;
    }
  });

  it("um Pronto pendurado na rede não segura os seguintes: volta com aviso, e o próximo sai", async () => {
    env.fetchData.value = board({ tickets: [ticket({ pk: 1 }), ticket({ pk: 5 })] });
    // A conexão morreu sem fechar: só o prazo da própria escrita a encerra.
    env.fetchMock.mockImplementationOnce((_path: string, opts: { timeout?: number }) =>
      new Promise((_resolve, reject) => {
        if (opts.timeout) setTimeout(() => reject(new Error("[POST] timeout")), opts.timeout);
      }));
    const { finish, view } = useKdsBoard("bancada");
    finish(1);
    finish(5);
    await vi.advanceTimersByTimeAsync(5000);
    expect(env.fetchMock).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(30_000);
    await flushPromises();
    expect(env.fetchMock.mock.calls.map(([path]) => path)).toContain("/api/v1/backstage/kds/tickets/5/done/");
    expect(view.value?.finishingPks.has(1)).toBe(false);
    expect(env.sonner.error).toHaveBeenCalledWith("Falha ao marcar Pronto. Tente de novo.");
  });

  it("recusa do servidor devolve o card ao trabalho e avisa", async () => {
    env.fetchData.value = board();
    env.fetchMock.mockRejectedValueOnce({ data: { detail: "Há item cancelado" } });
    const { finish, view } = useKdsBoard("bancada");
    finish(1);
    vi.advanceTimersByTime(5000);
    await flushPromises();
    expect(view.value?.cards).toHaveLength(1);
    expect(view.value?.finishingPks.has(1)).toBe(false);
    expect(env.sonner.error).toHaveBeenCalled();
  });
});

describe("useKdsBoard — card actions (optimistic remove + rollback)", () => {
  beforeEach(() => env.reset());

  it("recall acts on the recent_done list", async () => {
    env.fetchData.value = board({
      tickets: [],
      recent_done: [ticket({ pk: 9 })],
    });
    const { recall } = useKdsBoard("bancada");
    recall(9);
    expect((env.fetchData.value as any).board.recent_done).toHaveLength(0);
    await flushPromises();
    expect(env.fetchMock).toHaveBeenCalledWith(
      "/api/v1/backstage/kds/tickets/9/recall/",
      expect.objectContaining({ method: "POST" }),
    );
  });

  it("acknowledge acts on the cancelled list", async () => {
    env.fetchData.value = board({
      tickets: [],
      cancelled_tickets: [ticket({ pk: 7, is_cancelled: true })],
    });
    const { acknowledge } = useKdsBoard("bancada");
    acknowledge(7);
    expect((env.fetchData.value as any).board.cancelled_tickets).toHaveLength(
      0,
    );
    await flushPromises();
    expect(env.fetchMock).toHaveBeenCalledWith(
      "/api/v1/backstage/kds/tickets/7/acknowledge/",
      expect.objectContaining({ method: "POST" }),
    );
  });

  it("a ciência da mudança dá baixa só no que o card mostrava, e cala o card na hora", async () => {
    env.fetchData.value = board({
      tickets: [
        ticket({
          pk: 4,
          order_ref: "Mesa 5",
          status: "pending",
          changes: [{ kind: "cancelled", text: "Cancelado: 1× Croissant" }],
          change_ticket_pks: [31, 32],
          kitchen_note: "Alérgico a nozes",
        }),
      ],
    });
    const { acknowledgeChange } = useKdsBoard("bancada");
    acknowledgeChange(4);
    const card = (env.fetchData.value as any).board.tickets[0];
    expect(card.changes).toEqual([]);
    expect(card.seen).toBe(true);
    await flushPromises();
    expect(env.fetchMock).toHaveBeenCalledWith(
      "/api/v1/backstage/kds/tickets/4/changes/seen/",
      expect.objectContaining({ method: "POST", body: {
        cancelled_pks: [31, 32],
        seen_ref: "Mesa 5",
        seen_notes: { kitchen_note: "Alérgico a nozes", customer_note: "" },
      } }),
    );
  });

  it("a ciência recusada devolve a mudança ao card e avisa", async () => {
    const changes = [{ kind: "qty", text: "Pão: agora 1, eram 3" }];
    env.fetchData.value = board({ tickets: [ticket({ pk: 4, changes, change_ticket_pks: [31] })] });
    env.fetchMock.mockRejectedValueOnce({ data: { detail: "sem rede" } });
    const { acknowledgeChange } = useKdsBoard("bancada");
    acknowledgeChange(4);
    await flushPromises();
    expect((env.fetchData.value as any).board.tickets[0].changes).toEqual(changes);
    expect(env.sonner.error).toHaveBeenCalled();
  });

  it("a ciência no card cancelado inteiro é o Recebi o cancelamento de sempre", async () => {
    env.fetchData.value = board({ tickets: [], cancelled_tickets: [ticket({ pk: 7, is_cancelled: true })] });
    const { acknowledgeChange } = useKdsBoard("bancada");
    acknowledgeChange(7);
    await flushPromises();
    expect(env.fetchMock).toHaveBeenCalledWith(
      "/api/v1/backstage/kds/tickets/7/acknowledge/",
      expect.objectContaining({ method: "POST" }),
    );
  });

  it("re-inserts the card and toasts when the action fails", async () => {
    env.fetchData.value = board({ tickets: [], recent_done: [ticket({ pk: 9 })] });
    env.fetchMock.mockRejectedValueOnce({ data: { detail: "sem rede" } });
    const { recall } = useKdsBoard("bancada");
    recall(9);
    expect((env.fetchData.value as any).board.recent_done).toHaveLength(0); // otimista
    await flushPromises();
    expect((env.fetchData.value as any).board.recent_done).toHaveLength(1); // recolocado
    expect(env.sonner.error).toHaveBeenCalled();
  });

});

describe("useKdsBoard — o som é da estação (v4 nota 1)", () => {
  beforeEach(() => env.reset());

  it("o som segue o cadastro da estação, não a lembrança do dispositivo", async () => {
    env.fetchData.value = board({ sound_enabled: false });
    const { soundOn, board: projected } = useKdsBoard("bancada");
    expect(soundOn.value).toBe(false);
    projected.value!.sound_enabled = true; // o SSE trouxe o cadastro novo
    await flushPromises();
    expect(soundOn.value).toBe(true);
  });
});

describe("useKdsBoard — Visto da estação no servidor (K20)", () => {
  beforeEach(() => env.reset());

  it("Visto grava no servidor os tickets que pediam atenção e cala esta tela na hora", async () => {
    env.fetchData.value = board({
      tickets: [ticket({ pk: 1, status: "pending" }), ticket({ pk: 2, status: "pending", seen: true })],
      cancelled_tickets: [ticket({ pk: 7, status: "cancelled", is_cancelled: true })],
    });
    const { acknowledgeAttention, attentionKeys, attentionPending } = useKdsBoard("bancada");
    // A atenção só arma depois de montar (client-only); o harness monta na criação.
    attentionKeys.value = ["active:1", "active:7"];
    acknowledgeAttention();
    expect(attentionPending.value).toBe(false);
    expect((env.fetchData.value as any).board.tickets[0].seen).toBe(true);
    await flushPromises();
    expect(env.fetchMock).toHaveBeenCalledWith(
      "/api/v1/backstage/kds/bancada/seen/",
      expect.objectContaining({ method: "POST", body: { ticket_pks: [1, 7] } }),
    );
  });

  it("iniciar também é ver: o ticket iniciado deixa de pedir atenção", () => {
    env.fetchData.value = board({ tickets: [ticket({ pk: 1, status: "pending" })] });
    const { start } = useKdsBoard("bancada");
    start(1);
    expect((env.fetchData.value as any).board.tickets[0].seen).toBe(true);
  });
});

describe("useKdsBoard — atenção por ticket, vista pela estação", () => {
  const view = (over: Record<string, unknown> = {}) => boardView(board(over).board as KDSBoardProjection);

  it("avisa na primeira abertura quando há ticket que ninguém da estação viu", () => {
    expect(kdsAttentionDecision(view(), new Set()).shouldAlert).toBe(true);
  });

  it("não repete o que esta tela já anunciou; cala quando alguém da estação dá Visto", () => {
    expect(kdsAttentionDecision(view(), new Set(["active:1"])).shouldAlert).toBe(false);
    const seen = view({ tickets: [ticket({ seen: true })] });
    expect(kdsAttentionDecision(seen, new Set(["active:1"]))).toEqual({ signature: "", shouldAlert: false, shouldStop: true });
  });

  it("avisa quando a identidade muda mesmo que o total continue igual", () => {
    const current = view({ tickets: [ticket({ pk: 2 })] });
    expect(kdsAttentionDecision(current, new Set(["active:1"])).shouldAlert).toBe(true);
  });

  it("o pedido novo e a mudança tocam avisos diferentes; o que sai pela janela de desfazer não toca", () => {
    const current = view({
      tickets: [ticket({ pk: 1 }), ticket({ pk: 2, changes: [{ kind: "qty", text: "x" }], change_ticket_pks: [9] })],
      cancelled_tickets: [ticket({ pk: 7, status: "cancelled", is_cancelled: true })],
    });
    // A fanfarra é do pedido novo; o card que mudou toca o aviso de mudança (mesmo sem Visto).
    expect(kdsAttentionIds(current)).toEqual(["active:1"]);
    expect(kdsChangeIds(current)).toEqual(["cancelled:7", expect.stringMatching(/^change:2:9:1\./)]);
    const finishing = boardView(board().board as KDSBoardProjection, new Set([1]));
    expect(kdsAttentionIds(finishing)).toEqual([]);
  });

  it("cada mudança nova toca de novo, mesmo no card que já tocou; sem nenhuma, cala", () => {
    const once = view({ tickets: [ticket({ pk: 2, changes: [{ kind: "qty", text: "x" }], change_ticket_pks: [9] })] });
    const first = kdsChangeDecision(once, new Set());
    const heard = new Set(first.signature.split("|"));
    expect(first.shouldAlert).toBe(true);
    expect(kdsChangeDecision(once, heard).shouldAlert).toBe(false);
    const twice = view({
      tickets: [
        ticket({
          pk: 2,
          changes: [
            { kind: "qty", text: "x" },
            { kind: "cancelled", text: "y" },
          ],
          change_ticket_pks: [9, 10],
        }),
      ],
    });
    expect(kdsChangeDecision(twice, heard).shouldAlert).toBe(true);
    expect(kdsChangeDecision(view({ tickets: [ticket({ seen: true })] }), heard)).toEqual({
      signature: "",
      shouldAlert: false,
      shouldStop: true,
    });
  });

  it("troca de nome é só aviso visual: não toca nem repete (dono, 10/10/2026)", () => {
    const renamed = view({
      tickets: [ticket({ pk: 3, seen: true, changes: [{ kind: "moved", text: "Era a comanda Mesa 5" }] })],
    });
    expect(kdsChangeIds(renamed)).toEqual([]);
    expect(kdsChangeDecision(renamed, new Set())).toEqual({ signature: "", shouldAlert: false, shouldStop: true });
    // Nome trocado junto com item cancelado: toca pelo cancelamento, contado sem o nome.
    const both = view({
      tickets: [
        ticket({
          pk: 3,
          seen: true,
          changes: [
            { kind: "moved", text: "Era a comanda Mesa 5" },
            { kind: "cancelled", text: "Cancelado: 1× Croque" },
          ],
          change_ticket_pks: [9],
        }),
      ],
    });
    expect(kdsChangeIds(both)).toEqual([expect.stringMatching(/^change:3:9:1\./)]);
  });

  it("o aviso de mudança é a figura do Gestor (desce), curta, e não a fanfarra (sobe)", () => {
    const freqs = KDS_CHANGE_ALERT.notes.map((note) => note.f);
    expect(freqs[0]).toBeGreaterThan(freqs[freqs.length - 1]!);
    expect(Math.max(...KDS_CHANGE_ALERT.notes.map((note) => note.t + note.d))).toBeLessThan(2.5);
    expect(KDS_ALERT.notes[0]!.f).toBeLessThan(KDS_ALERT.notes[2]!.f);
  });
});

describe("KDS_ALERT — a fanfarra escolhida pelo dono", () => {
  // Guardam PROPRIEDADES, não números por gosto: o que quebraria o som em
  // silêncio se alguém mexesse sem ouvir.

  it("comemora — as três primeiras notas SOBEM", () => {
    const corrida = KDS_ALERT.notes.slice(0, 3);
    expect(corrida[1].f).toBeGreaterThan(corrida[0].f);
    expect(corrida[2].f).toBeGreaterThan(corrida[1].f);
  });

  it("as três entram em crescendo — é fanfarra, não escala", () => {
    const [a, b, c] = KDS_ALERT.notes.slice(0, 3);
    expect(b.g!).toBeGreaterThan(a.g!);
    expect(c.g!).toBeGreaterThan(b.g!);
  });

  it("termina em ACORDE — três notas no mesmo instante", () => {
    const ultimoInstante = Math.max(...KDS_ALERT.notes.map((n) => n.t));
    const acorde = KDS_ALERT.notes.filter((n) => n.t === ultimoInstante);
    expect(acorde.length).toBe(3);
    // e alturas distintas: três vezes a mesma nota não é acorde
    expect(new Set(acorde.map((n) => n.f)).size).toBe(3);
  });

  it("a corrida ainda soa quando o acorde chega — não é melodia", () => {
    const corrida = KDS_ALERT.notes[2];
    const acorde = KDS_ALERT.notes[3];
    expect(acorde.t).toBeLessThan(corrida.t + corrida.d);
  });

  it("não declara timbre — herda a voz da casa do kit", () => {
    // Se alguém puser `partials` ou `filters` aqui, o KDS deixa de acompanhar
    // o Gestor quando a voz da casa mudar. A figura é do KDS; a voz não é.
    for (const chave of ["partials", "filters", "space", "wave", "shape", "attack"]) {
      expect(KDS_ALERT).not.toHaveProperty(chave);
    }
  });
});

/** EventSource de mentira: `failForGood` é a reconexão que recebeu 502 (CLOSED). */
class FakeEventSource {
  static instances: FakeEventSource[] = [];
  readyState = 0;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  listeners = new Map<string, Array<() => void>>();
  close = vi.fn(() => { this.readyState = 2; });
  constructor(public url: string) { FakeEventSource.instances.push(this); }
  addEventListener(name: string, handler: () => void) {
    this.listeners.set(name, [...(this.listeners.get(name) ?? []), handler]);
  }
  emit(name: string) { for (const handler of this.listeners.get(name) ?? []) handler(); }
  open() { this.readyState = 1; this.onopen?.(); }
  failForGood() { this.readyState = 2; this.onerror?.(); }
}

/** Monta o composable com lifecycle e browser mínimos, e devolve o desmontar. */
async function withMountedBrowser<T>(build: () => T): Promise<{ value: T; unmount: () => void }> {
  const mounts: Array<() => void> = [];
  const unmounts: Array<() => void> = [];
  FakeEventSource.instances = [];
  vi.stubGlobal("onMounted", (callback: () => void) => { mounts.push(callback); });
  vi.stubGlobal("onBeforeUnmount", (callback: () => void) => { unmounts.push(callback); });
  const listeners = { addEventListener: vi.fn(), removeEventListener: vi.fn() };
  vi.stubGlobal("document", { ...listeners, title: "", visibilityState: "visible" });
  vi.stubGlobal("window", listeners);
  vi.stubGlobal("EventSource", FakeEventSource);
  vi.stubGlobal("ssePath", (await import("../../../operator-kit/app/utils/ssePath")).ssePath);
  const value = build();
  mounts.forEach((callback) => callback());
  return { value, unmount: () => unmounts.forEach((callback) => callback()) };
}

describe("useKdsBoard — SSE da estação", () => {
  beforeEach(() => { env.reset(); vi.useFakeTimers(); });
  afterEach(() => { vi.useRealTimers(); });

  it("recria o stream depois do 502 de deploy e refaz a leitura na reabertura", async () => {
    const { unmount } = await withMountedBrowser(() => useKdsBoard("forno"));
    try {
      expect(FakeEventSource.instances[0]!.url).toBe("/sse/kds/forno");
      FakeEventSource.instances[0]!.open();
      FakeEventSource.instances[0]!.failForGood();
      await vi.advanceTimersByTimeAsync(2_000);
      expect(FakeEventSource.instances).toHaveLength(2);
      env.refresh.mockClear();
      FakeEventSource.instances[1]!.open();
      expect(env.refresh).toHaveBeenCalledTimes(1);
    } finally { unmount(); }
  });

  it("o tick de 15 s só relê com o SSE fora: com ele vivo, o evento já releu (#5263)", async () => {
    env.fetchData.value = board();
    const { unmount } = await withMountedBrowser(() => useKdsBoard("bancada"));
    try {
      // Conectando ainda não é vivo: até o onopen, quem garante dado é o poll.
      await vi.advanceTimersByTimeAsync(15_000);
      expect(env.refresh).toHaveBeenCalledTimes(1);
      FakeEventSource.instances[0]!.open();
      env.refresh.mockClear();
      for (let i = 0; i < 3; i += 1) {
        await vi.advanceTimersByTimeAsync(20_000);
        FakeEventSource.instances[0]!.emit("keep-alive");
      }
      expect(env.refresh).not.toHaveBeenCalled();
      // O stream caiu: o poll volta a segurar a tela até ele reabrir.
      FakeEventSource.instances[0]!.failForGood();
      await vi.advanceTimersByTimeAsync(15_000);
      expect(env.refresh).toHaveBeenCalledTimes(1);
    } finally { unmount(); }
  });
});

// ── "Ao vivo" só quando é verdade (DEV-2026-1733) ─────────────────────────────

describe("useKdsBoard: a tela diz Ao vivo e não perde pedido", () => {
  beforeEach(() => { env.reset(); vi.useFakeTimers(); });
  afterEach(() => { vi.useRealTimers(); });

  it("a primeira abertura do stream relê: o ticket criado antes dela não tem evento", async () => {
    env.fetchData.value = board();
    const { unmount } = await withMountedBrowser(() => useKdsBoard("bancada"));
    try {
      env.refresh.mockClear();
      FakeEventSource.instances[0]!.open();
      expect(env.refresh).toHaveBeenCalledTimes(1);
    } finally { unmount(); }
  });

  it("a leitura que falhou é refeita no tick, mesmo com o stream vivo", async () => {
    env.fetchData.value = board();
    env.fetchError.value = { status: 502, data: null };
    const { value, unmount } = await withMountedBrowser(() => useKdsBoard("bancada"));
    try {
      FakeEventSource.instances[0]!.open();
      env.refresh.mockClear();
      await vi.advanceTimersByTimeAsync(15_000);
      expect(env.refresh).toHaveBeenCalledTimes(1);
      value.error.value = undefined;
      FakeEventSource.instances[0]!.emit("keep-alive");
      await vi.advanceTimersByTimeAsync(15_000);
      expect(env.refresh).toHaveBeenCalledTimes(1);
    } finally { unmount(); }
  });

  // O useFetch do Nuxt zera o `data` quando a leitura falha: erro e dado nunca vêm juntos.
  // O harness copia `fetchData` e `fetchError` na chamada; a releitura muda os refs devolvidos.
  function reread(): { data: { value: unknown }; error: { value: unknown } } {
    return env.useFetchMock.mock.results.at(-1)!.value;
  }
  function failRead(status: number) {
    reread().error.value = { status, data: null };
    reread().data.value = undefined;
  }

  it("a leitura que falha não apaga os tickets, e a tela segue avisando a queda", async () => {
    env.fetchData.value = board();
    const { value, unmount } = await withMountedBrowser(() => useKdsBoard("bancada"));
    try {
      failRead(502);
      expect(value.view.value?.cards.map((card) => card.order_ref)).toEqual(["WEB-0007"]);
      expect(value.error.value).toBeTruthy();
      reread().data.value = board({ tickets: [ticket({ pk: 2, order_ref: "WEB-0008" })] });
      reread().error.value = undefined;
      expect(value.view.value?.cards.map((card) => card.order_ref)).toEqual(["WEB-0008"]);
    } finally { unmount(); }
  });

  it("sem conexão, o toque ainda muda o ticket que está na tela", async () => {
    env.fetchData.value = board({ tickets: [ticket({ status: "pending" })] });
    const { value, unmount } = await withMountedBrowser(() => useKdsBoard("bancada"));
    try {
      failRead(502);
      value.start(1);
      expect(value.view.value?.cards[0]?.status).toBe("in_progress");
    } finally { unmount(); }
  });

  it("a estação que deixou de existir não guarda o último quadro", async () => {
    env.fetchData.value = board();
    const { value, unmount } = await withMountedBrowser(() => useKdsBoard("bancada"));
    try {
      failRead(404);
      expect(value.view.value).toBeNull();
    } finally { unmount(); }
  });

  it("stream mudo por um minuto deixa de ser Ao vivo e se recria", async () => {
    env.fetchData.value = board();
    const { value, unmount } = await withMountedBrowser(() => useKdsBoard("bancada"));
    try {
      FakeEventSource.instances[0]!.open();
      expect(value.realtime.value).toBe("live");
      await vi.advanceTimersByTimeAsync(60_000);
      expect(value.realtime.value).toBe("polling");
      await vi.advanceTimersByTimeAsync(2_000);
      expect(FakeEventSource.instances).toHaveLength(2);
    } finally { unmount(); }
  });
});

// ── A Saída mudou para o Gestor (UX-G3) ──────────────────────────────────────
// A estação de Saída não opera mais aqui: a página manda para a coluna Saída do
// Gestor. O composable não assina mais os canais gerais por ela.

describe("useKdsBoard: estação de Saída aposentada", () => {
  beforeEach(() => env.reset());

  it("a estação de Saída assina só o próprio canal (não opera mais aqui)", async () => {
    vi.useFakeTimers();
    env.fetchData.value = board({ instance_ref: "saida", instance_type: "expedition", is_expedition: true, tickets: [] });
    const { unmount } = await withMountedBrowser(() => useKdsBoard("saida"));
    try {
      await flushPromises();
      expect(FakeEventSource.instances.map((s) => s.url)).toEqual(["/sse/kds/saida"]);
    } finally {
      unmount();
      vi.useRealTimers();
    }
  });

  it("estação de preparo não assina o canal geral", async () => {
    vi.useFakeTimers();
    env.fetchData.value = board();
    const { unmount } = await withMountedBrowser(() => useKdsBoard("bancada"));
    try {
      await flushPromises();
      expect(FakeEventSource.instances.map((s) => s.url)).toEqual(["/sse/kds/bancada"]);
    } finally {
      unmount();
      vi.useRealTimers();
    }
  });
});
