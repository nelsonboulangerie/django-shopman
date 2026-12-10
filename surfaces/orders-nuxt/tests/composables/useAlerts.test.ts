import { beforeEach, describe, expect, it, vi } from "vitest";

import { installNuxtGlobals } from "../../../operator-kit/tests/support/composableEnv";
import { FakeEventSource } from "../../../operator-kit/tests/support/fakeEventSource";
import { ssePath } from "../../../operator-kit/app/utils/ssePath";
import { useAlerts } from "../../app/composables/useAlerts";
import type { AlertProjection } from "../../app/types/orders";

const env = installNuxtGlobals();
vi.stubGlobal("useNuxtData", () => ({ data: { value: { operator: { id: 1 } } } }));

const READ = {
  generated_at: "2026-09-25T10:00:00-03:00",
  source_revision: "sha256:abc:alerts:active:user:1",
  fresh_until: "2026-09-25T10:01:30-03:00",
  contract_version: 1,
};

function alert(pk: number, withAck = true): AlertProjection {
  return {
    pk,
    type: "fiscal_emit_failed",
    type_label: "Emissão da NFC-e falhou",
    severity: "critical",
    severity_label: "Crítico",
    message: "A NFC-e do pedido X não foi autorizada.",
    order_ref: "X",
    created_at_display: "25/09 às 10:00",
    actions: withAck
      ? [{ ref: `acknowledge:${pk}`, kind: "acknowledge_alert", label: "Visto", enabled: true, href: "", expected_rev: 3, proof: "p" }]
      : [],
  };
}

describe("useAlerts", () => {
  beforeEach(() => env.reset());

  it("deriva alerts + contadores; degrada para []/0", () => {
    env.fetchData.value = { alerts: [{ pk: 1 }], counts: { active: 2, critical: 1 } };
    const a = useAlerts();
    expect(a.alerts.value).toEqual([{ pk: 1 }]);
    expect(a.activeCount.value).toBe(2);
    expect(a.criticalCount.value).toBe(1);

    env.fetchData.value = null;
    const b = useAlerts();
    expect(b.alerts.value).toEqual([]);
    expect(b.activeCount.value).toBe(0);
    expect(b.criticalCount.value).toBe(0);
  });

  it("Visto manda o gesto que o servidor ofereceu, com a leitura e a prova", async () => {
    env.fetchData.value = { alerts: [alert(7)], counts: { active: 1, critical: 1 }, ...READ };
    const a = useAlerts();

    await a.ack(alert(7));

    const [url, options] = env.fetchMock.mock.calls[0]!;
    expect(String(url)).toBe("/api/v1/backstage/alerts/7/ack/");
    expect(options.method).toBe("POST");
    expect(options.body).toMatchObject({
      expected_rev: 3,
      projection_generated_at: READ.generated_at,
      source_revision: READ.source_revision,
      fresh_until: READ.fresh_until,
      contract_version: 1,
      action_ref: "acknowledge:7",
      action_proof: "p",
    });
    expect(typeof options.body.idempotency_key).toBe("string");
    expect(env.refresh).toHaveBeenCalledTimes(1);
  });

  it("alerta já visto não oferece o gesto e não posta nada", async () => {
    env.fetchData.value = { alerts: [alert(8, false)], counts: { active: 1, critical: 0 }, ...READ };
    const a = useAlerts();

    expect(a.ackAction(alert(8, false))).toBeNull();
    await a.ack(alert(8, false));
    expect(env.fetchMock).not.toHaveBeenCalled();
  });

  it("leitura vencida (409): relê e pede para tocar de novo", async () => {
    env.fetchData.value = { alerts: [alert(9)], counts: { active: 1, critical: 1 }, ...READ };
    env.fetchMock.mockRejectedValueOnce(Object.assign(new Error("stale"), { status: 409, statusCode: 409 }));
    const a = useAlerts();

    await a.ack(alert(9));

    expect(env.refresh).toHaveBeenCalledTimes(1);
    expect(env.sonner.error).toHaveBeenCalledWith("Os alertas mudaram. Confira e toque em Visto de novo.");
  });

  it("outra falha acende o toast do servidor e não derruba", async () => {
    env.fetchData.value = { alerts: [alert(10)], counts: { active: 1, critical: 1 }, ...READ };
    env.fetchMock.mockRejectedValueOnce({ data: { detail: "Alerta já resolvido." } });
    const a = useAlerts();

    await a.ack(alert(10));

    expect(env.sonner.error).toHaveBeenCalledWith("Alerta já resolvido.", {
      action: { label: "Tentar de novo", onClick: expect.any(Function) },
    });
  });
});

