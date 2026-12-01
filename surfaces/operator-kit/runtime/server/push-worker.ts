import { defineEventHandler, setResponseHeader } from "h3";

export const OPERATOR_PUSH_WORKER = String.raw`
// O escopo do SW é a raiz do app: "https://pdv.x/" no subdomínio, "https://sistema.x/pdv/"
// na suíte (ADR-052). Tudo que é do app sai dele, nunca da raiz da origem, que na
// suíte é de outro app.
const SHOPMAN_APP_ROOT = self.registration.scope;
const SHOPMAN_PUSH_API = new URL("api/v1/backstage/notifications/push/", SHOPMAN_APP_ROOT).href;

function shopmanSafeActionUrl(value) {
  if (typeof value !== "string") return SHOPMAN_APP_ROOT;
  try {
    const url = new URL(value, SHOPMAN_APP_ROOT);
    return url.protocol === "https:" || url.origin === self.location.origin ? url.href : SHOPMAN_APP_ROOT;
  } catch {
    return SHOPMAN_APP_ROOT;
  }
}

self.addEventListener("push", event => {
  let payload = {};
  try { payload = event.data ? event.data.json() : {}; } catch { payload = {}; }
  const title = typeof payload.title === "string" && payload.title ? payload.title : "Novo aviso";
  const tag = typeof payload.tag === "string" && payload.tag ? payload.tag : "shopman-notification";
  // A Cozinha vibra no bolso (o padrão vem do servidor: atraso = três toques curtos).
  const vibrate = Array.isArray(payload.vibrate)
    ? payload.vibrate.filter(value => Number.isFinite(value) && value >= 0 && value <= 2000).slice(0, 10)
    : undefined;
  // O crítico (pedido do iFood esperando aceite) fica na tela até alguém tocar.
  const critical = payload.severity === "critical";
  event.waitUntil(self.registration.showNotification(title, {
    body: typeof payload.body === "string" ? payload.body : "",
    tag,
    renotify: critical || Boolean(vibrate && vibrate.length),
    requireInteraction: critical,
    vibrate: vibrate && vibrate.length ? vibrate : undefined,
    data: { action_url: shopmanSafeActionUrl(payload.action_url) },
  }));
});

self.addEventListener("notificationclick", event => {
  event.notification.close();
  const target = shopmanSafeActionUrl(event.notification.data && event.notification.data.action_url);
  event.waitUntil(clients.matchAll({ type: "window", includeUncontrolled: true }).then(async all => {
    if (new URL(target).origin !== self.location.origin) return clients.openWindow(target);
    // Só janela deste app: na suíte a origem é de todos, e o aviso da Cozinha não pode
    // navegar o PDV no meio da venda.
    const windows = all.filter(client => client.url.startsWith(SHOPMAN_APP_ROOT));
    const samePath = windows.find(client => {
      try { return new URL(client.url).pathname === new URL(target).pathname; } catch { return false; }
    });
    const candidate = samePath || windows[0];
    if (candidate) {
      if ("navigate" in candidate) await candidate.navigate(target);
      return candidate.focus();
    }
    return clients.openWindow(target);
  }));
});

self.addEventListener("pushsubscriptionchange", event => {
  event.waitUntil((async () => {
    const oldSubscription = event.oldSubscription;
    const oldEndpoint = oldSubscription && oldSubscription.endpoint;
    const options = oldSubscription && oldSubscription.options;
    if (!oldEndpoint || !options || !options.applicationServerKey) return;
    const response = await fetch(SHOPMAN_PUSH_API, { credentials: "include", headers: { accept: "application/json" } });
    if (!response.ok) return;
    const body = await response.json();
    const device = Array.isArray(body.devices) ? body.devices.find(item => item.endpoint === oldEndpoint) : null;
    if (!device) return;
    const subscription = event.newSubscription || await self.registration.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: options.applicationServerKey,
    });
    await fetch(SHOPMAN_PUSH_API, {
      method: "POST",
      credentials: "include",
      headers: { "content-type": "application/json", accept: "application/json" },
      body: JSON.stringify({
        subscription: subscription.toJSON(),
        surface_ref: device.surface_ref,
        device_label: device.device_label,
        categories: device.categories,
      }),
    });
  })());
});
`;

export default defineEventHandler(event => {
  setResponseHeader(event, "content-type", "application/javascript; charset=utf-8");
  setResponseHeader(event, "cache-control", "no-cache, no-store, must-revalidate");
  return OPERATOR_PUSH_WORKER;
});
