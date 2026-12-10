// Transporte SSE do BFF das superfícies de operador: proxyEventStream faz
// streaming same-origin do eventstream do Django. Exercita as decisões de
// transporte — repasse de cookie/last-event-id, alvo correto, streaming do
// corpo em 200 e propagação de status quando o Django recusa (403/404) ou cai
// (→ 502). Espelha a suíte do storefront (orderStream.test.ts).
import { IncomingMessage, ServerResponse } from "node:http";
import { Socket } from "node:net";
import { createEvent, type H3Event } from "h3";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { proxyEventStream } from "../server/utils/eventStream";
import { ssePath } from "../app/utils/ssePath";

const DJANGO = "http://django.internal:8000";

function makeEvent(headers: Record<string, string> = {}): {
  event: H3Event;
  res: ServerResponse;
  req: IncomingMessage;
} {
  const req = new IncomingMessage(new Socket());
  req.method = "GET";
  req.url = "/sse/orders";
  req.headers = headers;
  const res = new ServerResponse(req);
  const event = createEvent(req, res);
  return { event, res, req };
}

function streamResponse(status: number, ok: boolean) {
  const body = ok
    ? new ReadableStream<Uint8Array>({
        start(c) {
          c.enqueue(new Uint8Array([1]));
          c.close();
        },
      })
    : null;
  return { ok, status, body };
}