// P2-19 do mapa de cenários: o pedido parado sem aceite traz o "Aceitar" no aviso.
describe("useAlerts: o Aceitar do pedido parado", () => {
  beforeEach(() => env.reset());

  const PARADO: AlertProjection = {
    pk: 19,
    type: "stale_new_order",
    type_label: "Pedido parado aguardando confirmação",
    severity: "warning",
    severity_label: "Aviso",
    message: "O pedido WEB-19 espera aceite há tempo demais.",
    order_ref: "WEB-19",
    created_at_display: "13/10 às 21:55",
    actions: [
      {
        ref: "confirm-order:19", kind: "confirm_order", label: "Aceitar", enabled: true,
        href: "/api/v1/backstage/orders/WEB-19/confirm/", source_alert_effect: "resolves",
      },
    ],
  };
  const CONFIRM = {
    ref: "confirm", kind: "mutation", label: "Aceitar", enabled: true, reason: "", method: "POST",
    payload_schema: { expected_actor_id: 1, base_revision: "rev-1" },
  };

  it("relê o pedido e manda a intenção canônica do aceite pela rota do aviso", async () => {
    env.fetchData.value = { alerts: [PARADO], counts: { active: 1, critical: 0 }, ...READ };
    env.fetchMock.mockImplementation(async (url: string) =>
      url === "/api/v1/backstage/orders/WEB-19/"
        ? { order: { ref: "WEB-19", actions: [CONFIRM] } }
        : { outcome: "applied" },
    );
    const a = useAlerts();

    expect(a.acceptAction(PARADO)?.label).toBe("Aceitar");
    expect(await a.accept(PARADO)).toBe(true);

    const [url, options] = env.fetchMock.mock.calls[1]!;
    expect(String(url)).toBe("/api/v1/backstage/orders/WEB-19/confirm/");
    expect(options.method).toBe("POST");
    expect(options.body).toMatchObject({ expected_actor_id: 1, base_revision: "rev-1" });
    expect(options.headers["Idempotency-Key"]).toBeTruthy();
    expect(env.sonner.success).toHaveBeenCalledWith("Pedido 19 aceito.");
  });

  it("pedido que já andou: não aceita às cegas, manda abrir o pedido", async () => {
    env.fetchData.value = { alerts: [PARADO], counts: { active: 1, critical: 0 }, ...READ };
    env.fetchMock.mockResolvedValue({ order: { ref: "WEB-19", actions: [] } });
    const a = useAlerts();

    expect(await a.accept(PARADO)).toBe(false);
    expect(env.fetchMock).toHaveBeenCalledTimes(1);
    expect(env.sonner.error).toHaveBeenCalledWith(
      "O pedido 19 não espera mais aceite. Abra o pedido para conferir.",
    );
  });

  it("a recusa do servidor chega com a frase dele", async () => {
    env.fetchData.value = { alerts: [PARADO], counts: { active: 1, critical: 0 }, ...READ };
    env.fetchMock.mockImplementation(async (url: string) => {
      if (url === "/api/v1/backstage/orders/WEB-19/") return { order: { ref: "WEB-19", actions: [CONFIRM] } };
      throw Object.assign(new Error("conflict"), {
        statusCode: 409,
        status: 409,
        data: { detail: "Pedido não está aguardando confirmação.", outcome: "not_applied" },
      });
    });
    const a = useAlerts();

    expect(await a.accept(PARADO)).toBe(false);
    expect(env.sonner.error).toHaveBeenCalledWith("Pedido não está aguardando confirmação.");
  });

  it("aviso sem o gesto do servidor não aceita nada", async () => {
    const semGesto = { ...PARADO, actions: [] };
    env.fetchData.value = { alerts: [semGesto], counts: { active: 1, critical: 0 }, ...READ };
    const a = useAlerts();

    expect(await a.accept(semGesto)).toBe(false);
    expect(env.fetchMock).not.toHaveBeenCalled();
  });
});

