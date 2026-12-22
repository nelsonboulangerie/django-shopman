import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { computed } from "vue";
import { toast } from "vue-sonner";
import { mockNuxtImport } from "@nuxt/test-utils/runtime";

import { DANFE_WAIT_INTERVAL_MS, usePosDanfePrint } from "~/composables/usePosDanfePrint";

import { makeProjection } from "./_posSaleHarness";

// DEV-2026-1487 (PDV-261221-N85, 21/12/2026): a venda pediu "imprimir nota", o
// servidor compôs a DANFE, o papel não saiu e a tela não disse nada. Falha calada
// é proibida: todo pedido de papel termina em estado conhecido, visível, com o
// gesto que resolve, e relatado ao servidor.

const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn() }));

mockNuxtImport("$fetch", () => fetchMock);
mockNuxtImport("useRuntimeConfig", () => () => ({ app: { baseURL: "/" }, public: { djangoBaseUrl: "" } }));

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn(), dismiss: vi.fn() } }));

const NOT_YET = Object.assign(new Error("409"), { status: 409, data: { detail: "NFC-e ainda não autorizada para este pedido." } });

/** O servidor: a DANFE de cada pedido só existe depois de `authorizedAfter` tentativas. */
function server(authorizedAfter: Record<string, number> = {}) {
  const tries: Record<string, number> = {};
  fetchMock.mockImplementation((url: string) => {
    const ref = decodeURIComponent(String(url).split("/orders/")[1]?.split("/")[0] || "");
    if (String(url).endsWith("/print-outcome/")) return Promise.resolve({ ok: true });
    tries[ref] = (tries[ref] ?? 0) + 1;
    if (tries[ref]! <= (authorizedAfter[ref] ?? 0)) return Promise.reject(NOT_YET);
    return Promise.resolve({ payload_b64: "QQ==", title: `danfe:${ref}` });
  });
}

function outcomesReported() {
  return fetchMock.mock.calls
    .filter(([url]) => String(url).endsWith("/print-outcome/"))
    .map(([url, init]) => ({ url: String(url), body: (init as { body: unknown }).body }));
}

function make(print: ReturnType<typeof vi.fn>) {
  const pos = computed(() => makeProjection({}));
  return usePosDanfePrint(pos, { print });
}

describe("usePosDanfePrint: o papel pedido nunca falha calado", () => {
  beforeEach(() => {
    fetchMock.mockReset();
    vi.mocked(toast.error).mockReset();
    vi.mocked(toast.success).mockReset();
    vi.mocked(toast.warning).mockReset();
  });
  afterEach(() => vi.useRealTimers());

  it("a impressora que não respondeu deixa a falha na tela, sem prazo, com Imprimir de novo, e relata ao servidor", async () => {
    server();
    const danfe = make(vi.fn().mockResolvedValue({ status: "failed", detail: "O agente local não respondeu." }));

    await danfe.printWhenAuthorized("PDV-N85");

    expect(danfe.papers?.["PDV-N85"]).toEqual({ kind: "failed", reason: "O agente local não respondeu." });
    expect(toast.error).toHaveBeenCalledWith(
      expect.stringContaining("O agente local não respondeu."),
      expect.objectContaining({ duration: Infinity, action: expect.objectContaining({ label: "Imprimir de novo" }) }),
    );
    expect(outcomesReported()).toEqual([
      {
        url: expect.stringContaining("/pos/orders/PDV-N85/print-outcome/"),
        body: { document: "danfe", status: "failed", detail: "O agente local não respondeu." },
      },
    ]);
  });

  it("Imprimir de novo, com o papel enviado, tira o aviso e relata o envio", async () => {
    server();
    const print = vi.fn()
      .mockResolvedValueOnce({ status: "failed", detail: "impressora fora" })
      .mockResolvedValueOnce({ status: "printed", detail: "" });
    const danfe = make(print);
    await danfe.printWhenAuthorized("PDV-1");
    const retry = vi.mocked(toast.error).mock.calls[0]?.[1] as { action?: { onClick: () => void } } | undefined;

    retry?.action?.onClick();
    await vi.waitFor(() => expect(danfe.papers?.["PDV-1"]).toEqual({ kind: "sent", confirmed: false }));

    // Sem confirmação de papel, o aviso de falha vira atenção no MESMO lugar (mesmo id), com o gesto.
    expect(toast.warning).toHaveBeenCalledWith(expect.stringContaining("Confira se o papel saiu"), expect.objectContaining({ id: expect.stringMatching(/^pos-paper-PDV-1#/) }));
    expect(outcomesReported().map((call) => (call.body as { status: string }).status)).toEqual(["failed", "sent"]);
  });

  it("a espera de uma venda não cancela a espera da outra: as duas DANFEs saem", async () => {
    vi.useFakeTimers();
    server({ "PDV-A": 2, "PDV-B": 1 });
    const print = vi.fn().mockResolvedValue({ status: "printed", detail: "" });
    const danfe = make(print);

    await danfe.printWhenAuthorized("PDV-A");
    await danfe.printWhenAuthorized("PDV-B");
    await vi.advanceTimersByTimeAsync(DANFE_WAIT_INTERVAL_MS * 3);

    expect(print.mock.calls.map(([, title]) => title).sort()).toEqual(["danfe:PDV-A", "danfe:PDV-B"]);
    expect(danfe.papers?.["PDV-A"]).toEqual({ kind: "sent", confirmed: false });
    expect(danfe.papers?.["PDV-B"]).toEqual({ kind: "sent", confirmed: false });
  });

  it("DEV-2026-1490: impressa só com o papel confirmado; sem confirmação, a tela e o servidor dizem enviada", async () => {
    server();
    const print = vi.fn()
      .mockResolvedValueOnce({ status: "printed", detail: "", confirmed: true })
      .mockResolvedValueOnce({ status: "printed", detail: "a impressora não informa o estado", confirmed: false });
    const danfe = make(print);

    await danfe.printNow("PDV-C");
    await danfe.printNow("PDV-U");

    expect(danfe.papers?.["PDV-C"]).toEqual({ kind: "sent", confirmed: true });
    expect(danfe.papers?.["PDV-U"]).toEqual({ kind: "sent", confirmed: false });
    // Sem confirmação não é sucesso (DEV-2026-1496): atenção, com o gesto.
    // Fora da tela do pedido, o aviso nomeia o pedido.
    expect(vi.mocked(toast.success).mock.calls.map(([text]) => text)).toEqual(["DANFE de PDV-C impressa."]);
    expect(vi.mocked(toast.warning).mock.calls.map(([text]) => text)).toEqual([
      "DANFE de PDV-U enviada à impressora, sem confirmação de papel. Confira se o papel saiu; se não saiu, toque em Imprimir de novo.",
    ]);
    expect(outcomesReported().map((call) => (call.body as { status: string }).status)).toEqual(["printed", "sent"]);
  });

  it("a nota que não autorizou a tempo termina em falha relatada, com o motivo do servidor", async () => {
    vi.useFakeTimers();
    server({ "PDV-LENTA": 1000 });
    const print = vi.fn();
    const danfe = make(print);

    await danfe.printWhenAuthorized("PDV-LENTA");
    await vi.advanceTimersByTimeAsync(DANFE_WAIT_INTERVAL_MS * 31);

    expect(print).not.toHaveBeenCalled();
    expect(danfe.papers?.["PDV-LENTA"]).toMatchObject({ kind: "failed" });
    expect(outcomesReported()).toHaveLength(1);
    expect(toast.error).toHaveBeenCalledWith(expect.any(String), expect.objectContaining({ duration: Infinity }));
  });
});
