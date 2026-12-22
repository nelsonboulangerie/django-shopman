import { afterEach, describe, expect, it, vi } from "vitest";
import {
  LOCAL_DEVICE_AGENT_PRINT_TIMEOUT_MS,
  LocalDeviceAgentTooOldError,
  callLocalDeviceAgent,
  localDeviceAgentErrorMessage,
  printWithLocalDeviceAgent,
} from "../app/utils/localDeviceAgent";

describe("localDeviceAgent — cano compartilhado das superfícies Nuxt", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("entrega bytes autorizados ao /print da loopback com token", async () => {
    const fetchSpy = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: () => Promise.resolve({ ok: true, queue: "TM-T20", job_id: "42" }),
    });
    vi.stubGlobal("fetch", fetchSpy);

    await expect(
      printWithLocalDeviceAgent(
        { agent_url: "http://127.0.0.1:47811", token: "segredo" },
        "G0BFTA==",
        "etiquetas:preparo",
      ),
    ).resolves.toMatchObject({ ok: true, queue: "TM-T20" });

    expect(fetchSpy).toHaveBeenCalledWith(
      "http://127.0.0.1:47811/print",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          token: "segredo",
          payload_b64: "G0BFTA==",
          title: "etiquetas:preparo",
        }),
      }),
    );
  });

  it("o /print espera a impressora confirmar o papel: prazo próprio, maior que o dos outros pedidos", async () => {
    const timeoutSpy = vi.spyOn(AbortSignal, "timeout");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: () => Promise.resolve({ ok: true, paper: "confirmed" }),
    }));

    await expect(
      printWithLocalDeviceAgent({ agent_url: "http://127.0.0.1:47811", token: "t" }, "QQ==", "danfe:PDV-1"),
    ).resolves.toMatchObject({ paper: "confirmed" });

    expect(timeoutSpy).toHaveBeenCalledWith(LOCAL_DEVICE_AGENT_PRINT_TIMEOUT_MS);
    expect(LOCAL_DEVICE_AGENT_PRINT_TIMEOUT_MS).toBeGreaterThanOrEqual(20_000);
    timeoutSpy.mockRestore();
  });

  it("não chama rede sem uma configuração explícita da estação", async () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);

    await expect(callLocalDeviceAgent(null, "/health")).rejects.toThrow(
      "sem agente local configurado",
    );
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("traduz 404 como programa desatualizado em qualquer app consumidor, na língua do balcão", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: false,
        status: 404,
        json: () => Promise.resolve({ error: "rota desconhecida" }),
      }),
    );

    await expect(
      callLocalDeviceAgent(
        { agent_url: "http://127.0.0.1:47811", token: "segredo" },
        "/print",
        { payload_b64: "AAAA" },
      ),
    ).rejects.toBeInstanceOf(LocalDeviceAgentTooOldError);
    // DEV-2026-1504: quem está no caixa não sabe o que é "agente desta estação"; a
    // reinstalação é do gerente, e a frase diz quem chamar.
    expect(new LocalDeviceAgentTooOldError("/print").message).toBe(
      "O programa da impressora deste computador está desatualizado e não conhece esta função. "
        + "Chame o gerente para reinstalar o programa: no Admin, em Caixa, Terminais, abra o terminal deste balcão e toque em Baixar o agente e ver como instalar.",
    );
  });

  // K2 (#3918): o 200 com corpo que não é JSON virava `{}`, e a impressão contava como aceita
  // (`ok` não era `false`): a Produção não ia ao relay e nenhuma etiqueta saía.
  it("200 sem JSON não é confirmação: a impressão falha e quem chama segue para outra rota", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        json: () => Promise.reject(new SyntaxError("Unexpected token <")),
      }),
    );

    await expect(
      printWithLocalDeviceAgent({ agent_url: "http://127.0.0.1:47811", token: "segredo" }, "AAAA", "etiquetas"),
    ).rejects.toThrow("O agente respondeu sem confirmar.");
  });
});

