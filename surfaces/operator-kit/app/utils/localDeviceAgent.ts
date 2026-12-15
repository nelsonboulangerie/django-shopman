/** Shared client for the authenticated device agent on loopback.
 *
 * Domain apps compose and authorize their own documents. This module only
 * transports an already-authorized command to the operator's own device.
 * It is public to Nuxt operator surfaces through the operator-kit layer, but
 * the agent itself remains private to loopback + origin allowlist + token.
 */

import { ownErrorMessage } from "./httpError";

export interface LocalDeviceAgentConfig {
  agent_url?: string;
  token?: string;
}

export type LocalDeviceAgentResponse = Record<string, unknown> & {
  ok?: boolean;
  error?: string;
  reason?: string;
  queue?: string;
  job_id?: string;
  build?: string;
  known?: boolean;
  open?: boolean;
  raw?: string;
  calibrated?: boolean;
  drawer_lock?: { calibrated?: boolean };
};

const LOCAL_DEVICE_AGENT_TOO_OLD_MESSAGE =
  "O agente desta estação está desatualizado e não conhece esta função. "
  + "Baixe e reinstale pelo gestor, em Terminais do PDV.";

export class LocalDeviceAgentTooOldError extends Error {
  constructor(readonly route: string) {
    super(LOCAL_DEVICE_AGENT_TOO_OLD_MESSAGE);
    this.name = "LocalDeviceAgentTooOldError";
  }
}

export async function callLocalDeviceAgent(
  config: LocalDeviceAgentConfig | null | undefined,
  path: string,
  body?: Record<string, unknown>,
  timeoutMs = 3_000,
): Promise<LocalDeviceAgentResponse> {
  if (!config?.agent_url) throw new Error("Terminal sem agente local configurado.");
  const response = await fetch(`${config.agent_url}${path}`, {
    method: body ? "POST" : "GET",
    headers: body ? { "content-type": "application/json" } : undefined,
    body: body ? JSON.stringify({ token: config.token || "", ...body }) : undefined,
    signal: AbortSignal.timeout(timeoutMs),
  });
  // Corpo que não é JSON: com status ruim, o erro diz o status; com 200, o agente não
  // confirmou nada, e quem chama segue para a próxima rota em vez de dar por feito (K2, #3918).
  let payload: LocalDeviceAgentResponse | null;
  try {
    payload = (await response.json()) as LocalDeviceAgentResponse;
  } catch {
    payload = null;
  }
  if (!response.ok) {
    if (response.status === 404) throw new LocalDeviceAgentTooOldError(path);
    throw new Error(String(payload?.error || `Agente respondeu ${response.status}.`));
  }
  if (!payload || typeof payload !== "object") throw new Error("O agente respondeu sem confirmar.");
  return payload;
}

export async function printWithLocalDeviceAgent(
  config: LocalDeviceAgentConfig,
  payloadB64: string,
  title: string,
): Promise<LocalDeviceAgentResponse> {
  const payload = await callLocalDeviceAgent(config, "/print", {
    payload_b64: payloadB64,
    title,
  });
  if (payload.ok === false)
    throw new Error(String(payload.error || "O agente recusou a impressão."));
  return payload;
}

export function localDeviceAgentErrorMessage(error: unknown): string {
  if (error instanceof DOMException && error.name === "TimeoutError")
    return "O agente local não respondeu.";
  if (error instanceof TypeError)
    return "O agente local desta estação não está rodando.";
  if (error instanceof LocalDeviceAgentTooOldError) return LOCAL_DEVICE_AGENT_TOO_OLD_MESSAGE;
  return ownErrorMessage(error) || "O agente local recusou o pedido.";
}
