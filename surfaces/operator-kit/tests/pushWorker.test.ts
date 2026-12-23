import { describe, expect, it, vi } from "vitest";
import { OPERATOR_PUSH_WORKER } from "../runtime/server/push-worker";

// O IndexedDB da origem, comum aos Service Workers de todos os apps da suíte. Como a
// especificação manda, duas transações "readwrite" no mesmo store correm uma depois da outra.
function originIndexedDB() {
  const records = new Map<string, unknown>();
  let created = false;
  let turn: Promise<void> = Promise.resolve();
  const later = () => new Promise<void>((resolve) => setTimeout(resolve, 0));
  return {
    open() {
      const request: any = {};
      later().then(() => {
        request.result = {
          close() {},
          createObjectStore() { created = true; },
          transaction() {
            const operations: Array<() => void> = [];
            const transaction: any = {
              objectStore: () => ({
                get(key: string) {
                  const read: any = {};
                  operations.push(() => { read.result = structuredClone(records.get(key)); read.onsuccess?.(); });
                  return read;
                },
                put(value: unknown, key: string) { operations.push(() => { records.set(key, structuredClone(value)); }); },
              }),
            };
            turn = turn.then(async () => {
              await later();
              while (operations.length) { operations.shift()!(); await later(); }
              transaction.oncomplete?.();
            });
            return transaction;
          },
        };
        if (!created) request.onupgradeneeded?.();
        request.onsuccess?.();
      });
      return request;
    },
  };
}

function workerHarness(
  scope = "https://central.example.test/",
  windows: string[] = ["https://central.example.test/"],
  { brands = [] as string[], visible = [] as string[], indexedDB = originIndexedDB() as unknown } = {},
) {
  const listeners = new Map<string, (event: any) => void>();
  const navigate = vi.fn().mockResolvedValue(undefined);
  const focus = vi.fn().mockResolvedValue(undefined);
  const openWindow = vi.fn().mockResolvedValue(undefined);
  const clients = {
    matchAll: vi.fn().mockResolvedValue(windows.map((url) => ({
      url,
      navigate,
      focus,
      visibilityState: visible.includes(url) ? "visible" : "hidden",
    }))),
    openWindow,
  };
  const self = {
    location: { origin: new URL(scope).origin },
    indexedDB,
    navigator: brands.length ? { userAgentData: { brands: brands.map((brand) => ({ brand, version: "143" })) } } : {},
    registration: { scope, showNotification: vi.fn().mockResolvedValue(undefined) },
    addEventListener: (name: string, listener: (event: any) => void) => listeners.set(name, listener),
  };
  Function("self", "clients", OPERATOR_PUSH_WORKER)(self, clients);
  return { listeners, navigate, focus, openWindow, self };
}

