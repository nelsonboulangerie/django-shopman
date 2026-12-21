// O estado da tela, um só na suíte (WP-FASE2-UX-OPERADOR, A13 e peça K7), e o aviso da
// tela no cabeçalho (A12, K6).
//
// Uma redação por estado: quem monta a tela diz O QUE carrega ("a fila", "os lotes do
// período") e a peça escreve a frase inteira, igual em todo app. O tom é o do dono
// (09/10/2026): erro "Não foi possível carregar a fila"; vazio dito pela tela, no
// presente e sobre a pessoa ("Nenhum pedido precisa de você agora."). Antes havia o
// `BiPageState` no B.I., `NuxtAlert` solto em outras telas, faixas à mão no Marketing e
// no Compras, e o carregando ora `naked`, ora não.
//
// Funções puras: o componente só desenha o que elas decidem.

export type OperatorScreenStateKind = "loading" | "empty" | "error" | "offline" | "forbidden";

export interface OperatorScreenStateCopy {
  title: string;
  description: string;
}

/**
 * A frase de cada estado. `what` é o que a tela mostra, com artigo ("a fila", "os lotes
 * do período"); `since` é a hora da última leitura que está na tela ("10:42").
 */
export function screenStateCopy(
  kind: OperatorScreenStateKind,
  options: { what?: string; since?: string } = {},
): OperatorScreenStateCopy {
  const what = options.what?.trim() || "";
  switch (kind) {
    case "loading":
      return { title: what ? `Carregando ${what}` : "Carregando", description: "" };
    case "empty":
      return { title: "Nada para mostrar agora.", description: "" };
    case "error":
      return {
        title: what ? `Não foi possível carregar ${what}` : "Não foi possível carregar esta tela",
        description: "",
      };
    case "forbidden":
      // Sem "Tentar de novo": nem repetir nem entrar de novo concede a permissão.
      return {
        title: what ? `Sua conta não abre ${what}` : "Sua conta não abre esta tela",
        description: "Peça o acesso a um gerente.",
      };
    case "offline":
      return {
        title: "Sem conexão.",
        description: options.since
          ? `O que está na tela é de ${options.since}.`
          : "O que está na tela pode estar desatualizado.",
      };
  }
}

/** O rótulo do botão de recuperar o erro, o mesmo em todo app. */
export const SCREEN_STATE_RETRY_LABEL = "Tentar de novo";

/**
 * Uma saída do aviso: o rótulo e o caminho. Um dos dois caminhos é obrigatório
 * (`to` ou `onSelect`); rótulo sozinho é botão inerte. A saída que espera o
 * servidor liga `loading` e `disabled` ao pendente: o clique nunca fica mudo.
 */
type OperatorScreenExitPending = { loading?: boolean; disabled?: boolean; };
export type OperatorScreenExit =
  | ({ label: string; to: string; onSelect?: (event: Event) => void; } & OperatorScreenExitPending)
  | ({ label: string; to?: string; onSelect: (event: Event) => void; } & OperatorScreenExitPending);

/**
 * A declaração de um aviso que não tem gesto possível. Começa com "sem gesto:" para a
 * revisão ler o motivo, e recusa a frase vazia: "não há gesto" não é motivo. É dado da
 * revisão, nunca texto de tela: o que a pessoa lê (e o que ela faz) mora no título e na
 * descrição do aviso.
 */
declare const noActionReason: unique symbol;
type OperatorScreenNoActionText = `sem gesto: ${string}`;

/**
 * A declaração de um aviso sem gesto. O tipo é nominal: um literal solto não
 * satisfaz, então a frase passa pela fábrica, que recusa o motivo vazio.
 */
export type OperatorScreenNoAction = OperatorScreenNoActionText & {
  readonly [noActionReason]: true;
};

/** Cria a declaração de um aviso sem gesto; lança se o motivo está em branco. */
export function screenNoAction(reason: string): OperatorScreenNoAction {
  const text = reason.trim();
  if (!text) throw new Error("o aviso sem gesto precisa do motivo");
  return `sem gesto: ${text}` as OperatorScreenNoAction;
}

