import { screenNoAction, type OperatorScreenAlert } from "../../../operator-kit/app/presentation/screenState";
import type { POSTerminalComponentProjection } from "~/types/pos";

/**
 * Saúde do terminal com a resposta que só ESTA página alcança.
 *
 * O servidor projeta o que ele sabe (config declarada), mas o agente do balcão
 * vive na loopback da estação — de lá, o Django não enxerga nada. A sonda do
 * `/health` acontece aqui no navegador, e este módulo promove o resultado às
 * linhas do card: a Impressora e a Gaveta que o servidor marcou como "ready"/
 * "na estação" viram verdes ou vermelhas de verdade, e uma linha "Agente do
 * balcão" diz o estado do cano por onde tudo passa.
 *
 * Puro de propósito: recebe dados, devolve linhas. A sonda (fetch + intervalo)
 * mora em `useAgentHealth`; a cor e o popover moram no componente.
 */

/** O que a sonda respondeu. `ok: null` = agente configurado, sonda ainda no ar. */
export interface AgentProbe {
  ok: boolean | null;
  message: string;
  /**
   * A trava da gaveta está ARMADA nesta estação? Só o agente sabe: a medição da
   * polaridade vive no `agent.json` do balcão, e o Django nunca alcança a
   * loopback. `undefined` = agente anterior ao recurso, ou sonda ainda no ar.
   *
   * Sem esta linha no card, um balcão SEM medição era visualmente idêntico a um
   * protegido: a trava não agia, e nada dizia que ela não existia.
   */
  drawerLock?: AgentDrawerLock;
  /** O carimbo do agente (`/health` `build`); comparado ao `agent_build` da Projection. Ausente = sem resposta. */
  build?: string;
}

export interface TerminalHealthRow {
  key: string;
  label: string;
  status: string;
  message: string;
}

/** O estado honesto quando o agente caiu: diz O QUE acontece com os recibos. */
export const AGENT_OFFLINE_MESSAGE = "Agente offline. Recibos sairão pelo diálogo do navegador.";

/**
 * Linhas do card, com a sonda promovida por cima da projeção do servidor.
 *
 * `probe === null` = terminal sem agente configurado (gaveta de chave, impressão
 * pelo navegador): as linhas do servidor passam intactas e não existe linha de
 * agente — ausência não é defeito.
 */
export function terminalHealthRows(
  components: POSTerminalComponentProjection[],
  fiscal: { status: string; label: string; message: string },
  probe: AgentProbe | null,
): TerminalHealthRow[] {
  const rows: TerminalHealthRow[] = [];

  if (probe !== null) {
    rows.push({
      key: "agent",
      label: "Agente do balcão",
      status: probe.ok === null ? "deferred" : probe.ok ? "ready" : "error",
      message: probe.ok === null ? "sondando a estação" : probe.ok ? probe.message : AGENT_OFFLINE_MESSAGE,
    });
  }

  for (const component of components) {
    rows.push(promoteProbe(component, probe));
  }

  // A trava é recurso da estação, não do terminal declarado no servidor: só
  // aparece quando a sonda respondeu e o agente é novo o bastante para dizer.
  if (probe?.drawerLock) {
    const lock = probe.drawerLock;
    const armed = lock.calibrated;
    const mute = lock.unreadable || (lock.unchanged ?? 0) >= ABERTURAS_ATE_DIZER_QUE_NAO_INFORMA;
    rows.push({
      key: "drawer_lock",
      label: "Trava da gaveta",
      status: armed ? "ready" : "warning",
      message: armed
        ? "armada: a próxima venda não começa com a gaveta aberta"
        : mute
          ? "este balcão não informa se a gaveta está aberta: a venda começa mesmo com ela aberta"
          : "sem medição ainda: a trava não age até se ligar sozinha, depois de duas aberturas pelo sistema",
    });
  }

  rows.push({
    key: "fiscal",
    label: "Fiscal",
    status: fiscal.status,
    message: fiscal.message || fiscal.label,
  });

  return rows;
}

/**
 * A sonda só sobrescreve o que ela realmente mede: o caminho até a impressora
 * (e a gaveta pendurada nela) passa pelo agente. Um `warning` de configuração
 * do servidor fica de pé — agente saudável não conserta rolo mal declarado.
 * A impressora `absent` também é promovida quando HÁ agente: um terminal com
 * agente tem caminho de impressão por definição, declarado ou não em metadata.
 */
function promoteProbe(
  component: POSTerminalComponentProjection,
  probe: AgentProbe | null,
): TerminalHealthRow {
  const row = {
    key: component.key,
    label: component.label,
    status: component.status,
    message: component.message,
  };
  if (probe === null || probe.ok === null) return row;
  const promotable
    = (component.key === "printer" && ["ready", "absent", "deferred"].includes(component.status))
      || (component.key === "cash_drawer" && component.status === "deferred");
  if (!promotable) return row;
  if (probe.ok) {
    return { ...row, status: "ready", message: probe.message || "agente respondendo" };
  }
  return { ...row, status: "error", message: "sem caminho até a estação (agente offline)" };
}