describe("operator push service worker", () => {
  it("na suíte (ADR-052), o aviso da Cozinha não navega a janela do PDV", async () => {
    const harness = workerHarness("https://sistema.example.test/cozinha/", ["https://sistema.example.test/pdv/"]);
    let pending = Promise.resolve();
    harness.listeners.get("notificationclick")!({
      notification: { close: vi.fn(), data: { action_url: "https://sistema.example.test/cozinha/tickets/4" } },
      waitUntil: (value: Promise<void>) => { pending = value; },
    });
    await pending;
    expect(harness.navigate).not.toHaveBeenCalled();
    expect(harness.openWindow).toHaveBeenCalledWith("https://sistema.example.test/cozinha/tickets/4");
  });

  it("na suíte, o aviso sem destino abre a raiz do app, e a assinatura fala com a API do app", async () => {
    const harness = workerHarness("https://sistema.example.test/cozinha/", []);
    let pending = Promise.resolve();
    harness.listeners.get("notificationclick")!({
      notification: { close: vi.fn(), data: {} },
      waitUntil: (value: Promise<void>) => { pending = value; },
    });
    await pending;
    expect(harness.openWindow).toHaveBeenCalledWith("https://sistema.example.test/cozinha/");

    const fetchMock = vi.fn().mockResolvedValue({ ok: false });
    vi.stubGlobal("fetch", fetchMock);
    try {
      harness.listeners.get("pushsubscriptionchange")!({
        oldSubscription: { endpoint: "https://push/1", options: { applicationServerKey: "k" } },
        waitUntil: (value: Promise<void>) => { pending = value; },
      });
      await pending;
      expect(fetchMock.mock.calls[0][0]).toBe("https://sistema.example.test/cozinha/api/v1/backstage/notifications/push/");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("mostra push, abre a action_url e reassina endpoints rotacionados", () => {
    expect(OPERATOR_PUSH_WORKER).toContain('addEventListener("push"');
    expect(OPERATOR_PUSH_WORKER).toContain('addEventListener("notificationclick"');
    expect(OPERATOR_PUSH_WORKER).toContain('clients.openWindow(target)');
    expect(OPERATOR_PUSH_WORKER).toContain('addEventListener("pushsubscriptionchange"');
    expect(OPERATOR_PUSH_WORKER).toContain('method: "POST"');
  });

  it("executa notificationclick na rota same-origin e foca a janela", async () => {
    const harness = workerHarness();
    let pending = Promise.resolve();
    harness.listeners.get("notificationclick")!({
      notification: { close: vi.fn(), data: { action_url: "/alerts/9" } },
      waitUntil: (value: Promise<void>) => { pending = value; },
    });
    await pending;
    expect(harness.navigate).toHaveBeenCalledWith("https://central.example.test/alerts/9");
    expect(harness.focus).toHaveBeenCalledOnce();
  });

  it("abre a surface canônica em vez de navegar cliente de outro origin", async () => {
    const harness = workerHarness();
    let pending = Promise.resolve();
    harness.listeners.get("notificationclick")!({
      notification: { close: vi.fn(), data: { action_url: "https://mkt.example.test/announcements/7" } },
      waitUntil: (value: Promise<void>) => { pending = value; },
    });
    await pending;
    expect(harness.openWindow).toHaveBeenCalledWith("https://mkt.example.test/announcements/7");
    expect(harness.navigate).not.toHaveBeenCalled();
  });

  it("vibra quando o servidor manda o padrão (Cozinha) e não vibra sem ele", async () => {
    const harness = workerHarness();
    let pending: Promise<void> = Promise.resolve();
    const push = (payload: object) =>
      harness.listeners.get("push")!({
        data: { json: () => payload },
        waitUntil: (value: Promise<void>) => { pending = value; },
      });
    push({ title: "Atrasado: S84 passou de 10 min", vibrate: [120, 90, 120, 90, 120, "x", 99999] });
    await pending;
    expect(harness.self.registration.showNotification).toHaveBeenLastCalledWith(
      "Atrasado: S84 passou de 10 min",
      expect.objectContaining({ vibrate: [120, 90, 120, 90, 120], renotify: true }),
    );
    push({ title: "Pedido" });
    await pending;
    expect(harness.self.registration.showNotification).toHaveBeenLastCalledWith(
      "Pedido",
      expect.objectContaining({ vibrate: undefined, renotify: false }),
    );
  });

  it("o crítico fica na tela até alguém tocar; o comum some sozinho", async () => {
    const harness = workerHarness();
    let pending: Promise<void> = Promise.resolve();
    const push = (payload: object) =>
      harness.listeners.get("push")!({
        data: { json: () => payload },
        waitUntil: (value: Promise<void>) => { pending = value; },
      });
    push({ title: "Pedido iFood 3417 novo: aceite até 15:37", severity: "critical" });
    await pending;
    expect(harness.self.registration.showNotification).toHaveBeenLastCalledWith(
      "Pedido iFood 3417 novo: aceite até 15:37",
      expect.objectContaining({ requireInteraction: true, renotify: true }),
    );
    push({ title: "Relatório pronto", severity: "information" });
    await pending;
    expect(harness.self.registration.showNotification).toHaveBeenLastCalledWith(
      "Relatório pronto",
      expect.objectContaining({ requireInteraction: false, renotify: false }),
    );
  });

  // DEV-2026-1553: no PC do caixa, cada item mandado à Cozinha virava aviso do Windows
  // por cima do PDV aberto, e um por app com avisos ligados no mesmo PC.
  describe("aviso do sistema só para quem não está olhando a suíte", () => {
    const pdv = "https://sistema.example.test/pdv/";
    function pushTo(harness: ReturnType<typeof workerHarness>, payload: object) {
      let pending: Promise<void> = Promise.resolve();
      harness.listeners.get("push")!({
        data: { json: () => payload },
        waitUntil: (value: Promise<void>) => { pending = value; },
      });
      return pending;
    }
    const chrome = ["Google Chrome", "Chromium", "Not_A Brand"];
    const kitchen = { notification_id: 41, tag: "kds_ticket_new:kds_ticket:7:1", title: "Pedido novo na Chapa", severity: "action_required", vibrate: [400] };

    it("com o PDV à vista no Chrome ou no Edge, o aviso da Cozinha não vira aviso do Windows", async () => {
      for (const brands of [chrome, ["Microsoft Edge", "Chromium", "Not_A Brand"]]) {
        const harness = workerHarness("https://sistema.example.test/cozinha/", [pdv], { brands, visible: [pdv] });
        await pushTo(harness, kitchen);
        expect(harness.self.registration.showNotification, brands[0]).not.toHaveBeenCalled();
      }
    });

    it("o crítico (iFood esperando aceite) sai mesmo com a suíte à vista", async () => {
      const harness = workerHarness("https://sistema.example.test/gestor/", [pdv], { brands: chrome, visible: [pdv] });
      await pushTo(harness, { notification_id: 9, tag: "ifood:9", title: "Pedido iFood 3417 novo", severity: "critical" });
      expect(harness.self.registration.showNotification).toHaveBeenCalledOnce();
    });

    it("com a suíte minimizada ou fechada, o aviso sai", async () => {
      for (const windows of [[pdv], []]) {
        const harness = workerHarness("https://sistema.example.test/cozinha/", windows, { brands: chrome });
        await pushTo(harness, kitchen);
        expect(harness.self.registration.showNotification).toHaveBeenCalledOnce();
      }
    });

    it("fora do Chromium o aviso sai sempre: o Safari revoga a assinatura do push sem aviso", async () => {
      const harness = workerHarness("https://sistema.example.test/cozinha/", [pdv], { visible: [pdv] });
      await pushTo(harness, kitchen);
      expect(harness.self.registration.showNotification).toHaveBeenCalledOnce();
    });

    it("o mesmo fato, recebido pelas assinaturas de dois apps, leva a mesma etiqueta (um aviso só)", async () => {
      const tags: string[] = [];
      for (const scope of ["https://sistema.example.test/", "https://sistema.example.test/cozinha/"]) {
        for (const payload of [kitchen, { ...kitchen, tag: undefined }]) {
          const harness = workerHarness(scope, [], { brands: chrome });
          await pushTo(harness, payload);
          tags.push(harness.self.registration.showNotification.mock.calls[0][1].tag);
        }
      }
      expect(tags).toEqual([kitchen.tag, "notification-41", kitchen.tag, "notification-41"]);
    });
  });

  // #5744: na suíte cada app tem a sua assinatura, e o mesmo fato chega a todas. Com a
  // Central e a Cozinha ligadas no mesmo PC, o pedido do iFood tocava duas vezes.
  describe("o mesmo fato toca uma vez por dispositivo, não uma por app", () => {
    const origin = "https://sistema.example.test/";
    const apps = [origin, origin + "cozinha/", origin + "gestor/"];
    const ifood = { notification_id: 9, tag: "ifood:9", title: "Pedido iFood 3417 novo", severity: "critical", vibrate: [400, 150, 400, 150, 400] };
    const kitchen = { notification_id: 41, tag: "kds:7", title: "Atrasado: S84 passou de 10 min", severity: "warning", vibrate: [120, 90, 120, 90, 120] };
    function deliver(harness: ReturnType<typeof workerHarness>, payload: object) {
      let pending: Promise<void> = Promise.resolve();
      harness.listeners.get("push")!({
        data: { json: () => payload },
        waitUntil: (value: Promise<void>) => { pending = value; },
      });
      return pending;
    }
    function shown(harnesses: Array<ReturnType<typeof workerHarness>>) {
      return harnesses.flatMap((harness) => harness.self.registration.showNotification.mock.calls.map((call: any[]) => call[1]));
    }
    const rings = (options: any[]) => options.filter((option) => option.silent !== true);

    it("o crítico e o da Cozinha, recebidos ao mesmo tempo por três apps, tocam e vibram uma vez só", async () => {
      for (const payload of [ifood, kitchen]) {
        const indexedDB = originIndexedDB();
        const harnesses = apps.map((scope) => workerHarness(scope, [], { indexedDB }));
        await Promise.all(harnesses.map((harness) => deliver(harness, payload)));
        const options = shown(harnesses);
        // Nada some: cada app mostra o aviso, com a etiqueta do fato.
        expect(options.map((option) => option.tag), payload.title).toEqual([payload.tag, payload.tag, payload.tag]);
        expect(rings(options), payload.title).toHaveLength(1);
        expect(rings(options)[0], payload.title).toMatchObject({ renotify: true, vibrate: payload.vibrate });
        expect(options.filter((option) => option.vibrate || option.renotify), payload.title).toHaveLength(1);
      }
    });

    it("o fato seguinte toca de novo, e o crítico segue na tela até alguém tocar", async () => {
      const indexedDB = originIndexedDB();
      const harnesses = apps.map((scope) => workerHarness(scope, [], { indexedDB }));
      for (const payload of [ifood, { ...ifood, notification_id: 10, tag: "ifood:10" }]) {
        await Promise.all(harnesses.map((harness) => deliver(harness, payload)));
      }
      const options = shown(harnesses);
      expect(rings(options).map((option) => option.tag)).toEqual(["ifood:9", "ifood:10"]);
      expect(options.every((option) => option.requireInteraction === true)).toBe(true);
    });

    it("sem IndexedDB, ou com erro nele, na dúvida, cada app toca: perder o fato é pior que repeti-lo", async () => {
      const broken = { open() { throw new DOMException("bloqueado", "SecurityError"); } };
      const failing = { open() { const request: any = {}; setTimeout(() => request.onerror?.(), 0); return request; } };
      for (const indexedDB of [null, broken, failing]) {
        // O mesmo banco para os dois apps: se o fallback não tocasse, o segundo ficaria calado.
        const harnesses = apps.slice(0, 2).map((scope) => workerHarness(scope, [], { indexedDB }));
        await Promise.all(harnesses.map((harness) => deliver(harness, ifood)));
        expect(rings(shown(harnesses))).toHaveLength(2);
        expect(shown(harnesses).every((option) => option.renotify === true)).toBe(true);
      }
    });
  });

  it("mantém o transporte fora do cache e limita destinos ao mesmo origin", () => {
    expect(OPERATOR_PUSH_WORKER).toContain('credentials: "include"');
    expect(OPERATOR_PUSH_WORKER).toContain("url.origin === self.location.origin");
    expect(OPERATOR_PUSH_WORKER).not.toContain("caches.open");
  });
});