// HELP-0001 (21/12/2026): o PDV dizia "o agente não está rodando" com o agente de pé. O
// endereço do sistema tinha mudado e o agente recusava a origem nova; o dono reinstalou por
// causa da frase errada. A falha do navegador agora diz qual das três causas aconteceu.
describe("localDeviceAgent: a falha do navegador diz a causa que dá para provar", () => {
  const station = { agent_url: "http://127.0.0.1:47811", token: "segredo" };

  afterEach(() => vi.unstubAllGlobals());

  async function failureOf(promise: Promise<unknown>): Promise<string> {
    try {
      await promise;
    } catch (error) {
      return localDeviceAgentErrorMessage(error);
    }
    throw new Error("a chamada deveria ter falhado");
  }

  function stubPermission(state: PermissionState) {
    vi.stubGlobal("location", { hostname: "sistema.boulangerie.com.br" });
    vi.stubGlobal("navigator", { permissions: { query: vi.fn().mockResolvedValue({ state }) } });
  }

  it("agente de pé que recusa o endereço deste sistema manda chamar o gerente para reinstalar", async () => {
    // A chamada com CORS falha; a sonda `no-cors` responde opaca: alguém atende na porta.
    const fetchSpy = vi.fn((_url: string, init?: RequestInit) =>
      init?.mode === "no-cors"
        ? Promise.resolve({ ok: false, status: 0, type: "opaque" })
        : Promise.reject(new TypeError("Failed to fetch")),
    );
    vi.stubGlobal("fetch", fetchSpy);

    const message = await failureOf(callLocalDeviceAgent(station, "/health"));

    expect(message).toBe(
      "O programa da impressora está ligado, mas não aceita o endereço deste sistema. "
        + "Chame o gerente para reinstalar o programa: no Admin, em Caixa, Terminais, abra o terminal deste balcão e toque em Baixar o agente e ver como instalar.",
    );
    expect(fetchSpy).toHaveBeenCalledWith(
      "http://127.0.0.1:47811/health",
      expect.objectContaining({ mode: "no-cors" }),
    );
  });

  it("navegador que negou o acesso local manda permitir no cadeado", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new TypeError("Failed to fetch"))));
    stubPermission("denied");

    expect(await failureOf(callLocalDeviceAgent(station, "/kick", { reason: "no_sale" }))).toBe(
      "O navegador está bloqueando o programa da impressora. "
        + "No cadeado ao lado do endereço, permita o acesso a apps no dispositivo e à rede local, e recarregue a página.",
    );
  });

  it("pedido de permissão aberto que segurou a chamada manda tocar em Permitir", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new DOMException("Tempo esgotado", "TimeoutError"))));
    stubPermission("prompt");

    expect(await failureOf(callLocalDeviceAgent(station, "/health"))).toBe(
      "O navegador está pedindo permissão para falar com o programa da impressora. "
        + "Toque em Permitir no aviso do navegador.",
    );
  });

  it("ninguém atende e o navegador não barrou: o programa não está ligado, e a frase diz o gesto", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new TypeError("Failed to fetch"))));
    stubPermission("granted");

    expect(await failureOf(callLocalDeviceAgent(station, "/health"))).toBe(
      "O programa da impressora não está ligado neste computador. Reinicie o computador ou chame o gerente.",
    );
  });

  it("página servida da própria loopback não culpa a permissão do navegador", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new TypeError("Failed to fetch"))));
    vi.stubGlobal("location", { hostname: "127.0.0.1" });
    vi.stubGlobal("navigator", { permissions: { query: vi.fn().mockResolvedValue({ state: "denied" }) } });

    expect(await failureOf(callLocalDeviceAgent(station, "/health"))).toBe(
      "O programa da impressora não está ligado neste computador. Reinicie o computador ou chame o gerente.",
    );
  });
});
