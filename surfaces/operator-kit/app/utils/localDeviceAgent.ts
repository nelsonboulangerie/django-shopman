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
  drawer_lock?: { calibrated?: boolean; unreadable?: boolean; unchanged?: number; unproven?: boolean; unproven_at?: string | null };
  /** No /print: "confirmed" quando a impressora disse que o papel saiu; "unconfirmed" quando ela não informa. */
  paper?: "confirmed" | "unconfirmed";
  paper_reason?: string;
};

/**
 * O /print espera a impressora dizer que o papel saiu (status antes e depois, e
 * o trabalho fora da fila): leva segundos. Abaixo disso, a tela daria "não
 * saiu" com o papel saindo, e o "imprimir de novo" viraria duas vias.
 */
export const LOCAL_DEVICE_AGENT_PRINT_TIMEOUT_MS = 25_000;

/** Ninguém atende na porta do agente: a frase do balcão, uma fonte só para todo app. */
export const LOCAL_DEVICE_AGENT_NOT_RUNNING_MESSAGE =
  "O programa da impressora não está ligado neste computador. Reinicie o computador ou chame o gerente.";

/** A reinstalação é do gerente, pelo Admin (o lugar real, com o nome do botão): o balcão chama quem faz. */
const LOCAL_DEVICE_AGENT_REINSTALL = "Chame o gerente para reinstalar o programa: no Admin, em Caixa, Terminais, abra o terminal deste balcão e toque em Baixar o agente e ver como instalar.";

const LOCAL_DEVICE_AGENT_TOO_OLD_MESSAGE =
  `O programa da impressora deste computador está desatualizado e não conhece esta função. ${LOCAL_DEVICE_AGENT_REINSTALL}`;

export class LocalDeviceAgentTooOldError extends Error {
  constructor(readonly route: string) {
    super(LOCAL_DEVICE_AGENT_TOO_OLD_MESSAGE);
    this.name = "LocalDeviceAgentTooOldError";
  }
}

/**
 * Por que o navegador não chegou ao agente, quando dá para saber.
 *
 * Todo `TypeError` do fetch virava "o agente não está rodando". Em 21/12/2026 o
 * dono reinstalou o agente do balcão por causa dessa frase (HELP-0001), e o teste
 * pelo terminal abria a gaveta: o agente estava de pé. Três causas dão o mesmo
 * `TypeError`, e cada uma pede uma saída diferente:
 *
 * - `origin_refused`: o agente atende, mas o endereço deste sistema não está na
 *   lista de origens dele (o PDV mudou de endereço em 01/12; quem instalou antes
 *   ficou com o endereço velho). Saída: reinstalar pelo comando do Admin.
 * - `browser_blocked`: o navegador negou a esta página o acesso à rede local.
 *   Saída: permitir no cadeado do endereço.
 * - `browser_asking`: o navegador está com o pedido de permissão aberto e a
 *   chamada ficou esperando. Saída: tocar em Permitir.
 *
 * Sem nenhuma dessas provas, ninguém atende na porta: o programa não está ligado. A
 * frase diz isso na língua do balcão e a saída real (o instalador sobe o agente no
 * logon do computador, #5622), sem "agente" nem "estação". As três causas falam a
 * mesma língua (DEV-2026-1504): o programa da impressora, e o gesto de quem está ali.
 */
export type LocalDeviceAgentUnreachableCause = "origin_refused" | "browser_blocked" | "browser_asking";

const LOCAL_DEVICE_AGENT_UNREACHABLE_MESSAGES: Record<LocalDeviceAgentUnreachableCause, string> = {
  origin_refused:
    `O programa da impressora está ligado, mas não aceita o endereço deste sistema. ${LOCAL_DEVICE_AGENT_REINSTALL}`,
  browser_blocked:
    "O navegador está bloqueando o programa da impressora. "
    + "No cadeado ao lado do endereço, permita o acesso a apps no dispositivo e à rede local, e recarregue a página.",
  browser_asking:
    "O navegador está pedindo permissão para falar com o programa da impressora. "
    + "Toque em Permitir no aviso do navegador.",
};

export class LocalDeviceAgentUnreachableError extends Error {
  constructor(readonly reason: LocalDeviceAgentUnreachableCause) {
    super(LOCAL_DEVICE_AGENT_UNREACHABLE_MESSAGES[reason]);
    this.name = "LocalDeviceAgentUnreachableError";
  }
}

