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

// O aviso do sistema (Windows, Android) é para quem NÃO está olhando a suíte. Com uma
// janela dela à vista, a tela já tem SSE, sino e som; o mesmo fato no canto da tela era a
// "sinfonia de avisos" do caixa (DEV-2026-1553). Na suíte (ADR-052) a origem é uma só, e
// "includeUncontrolled" traz as janelas de todos os apps dela, não só as deste escopo.
function shopmanSuiteVisible() {
  return clients.matchAll({ type: "window", includeUncontrolled: true })
    .then(all => all.some(client => client.visibilityState === "visible"))
    // Na dúvida, o aviso sai: perder o fato é pior que repeti-lo.
    .catch(() => false);
}

// Calar só onde o navegador poupa a aba visível. O Chromium (Chrome, Edge) não cobra o
// "userVisibleOnly" quando há aba visível da mesma origem (IsTabVisible, em
// chrome/browser/push_messaging/push_messaging_notification_manager.cc). O Safari revoga
// a assinatura do push que não mostra aviso ("Meet Web Push", webkit.org/blog/12945), sem
// exceção para página aberta: lá o aviso segue sempre, para a assinatura não morrer muda.
function shopmanEngineSparesVisibleTab() {
  const brands = self.navigator && self.navigator.userAgentData && self.navigator.userAgentData.brands;
  return Array.isArray(brands) && brands.some(item => item && item.brand === "Chromium");
}

// O mesmo fato chega uma vez por assinatura, e na suíte cada app tem a sua. A etiqueta
// igual deixa um aviso só na tela, mas o aviso com "renotify" (o crítico do iFood, a
// Cozinha que vibra) tocava de novo a cada app do mesmo dispositivo (#5744). O Service
// Worker de um app não vê os avisos do outro ("getNotifications" filtra pelo registro,
// notifications.spec.whatwg.org), mas o IndexedDB é da origem, comum a todos eles: quem
// marca o fato primeiro toca, os outros mostram calados. A marca é uma transação
// "readwrite" num registro só, e duas dessas no mesmo store nunca correm juntas
// (IndexedDB, "transaction scheduling"): dois apps nunca tocam o mesmo fato.
const SHOPMAN_RANG_LIMIT = 64;
function shopmanFirstToRing(fact) {
  return new Promise(resolve => {
    // Na dúvida, toca: perder o fato é pior que repeti-lo.
    let request;
    try { request = self.indexedDB.open("shopman-push", 1); } catch { resolve(true); return; }
    request.onupgradeneeded = () => request.result.createObjectStore("rang");
    request.onerror = () => resolve(true);
    request.onsuccess = () => {
      const db = request.result;
      let first = true;
      try {
        const transaction = db.transaction("rang", "readwrite");
        const store = transaction.objectStore("rang");
        const read = store.get("facts");
        read.onsuccess = () => {
          const facts = Array.isArray(read.result) ? read.result : [];
          first = !facts.includes(fact);
          if (first) store.put([...facts, fact].slice(-SHOPMAN_RANG_LIMIT), "facts");
        };
        transaction.oncomplete = () => { db.close(); resolve(first); };
        transaction.onerror = transaction.onabort = () => { db.close(); resolve(true); };
      } catch {
        db.close();
        resolve(true);
      }
    };
  });
}

self.addEventListener("push", event => {
  let payload = {};
  try { payload = event.data ? event.data.json() : {}; } catch { payload = {}; }
  const title = typeof payload.title === "string" && payload.title ? payload.title : "Novo aviso";
  // A etiqueta é a identidade do fato (o servidor manda o grupo do aviso, ou o id dele).
  // O mesmo fato chega uma vez por assinatura (cada app da suíte tem a sua), e a
  // etiqueta igual substitui o aviso em vez de empilhar: a especificação casa etiqueta e
  // origem, não o registro do SW (notifications.spec.whatwg.org, "show steps").
  const id = Number.isInteger(payload.notification_id) ? payload.notification_id : null;
  const tag = typeof payload.tag === "string" && payload.tag
    ? payload.tag
    : id !== null ? "notification-" + id : "shopman-notification";
  // A Cozinha vibra no bolso (o padrão vem do servidor: atraso = três toques curtos).
  const vibrate = Array.isArray(payload.vibrate)
    ? payload.vibrate.filter(value => Number.isFinite(value) && value >= 0 && value <= 2000).slice(0, 10)
    : undefined;
  // O crítico (pedido do iFood esperando aceite) fica na tela até alguém tocar, e sai
  // sempre, com ou sem janela à vista.
  const critical = payload.severity === "critical";
  event.waitUntil((async () => {
    if (!critical && shopmanEngineSparesVisibleTab() && await shopmanSuiteVisible()) return;
    // O segundo app mostra o aviso (nada some, e o Safari exige aviso a cada push) calado:
    // sem som e sem vibrar. Calado, e não só sem "renotify", porque a ordem em que os
    // avisos dos dois apps chegam à tela não é garantida: chegue qual chegar, toca um só.
    const ring = id === null || await shopmanFirstToRing(id);
    await self.registration.showNotification(title, {
      body: typeof payload.body === "string" ? payload.body : "",
      tag,
      renotify: ring && (critical || Boolean(vibrate && vibrate.length)),
      silent: ring ? undefined : true,
      requireInteraction: critical,
      vibrate: ring && vibrate && vibrate.length ? vibrate : undefined,
      data: { action_url: shopmanSafeActionUrl(payload.action_url) },
    });
  })());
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