/** A saída desenha? Rótulo e destino não podem ser vazios (nem só espaços). */
export function screenExitUsable(exit: OperatorScreenExit): boolean {
  if (!exit.label.trim()) return false;
  if (exit.to !== undefined && !exit.to.trim()) return false;
  return Boolean(exit.to?.trim() || exit.onSelect);
}

/** A dispensa do cabeçalho vale por 15 min; passada a janela, o aviso volta. */
export const SCREEN_ALERT_DISMISS_MS = 15 * 60_000;

/** O aviso fechado em `dismissedAt` ainda está dispensado em `now`? */
export function screenAlertDismissed(dismissedAt: number | undefined, now: number): boolean {
  if (typeof dismissedAt !== "number") return false;
  const elapsed = now - dismissedAt;
  // Relógio corrigido para trás não estende a dispensa: ela vale só 15 min para frente.
  return elapsed >= 0 && elapsed < SCREEN_ALERT_DISMISS_MS;
}

/**
 * A chave do aviso: id, título e descrição. Trocar a causa no mesmo id não fica
 * escondida pela dispensa antiga, e a concatenação de campos não colide.
 */
export function screenAlertKey(alert: {
  id?: string;
  title: string;
  description?: string;
}): string {
  return JSON.stringify([alert.id ?? "", alert.title, alert.description ?? ""]);
}

interface OperatorScreenAlertBase {
  /** Identidade estável (para o Vue não remontar o aviso). Padrão: o título. */
  id?: string;
  title: string;
  description?: string;
  icon?: string;
}

/** Aviso com saída: o gesto que resolve, na cor do aviso. */
interface OperatorScreenAlertActed extends OperatorScreenAlertBase {
  /** O conjunto mínimo do aviso: `info`, `success`, `warning`, `error`. */
  color: "info" | "success" | "warning" | "error";
  /** A saída do aviso, na cor dele (exceção declarada do conjunto mínimo). */
  action: OperatorScreenExit;
  /** A segunda saída, em contorno na mesma cor (só junto da principal). */
  secondaryAction?: OperatorScreenExit;
  noAction?: never;
}

/**
 * Aviso de atenção sem gesto: declara por que não há saída. A declaração fica no código;
 * a descrição diz à pessoa o que fazer enquanto a causa dura.
 */
interface OperatorScreenAlertNoAction extends OperatorScreenAlertBase {
  color: "warning" | "error";
  action?: never;
  secondaryAction?: never;
  noAction: OperatorScreenNoAction;
}

/** Aviso informativo: a ação é opcional. */
interface OperatorScreenAlertQuiet extends OperatorScreenAlertBase {
  color: "info" | "success";
  action?: OperatorScreenExit;
  secondaryAction?: OperatorScreenExit;
  noAction?: never;
}

/**
 * Um aviso da tela (`alerts` do `OperatorPageHeader`). `warning`/`error` exigem
 * `action` ou `noAction`; os dois não convivem; `secondaryAction` só vem com `action`.
 */
export type OperatorScreenAlert =
  | OperatorScreenAlertActed
  | OperatorScreenAlertNoAction
  | OperatorScreenAlertQuiet;

/** Quantos avisos aparecem inteiros; o resto fica em "e mais N". */
export const SCREEN_ALERTS_VISIBLE = 1;

/** "e mais 1 aviso", "e mais 3 avisos". */
export function moreAlertsLabel(hidden: number): string {
  return hidden === 1 ? "e mais 1 aviso" : `e mais ${hidden} avisos`;
}

/** O ícone do aviso pela cor, quando a tela não escolhe um. */
export function screenAlertIcon(color: OperatorScreenAlert["color"]): string {
  switch (color) {
    case "error":
      return "i-lucide-circle-alert";
    case "warning":
      return "i-lucide-triangle-alert";
    case "success":
      return "i-lucide-circle-check";
    default:
      return "i-lucide-info";
  }
}