describe("proxyEventStream — BFF SSE das superfícies de operador", () => {
  let calls: Array<{ url: string; options: any }>;

  beforeEach(() => {
    calls = [];
    vi.stubGlobal("useRuntimeConfig", () => ({ djangoBaseUrl: DJANGO }));
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string, options: any) => {
        calls.push({ url, options });
        return Promise.resolve(streamResponse(200, true));
      }),
    );
  });

  it("faz streaming do eventstream do Django com cookie e headers de SSE", async () => {
    const { event, res } = makeEvent({
      cookie: [
        "sessionid=admin-session",
        "csrftoken=admin-csrf",
        "shopman_station_trust_pdv=station-1",
        "shopman_operator_sessionid=s1",
        "shopman_operator_csrftoken=t",
      ].join("; "),
      "last-event-id": "evt-9",
    });

    const result = await proxyEventStream(event, "/events/orders/");

    // Alvo correto + método GET.
    expect(calls).toHaveLength(1);
    expect(calls[0]!.url).toBe(`${DJANGO}/events/orders/`);
    // Cookie de sessão e Last-Event-ID (resume) repassados; Accept de SSE.
    expect(calls[0]!.options.headers.cookie).toBe(
      "shopman_station_trust_pdv=station-1; sessionid=s1; csrftoken=t",
    );
    expect(calls[0]!.options.headers.cookie).not.toContain("admin-session");
    expect(calls[0]!.options.headers.cookie).not.toContain("admin-csrf");
    expect(calls[0]!.options.headers["last-event-id"]).toBe("evt-9");
    expect(calls[0]!.options.headers.accept).toBe("text/event-stream");
    // Corpo é o ReadableStream do upstream (não bufferizado).
    expect(result).toBeInstanceOf(ReadableStream);
    // Headers de SSE na resposta.
    expect(res.getHeader("content-type")).toBe("text/event-stream");
    expect(res.getHeader("cache-control")).toBe("no-cache, no-transform");
    expect(res.getHeader("x-accel-buffering")).toBe("no");
    expect(res.getHeader("content-security-policy")).toContain("frame-ancestors 'none'");
    expect(res.getHeader("x-frame-options")).toBe("DENY");
  });

  it("não envia cookie nem last-event-id quando ausentes", async () => {
    const { event } = makeEvent();
    await proxyEventStream(event, "/events/orders/");
    expect(calls[0]!.options.headers.cookie).toBeUndefined();
    expect(calls[0]!.options.headers["last-event-id"]).toBeUndefined();
  });

  it("não usa a sessão direta do Admin quando ainda não existe sessão de operador", async () => {
    const { event } = makeEvent({ cookie: "sessionid=admin-session; csrftoken=admin-csrf" });
    await proxyEventStream(event, "/events/orders/");
    expect(calls[0]!.options.headers.cookie).toBeUndefined();
  });

  it("não repassa last-event-id \"error\" (resume envenenado → 400 do django-eventstream)", async () => {
    const { event } = makeEvent({ "last-event-id": "error" });
    await proxyEventStream(event, "/events/orders/");
    expect(calls[0]!.options.headers["last-event-id"]).toBeUndefined();
  });

  it("propaga o status quando o Django recusa (não-autorizado) — sem corpo", async () => {
    (fetch as any).mockImplementationOnce((url: string, options: any) => {
      calls.push({ url, options });
      return Promise.resolve(streamResponse(403, false));
    });
    const { event, res } = makeEvent();

    const result = await proxyEventStream(event, "/events/orders/");

    expect(result).toBe("");
    expect(res.statusCode).toBe(403);
    // Não vaza headers de SSE numa recusa.
    expect(res.getHeader("content-type")).not.toBe("text/event-stream");
    expect(res.getHeader("cache-control")).toBe("private, no-store");
    expect(res.getHeader("x-content-type-options")).toBe("nosniff");
  });

  it("responde 502 quando o upstream do Django falha", async () => {
    (fetch as any).mockImplementationOnce(() => Promise.reject(new Error("down")));
    const { event, res } = makeEvent();

    const result = await proxyEventStream(event, "/events/kds/bancada/");

    expect(result).toBe("");
    expect(res.statusCode).toBe(502);
    expect(res.getHeader("cache-control")).toBe("private, no-store");
    expect(res.getHeader("x-frame-options")).toBe("DENY");
  });

  it("aborta o upstream quando o cliente fecha a conexão", async () => {
    let signal: AbortSignal | undefined;
    (fetch as any).mockImplementationOnce((_url: string, options: any) => {
      signal = options.signal;
      return Promise.resolve(streamResponse(200, true));
    });
    const { event, req } = makeEvent();

    await proxyEventStream(event, "/events/orders/");
    expect(signal?.aborted).toBe(false);
    req.emit("close");
    expect(signal?.aborted).toBe(true);
  });

  it("repassa o corpo e termina limpo quando o upstream termina", async () => {
    const { event, res } = makeEvent();
    const destroy = vi.spyOn(res, "destroy");
    const result = (await proxyEventStream(event, "/events/orders/")) as ReadableStream<Uint8Array>;
    const reader = result.getReader();
    expect((await reader.read()).value).toEqual(new Uint8Array([1]));
    expect((await reader.read()).done).toBe(true);
    expect(destroy).not.toHaveBeenCalled();
  });

  it("Django morre no meio do stream: derruba a resposta para o EventSource reconectar (WP-F15)", async () => {
    // O socket do upstream some (Django parado): o corpo erra depois do primeiro evento.
    let failUpstream: (err: Error) => void = () => {};
    (fetch as any).mockImplementationOnce(() =>
      Promise.resolve({
        ok: true,
        status: 200,
        body: new ReadableStream<Uint8Array>({
          start(c) {
            c.enqueue(new Uint8Array([1]));
            failUpstream = (err) => c.error(err);
          },
        }),
      }),
    );
    const { event, res } = makeEvent();
    const destroy = vi.spyOn(res, "destroy");
    const result = (await proxyEventStream(event, "/events/production/")) as ReadableStream<Uint8Array>;
    const reader = result.getReader();
    expect((await reader.read()).value).toEqual(new Uint8Array([1]));
    failUpstream(new Error("other side closed"));
    await expect(reader.read()).rejects.toThrow("other side closed");
    expect(destroy).toHaveBeenCalled();
  });

  it("responde 502 quando o Django nao conecta dentro do prazo (issue #2338)", async () => {
    vi.useFakeTimers();
    try {
      (fetch as any).mockImplementationOnce((_url: string, options: any) => new Promise((_resolve, reject) => {
        options.signal.addEventListener("abort", () => reject(new Error("aborted")));
      }));
      const { event, res } = makeEvent();
      const outcome = proxyEventStream(event, "/events/orders/").then((value) => ({ value }));

      await vi.advanceTimersByTimeAsync(15_000);
      const settled = await Promise.race([
        outcome.then(() => "settled"),
        Promise.resolve("pending"),
      ]);

      expect(settled).toBe("settled");
      expect(res.statusCode).toBe(502);
      expect(await outcome).toEqual({ value: "" });
    } finally {
      vi.useRealTimers();
    }
  });

  it("derruba o stream quando o upstream fica mudo além do prazo (issue #2338)", async () => {
    vi.useFakeTimers();
    try {
      let signal: AbortSignal | undefined;
      (fetch as any).mockImplementationOnce((_url: string, options: any) => {
        signal = options.signal;
        return Promise.resolve({
          ok: true,
          status: 200,
          body: new ReadableStream<Uint8Array>({ start() {} }),
        });
      });
      const { event, res } = makeEvent();
      const destroy = vi.spyOn(res, "destroy");
      const result = (await proxyEventStream(event, "/events/orders/")) as ReadableStream<Uint8Array>;
      const reader = result.getReader();
      const read = reader.read();
      let settled = false;
      read.then(() => { settled = true; }, () => { settled = true; });

      await vi.advanceTimersByTimeAsync(60_000);

      expect(settled).toBe(true);
      await expect(read).rejects.toThrow("idle timeout");
      expect(signal?.aborted).toBe(true);
      expect(destroy).toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("ssePath — caminho same-origin das rotas SSE do BFF", () => {
  it("app na raiz (baseURL '/'): caminho sai limpo", () => {
    expect(ssePath("/sse/orders", "/")).toBe("/sse/orders");
  });

  it("app sob prefixo (ex.: KDS em /kds/): prefixa sem barra dupla", () => {
    expect(ssePath("/sse/kds/bancada", "/kds/")).toBe("/kds/sse/kds/bancada");
  });

  it("normaliza caminho sem barra inicial", () => {
    expect(ssePath("sse/orders", "/kds/")).toBe("/kds/sse/orders");
  });
});