/** A sonda de diagnóstico é curta: só corre depois que a chamada de verdade falhou. */
const DIAGNOSIS_TIMEOUT_MS = 1_000;

/**
 * Nomes da permissão de acesso local no Chrome: `local-network-access` nasceu
 * primeiro e depois se dividiu em `loopback-network` ("Apps no dispositivo") e
 * `local-network` ("Rede local"). O agente mora na loopback, então essa vem
 * antes; a frase nomeia os dois controles, porque o rótulo muda com a versão.
 */
const LOCAL_ACCESS_PERMISSIONS = ["loopback-network", "local-network-access", "local-network"];
const LOOPBACK_PAGE_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]"]);

async function localAccessPermission(): Promise<PermissionState | ""> {
  if (typeof navigator === "undefined" || !navigator.permissions?.query) return "";
  // Página servida da própria loopback não cruza para a rede local: a permissão
  // nem entra na conta, e o estado dela ali não explica falha nenhuma.
  if (typeof location !== "undefined" && LOOPBACK_PAGE_HOSTS.has(location.hostname)) return "";
  for (const name of LOCAL_ACCESS_PERMISSIONS) {
    try {
      return (await navigator.permissions.query({ name } as unknown as PermissionDescriptor)).state;
    } catch {
      // silêncio-deliberado: este navegador não conhece este nome; o próximo da lista é perguntado.
      continue;
    }
  }
  return "";
}

/** Alguém atende na porta do agente? `no-cors` responde opaco mesmo com a origem recusada. */
async function agentAnswers(agentUrl: string): Promise<boolean> {
  try {
    await fetch(`${agentUrl}/health`, { mode: "no-cors", signal: AbortSignal.timeout(DIAGNOSIS_TIMEOUT_MS) });
    return true;
  } catch {
    // silêncio-deliberado: a sonda falhar É a resposta (ninguém atende ou o navegador barrou); quem chama diz qual.
    return false;
  }
}

/** Troca a falha crua do fetch pela causa provada, quando há prova; senão devolve a mesma falha. */
async function explainUnreachable(agentUrl: string, error: unknown): Promise<unknown> {
  if (error instanceof DOMException && error.name === "TimeoutError") {
    return (await localAccessPermission()) === "prompt" ? new LocalDeviceAgentUnreachableError("browser_asking") : error;
  }
  if (!(error instanceof TypeError)) return error;
  if (await agentAnswers(agentUrl)) return new LocalDeviceAgentUnreachableError("origin_refused");
  if ((await localAccessPermission()) === "denied") return new LocalDeviceAgentUnreachableError("browser_blocked");
  return error;
}

export async function callLocalDeviceAgent(
  config: LocalDeviceAgentConfig | null | undefined,
  path: string,
  body?: Record<string, unknown>,
  timeoutMs = 3_000,
): Promise<LocalDeviceAgentResponse> {
  if (!config?.agent_url) throw new Error("Terminal sem agente local configurado.");
  let response: Response;
  try {
    response = await fetch(`${config.agent_url}${path}`, {
      method: body ? "POST" : "GET",
      headers: body ? { "content-type": "application/json" } : undefined,
      body: body ? JSON.stringify({ token: config.token || "", ...body }) : undefined,
      signal: AbortSignal.timeout(timeoutMs),
    });
  } catch (error) {
    throw await explainUnreachable(config.agent_url, error);
  }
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
  const payload = await callLocalDeviceAgent(
    config,
    "/print",
    { payload_b64: payloadB64, title },
    LOCAL_DEVICE_AGENT_PRINT_TIMEOUT_MS,
  );
  if (payload.ok === false)
    throw new Error(String(payload.error || "O agente recusou a impressão."));
  return payload;
}

export function localDeviceAgentErrorMessage(error: unknown): string {
  if (error instanceof DOMException && error.name === "TimeoutError")
    return "O agente local não respondeu.";
  if (error instanceof TypeError)
    return LOCAL_DEVICE_AGENT_NOT_RUNNING_MESSAGE;
  if (error instanceof LocalDeviceAgentTooOldError) return LOCAL_DEVICE_AGENT_TOO_OLD_MESSAGE;
  if (error instanceof LocalDeviceAgentUnreachableError) return LOCAL_DEVICE_AGENT_UNREACHABLE_MESSAGES[error.reason];
  return ownErrorMessage(error) || "O agente local recusou o pedido.";
}