/**
 * O badge geral segue as linhas JÁ promovidas — mesmo critério do servidor
 * (`TerminalRuntimeProfile.status`): erro > atenção > pronto; `absent` e
 * `deferred` não acendem nada. A linha fiscal fica de fora, como sempre ficou:
 * ela tem badge próprio no checkout.
 */
export function terminalOverallStatus(rows: TerminalHealthRow[]): "ready" | "warning" | "error" {
  const relevant = rows.filter((row) => row.key !== "fiscal");
  if (relevant.some((row) => row.status === "error")) return "error";
  if (relevant.some((row) => row.status === "warning")) return "warning";
  return "ready";
}

/** Por que a trava não está armada; uma causa, um gesto. Vocabulário do servidor (`report_drawer_lock_off`). */
export type DrawerLockOffCause = "never_measured" | "agent_outdated" | "agent_unreachable" | "sensor_mute";

/** O `drawer_lock` do `/health`: `unreadable`, sensor sem resposta; `unchanged`, aberturas sem mudança (DEV-2026-1493). */
export type AgentDrawerLock = { calibrated: boolean; unreadable?: boolean; unchanged?: number; unproven?: boolean; unprovenAt?: string };

/** Aberturas sem mudança no sensor até o PDV dizer que este balcão não informa. */
const ABERTURAS_ATE_DIZER_QUE_NAO_INFORMA = 2;

/**
 * O estado da trava neste balcão, decidido só com fatos que a tela já tem.
 *
 * - `not_applicable`: a gaveta abre com a chave (`can_kick: false`, declarado no
 *   terminal). É o ÚNICO caso em que não existe trava e ninguém precisa saber.
 * - `pending`: a sonda está no ar. Dura no máximo o timeout da sonda (3 s).
 * - `armed`: a estação mediu a gaveta; a venda não começa com ela aberta.
 * - `off`: qualquer outro caso, com a causa. Nunca calado (DEV-2026-1486).
 */
export type DrawerLockState =
  | { status: "not_applicable" | "pending"; cause: null }
  /** `unproven`: a última abertura pelo sistema ficou sem leitura do sensor (`/health`, agente novo);
   *  `unprovenAt`: quando, para a falha nova não se passar pela que a prova da tela já respondeu. */
  | { status: "armed"; cause: null; unproven?: boolean; unprovenAt?: string }
  | { status: "off"; cause: DrawerLockOffCause };

export function drawerLockState(
  probe: AgentProbe | null,
  canKick: boolean,
  expectedBuild = "",
): DrawerLockState {
  if (!canKick) return { status: "not_applicable", cause: null };
  if (probe === null || probe.ok === null) return { status: "pending", cause: null };
  if (probe.drawerLock?.calibrated === true)
    return probe.drawerLock.unproven === true
      ? { status: "armed", cause: null, unproven: true, ...(probe.drawerLock.unprovenAt ? { unprovenAt: probe.drawerLock.unprovenAt } : {}) }
      : { status: "armed", cause: null };
  // Quem não devolveu nem o carimbo não respondeu: a falha está no caminho.
  if (!probe.drawerLock && !probe.build) return { status: "off", cause: "agent_unreachable" };
  // Respondeu sem dizer da trava, ou com carimbo diferente do que o servidor
  // entrega: o agente é antigo, e o gesto é atualizá-lo (o antigo nem tem a
  // medição pela tela, e o toque em Ligar a trava só daria erro).
  if (!probe.drawerLock || (expectedBuild && probe.build && probe.build !== expectedBuild))
    return { status: "off", cause: "agent_outdated" };
  // O agente tentou medir sozinho e o sensor não ajudou: decisão de hardware.
  const lock = probe.drawerLock;
  if (lock.unreadable || (lock.unchanged ?? 0) >= ABERTURAS_ATE_DIZER_QUE_NAO_INFORMA)
    return { status: "off", cause: "sensor_mute" };
  return { status: "off", cause: "never_measured" };
}

/**
 * A página do agente deste terminal no Admin (instalar, baixar, comandos).
 * Só para quem entra no Admin (`danfe_screen_allowed` = staff): ao resto, vazio.
 */
export function agentAdminHref(adminOrigin: string, terminalRef: string, isStaff: boolean): string {
  const origin = adminOrigin.replace(/\/$/, "");
  if (!origin || !terminalRef || !isStaff) return "";
  return `${origin}/admin/pos/terminal/${encodeURIComponent(terminalRef)}/agent/`;
}

export interface DrawerLockAlertExits {
  /** Este balcão abre a gaveta por software? (`can_kick`) */
  canKick: boolean;
  /** O build do agente que o servidor entrega (`agent_build`). Vazio = não sei. */
  expectedBuild?: string;
  /** Onde baixar o agente novo (Admin do terminal). Vazio = quem está aqui não alcança o Admin. */
  updateHref?: string;
  /** Ligar a trava: a medição guiada (`useDrawerCalibration.start`). */
  onArm: () => void;
  /** Perguntar ao agente de novo (`useAgentHealth.check`). */
  onRecheck: () => void;
}

