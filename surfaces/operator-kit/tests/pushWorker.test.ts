import { describe, expect, it, vi } from "vitest";
import { OPERATOR_PUSH_WORKER } from "../runtime/server/push-worker";

function workerHarness(
  scope = "https://central.example.test/",
  windows: string[] = ["https://central.example.test/"],
) {
  const listeners = new Map<string, (event: any) => void>();
  const navigate = vi.fn().mockResolvedValue(undefined);
  const focus = vi.fn().mockResolvedValue(undefined);
  const openWindow = vi.fn().mockResolvedValue(undefined);
  const clients = {
    matchAll: vi.fn().mockResolvedValue(windows.map((url) => ({ url, navigate, focus }))),
    openWindow,
  };
  const self = {
    location: { origin: new URL(scope).origin },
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

  it("mantém o transporte fora do cache e limita destinos ao mesmo origin", () => {
    expect(OPERATOR_PUSH_WORKER).toContain('credentials: "include"');
    expect(OPERATOR_PUSH_WORKER).toContain("url.origin === self.location.origin");
    expect(OPERATOR_PUSH_WORKER).not.toContain("caches.open");
  });
});
