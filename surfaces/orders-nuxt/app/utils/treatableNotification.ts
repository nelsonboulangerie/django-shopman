const DEFAULT_REGISTRATION_WAIT_MS = 1_000;

export interface TreatableNotificationRuntime {
  permission: NotificationPermission;
  serviceWorker?: Pick<ServiceWorkerContainer, "getRegistration" | "ready">;
  actionUrl: string;
  registrationWaitMs?: number;
  /** O que dizer quando o fato não é "pode ser tratado" (o pedido que passou da meta). */
  body?: string;
}

async function availableRegistration(
  serviceWorker: NonNullable<TreatableNotificationRuntime["serviceWorker"]>,
  waitMs: number,
): Promise<ServiceWorkerRegistration | null> {
  const current = await serviceWorker.getRegistration();
  if (current) return current;

  let timeout: ReturnType<typeof setTimeout> | undefined;
  try {
    return await Promise.race([
      // Sem service worker pronto, é o mesmo "sem registro" logo abaixo.
      // silêncio-deliberado: a notificação local é extra; SSE, som e título do painel seguem avisando.
      Promise.resolve(serviceWorker.ready).catch(() => null),
      new Promise<null>((resolve) => {
        timeout = setTimeout(resolve, Math.max(0, waitMs), null);
      }),
    ]);
  } finally {
    if (timeout) clearTimeout(timeout);
  }
}

/**
 * Mostra o alerta local pelo service worker, sem pedir permissão e sem bloquear
 * som/título do painel. O Web Push remoto é uma perna independente.
 */
export async function showTreatableOrderNotification(
  ref_: string,
  runtime: TreatableNotificationRuntime,
): Promise<boolean> {
  if (runtime.permission !== "granted" || !runtime.serviceWorker) return false;
  try {
    const registration = await availableRegistration(
      runtime.serviceWorker,
      runtime.registrationWaitMs ?? DEFAULT_REGISTRATION_WAIT_MS,
    );
    if (!registration) return false;
    await registration.showNotification(
      `Pedido para tratar${ref_ ? ` ${ref_}` : ""}`,
      {
        body: runtime.body || "Há um pedido que já pode ser tratado no painel.",
        tag: "gestor-treatable-order",
        data: { action_url: runtime.actionUrl || "/" },
      },
    );
    return true;
  } catch {
    // silêncio-deliberado: notificação local é enhancement; SSE, som e título continuam canônicos.
    return false;
  }
}