/**
 * O aviso da trava DESLIGADA, no cabeçalho da venda, enquanto ela estiver assim.
 *
 * ⚠️ Antes só o card de saúde do Terminal sabia, e lá ninguém olha na hora de
 * vender: o dono fez duas vendas com a gaveta aberta e o PDV não disse nada
 * (DEV-2026-1483). Depois o aviso calava com agente antigo ou sem resposta, que
 * era justamente o balcão real (DEV-2026-1486). Trava desligada nunca é
 * silenciosa: uma linha com o porquê e o gesto que resolve. Só a gaveta de
 * chave, declarada no terminal, não tem aviso, porque ali não existe trava.
 */
export function drawerLockAlert(
  probe: AgentProbe | null,
  exits: DrawerLockAlertExits,
): OperatorScreenAlert | null {
  const state = drawerLockState(probe, exits.canKick, exits.expectedBuild);
  if (state.status !== "off") return null;
  const base = { id: "drawer-lock-off", color: "warning" as const, icon: "i-lucide-lock-open" };
  if (state.cause === "agent_outdated") {
    const href = exits.updateHref || "";
    if (!href) {
      return {
        ...base,
        title: "A trava da gaveta está desligada: o agente deste balcão está desatualizado.",
        description: "A venda começa mesmo com a gaveta aberta. Chame o gerente para atualizar o agente pelo Admin.",
        noAction: screenNoAction("só o gerente atualiza o agente, pelo Admin"),
      };
    }
    return {
      ...base,
      title: "A trava da gaveta está desligada: o agente deste balcão está desatualizado.",
      description: "A venda começa mesmo com a gaveta aberta. Baixe e instale o agente novo; depois toque em Ligar a trava.",
      action: { label: "Atualizar o agente", onSelect: () => { window.open(href, "_blank", "noopener"); } },
      secondaryAction: { label: "Conferir de novo", onSelect: () => exits.onRecheck() },
    };
  }
  if (state.cause === "agent_unreachable") {
    return {
      ...base,
      title: "A trava da gaveta está desligada: o agente deste balcão não respondeu.",
      description: "A venda começa mesmo com a gaveta aberta. Confira se o computador do balcão está ligado e toque em Conferir de novo.",
      action: { label: "Conferir de novo", onSelect: () => exits.onRecheck() },
    };
  }
  if (state.cause === "sensor_mute") {
    return {
      ...base,
      title: "Este balcão não informa se a gaveta está aberta.",
      description:
        "A impressora não diz se a gaveta abriu, então a venda começa mesmo com ela aberta. Avise o gerente: o conserto é no equipamento do balcão. Depois, toque em Medir de novo.",
      action: { label: "Medir de novo", onSelect: () => exits.onArm() },
    };
  }
  return {
    ...base,
    title: "A trava da gaveta está desligada neste balcão.",
    description:
      "A venda começa mesmo com a gaveta aberta. A trava se liga sozinha depois de duas aberturas pelo sistema; para ligar agora, feche a gaveta e toque em Ligar a trava.",
    action: { label: "Ligar a trava", onSelect: () => exits.onArm() },
  };
}

/** Por que a trava ARMADA não age (DEV-2026-1526): leitura sem resposta, ou o sensor não viu a abertura pelo sistema. */
export type DrawerBlindCause = "no_answer" | "pulse_unseen";

export interface DrawerBlindAlertExits {
  onRecheck: () => void;
  /** Abrir a gaveta pelo sistema para o sensor provar que lê. */
  onTest: () => void;
}

/** O aviso da trava armada que não está agindo, no cabeçalho, até a prova voltar. */
export function drawerBlindAlert(cause: DrawerBlindCause | null, exits: DrawerBlindAlertExits): OperatorScreenAlert | null {
  if (!cause) return null;
  const base = { id: "drawer-blind", color: "warning" as const, icon: "i-lucide-lock-open" };
  if (cause === "pulse_unseen") {
    return {
      ...base,
      title: "A trava da gaveta não é confiável: o sensor não viu a gaveta abrir.",
      description:
        "A venda começa mesmo com a gaveta aberta. Feche a gaveta antes de cada venda e avise o gerente. Para conferir o sensor, toque em Testar a gaveta.",
      action: { label: "Testar a gaveta", onSelect: () => exits.onTest() },
    };
  }
  return {
    ...base,
    title: "A trava da gaveta não está agindo: o sensor não respondeu.",
    description:
      "A venda começa mesmo com a gaveta aberta. Confira o cabo da gaveta na impressora e toque em Conferir de novo.",
    action: { label: "Conferir de novo", onSelect: () => exits.onRecheck() },
  };
}