// U3 do laudo de 23/10: o sino ficava só no poll de 60 s depois do 502 de deploy.
describe("useAlerts: tempo real que reconecta", () => {
  it("depois do 502 recria o stream com backoff e refaz o fetch ao reabrir", async () => {
    env.reset();
    vi.useFakeTimers();
    FakeEventSource.instances = [];
    let mounted!: () => void;
    let unmount!: () => void;
    vi.stubGlobal("EventSource", FakeEventSource);
    vi.stubGlobal("ssePath", ssePath);
    vi.stubGlobal("onMounted", (fn: () => void) => { mounted = fn; });
    vi.stubGlobal("onBeforeUnmount", (fn: () => void) => { unmount = fn; });
    const listeners = { addEventListener: vi.fn(), removeEventListener: vi.fn() };
    vi.stubGlobal("document", { ...listeners, visibilityState: "visible" });
    vi.stubGlobal("window", listeners);
    try {
      useAlerts();
      mounted();
      const first = FakeEventSource.instances[0]!;
      expect(first.url).toBe("/sse/alerts");
      first.open();
      // Primeira abertura: a leitura acabou de acontecer, nada a refazer.
      expect(env.refresh).not.toHaveBeenCalled();
      first.emit("backstage-alerts-update");
      expect(env.refresh).toHaveBeenCalledTimes(1);

      first.failForGood();
      await vi.advanceTimersByTimeAsync(2_000);
      expect(FakeEventSource.instances).toHaveLength(2);
      // A reabertura também cai com 502: a espera dobra.
      FakeEventSource.instances[1]!.failForGood();
      await vi.advanceTimersByTimeAsync(3_999);
      expect(FakeEventSource.instances).toHaveLength(2);
      await vi.advanceTimersByTimeAsync(1);
      expect(FakeEventSource.instances).toHaveLength(3);

      env.refresh.mockClear();
      FakeEventSource.instances[2]!.open();
      expect(env.refresh).toHaveBeenCalledTimes(1);

      // O poll de 60 s continua de pé, com ou sem push.
      env.refresh.mockClear();
      await vi.advanceTimersByTimeAsync(60_000);
      expect(env.refresh).toHaveBeenCalledTimes(1);

      unmount();
      expect(FakeEventSource.alive()).toHaveLength(0);
    } finally {
      vi.useRealTimers();
      vi.stubGlobal("onMounted", () => {});
      vi.stubGlobal("onBeforeUnmount", () => {});
    }
  });
});

// Promover a pergunta frequente (WP-15): a resposta enviada traz o gesto no aviso, e o
// gesto cria o rascunho (promoveu, já existia, erro).
describe("useAlerts · promover a pergunta frequente", () => {
  const PROMOTE = "/api/v1/backstage/alerts/31/concierge-verification/promote-faq/";
  const verifyCard = {
    pk: 31,
    type: "concierge_verify",
    type_label: "WhatsApp: cliente esperando a resposta da equipe",
    severity: "warning",
    severity_label: "Aviso",
    message: "Pergunta do cliente: “vocês têm estacionamento”.",
    order_ref: "",
    created_at_display: "20/11 às 14:00",
    actions: [{
      ref: "answer_concierge_verification:31", kind: "answer_concierge_verification", label: "Responder ao cliente",
      enabled: true, href: "/api/v1/backstage/alerts/31/concierge-verification/answer/", source_alert_effect: "resolves",
    }],
  } as unknown as AlertProjection;
  let withAction: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    env.reset();
    withAction = vi.fn();
    Object.assign(env.sonner, { withAction });
  });

  it("a resposta enviada oferece promover, e o gesto cria o rascunho com o link do Admin", async () => {
    env.fetchMock.mockResolvedValueOnce({ ok: true, promote_href: PROMOTE });
    const a = useAlerts();

    expect(await a.answerVerification(verifyCard, "Temos na rua de trás.")).toBeNull();

    const [color, title, options] = withAction.mock.calls[0]!;
    expect([color, title, options.action.label]).toEqual(["success", "Resposta enviada ao cliente.", "Promover a pergunta frequente"]);
    env.fetchMock.mockResolvedValueOnce({ ok: true, already: false, admin_url: "https://admin.x/admin/shop/faqentry/9/change/", warning: "" });
    await options.action.onClick();
    expect(String(env.fetchMock.mock.calls.at(-1)![0])).toBe(PROMOTE);
    const [, promoted, promotedOptions] = withAction.mock.calls.at(-1)!;
    expect(promoted).toContain("Virou rascunho em Perguntas frequentes");
    expect(promotedOptions.action).toEqual({ label: "Abrir no Admin", to: "https://admin.x/admin/shop/faqentry/9/change/" });
  });

  it("já promovida diz que o rascunho existe", async () => {
    env.fetchMock.mockResolvedValueOnce({ ok: true, already: true, admin_url: "", warning: "" });
    const a = useAlerts();

    await a.promoteToFaq(PROMOTE);

    const [color, title, options] = withAction.mock.calls[0]!;
    expect([color, title]).toEqual(["info", "Esta pergunta já é um rascunho em Perguntas frequentes."]);
    expect(options.action).toBeUndefined(); // sem endereço do Admin, sem botão quebrado
  });

  it("erro ao promover vira aviso de erro, e nada mais", async () => {
    env.fetchMock.mockRejectedValueOnce(new Error("boom"));
    const a = useAlerts();

    expect(await a.promoteToFaq(PROMOTE)).toBeNull();

    expect(env.sonner.error).toHaveBeenCalledTimes(1);
    expect(withAction).not.toHaveBeenCalled();
  });
});
