// Presentation — cash drawer shaping (spec §2.6, blind count).
//
// Pure transforms for the POS cash panel: the movement-kind labels, the
// opened-at formatting, and the terminal-occupied gate. The shift's full
// reconciliation report (expected vs counted, variance) lives in the backoffice
// (Unfold), NOT here — the POS never reveals the expected drawer, so the
// operator counts blind and the system computes the variance server-side.

import type {
  POSCashManagementCapability,
  POSCashRuntimeProjection,
  POSChangeDenomination,
  POSChangeRequestProjection,
  POSOfflineReviewSaleProjection,
} from "~/types/pos";
import type { PaperSays } from "~/presentation/saleResult";
import { formatBRL } from "~/utils/posIntent";
import { formatClock, formatDateClock } from "../../../operator-kit/app/presentation/clock";

// A hora do turno é a do BALCÃO, não a do dispositivo: um celular em outro fuso
// lia outra abertura (beta 05/11, PDV2-24). A mesma régua da leitura X/Z.
const STORE_TIME_ZONE = "America/Sao_Paulo";

/**
 * O rótulo que o operador lê. O REF continua `sangria`/`suprimento` — é o
 * identificador do domínio, viaja na API e está no banco.
 *
 * "Sangria" é vocabulário de PDV brasileiro: quem trabalha em varejo sabe, quem
 * lê a ficha dias depois não. Entrada/Saída não precisa ser aprendido, e a
 * conferência do caixa é feita justamente por quem não estava no balcão.
 */
const MOVEMENT_LABELS: Record<string, string> = {
  sangria: "Saída de caixa",
  suprimento: "Entrada de caixa",
};

export function movementLabel(kind: string): string {
  return MOVEMENT_LABELS[kind] || kind;
}

/**
 * A confirmação do movimento aceito, com o valor: o registro passava calado, e a
 * única frase que o operador lia era o aviso do comprovante (beta 05/11, op:PDV-11
 * e PDV-10). O valor vem primeiro; o aviso do papel, se houver, vem depois.
 */
export function cashMovementDoneMessage(kind: string, amount: string): string {
  const q = amountToQ(amount);
  const value = q === null ? "O valor" : formatBRL(q);
  return kind === "sangria" ? `${value} saiu da gaveta.` : `${value} entrou na gaveta.`;
}

/**
 * O comprovante na impressora, no padrão do papel do PDV (`paperSentNotice`): impresso
 * só com o papel confirmado; sem confirmação, o fato e o gesto. A segunda via se diz.
 */
export function cashReceiptSays(reprint = false): Pick<PaperSays, "printed" | "sent"> {
  return reprint
    ? { printed: "Segunda via do comprovante impressa.", sent: "Segunda via do comprovante enviada à impressora" }
    : { printed: "Comprovante impresso.", sent: "Comprovante enviado à impressora" };
}

/**
 * A confirmação do pedido de troco atendido, com o valor: o pedido sumir da lista
 * não confirmava nada a quem olhava para a gaveta (beta 05/11, PDV-10).
 */
export function changeServedMessage(amountQ: number | null | undefined): string {
  return typeof amountQ === "number" && amountQ > 0 ? `Troco de ${formatBRL(amountQ)} atendido.` : "Pedido de troco atendido.";
}

/**
 * Os motivos que viram botão, por tipo de movimento — vindos do SERVIDOR.
 *
 * O motivo é obrigatório na saída e quem cobra é o servidor. Exigir DIGITAÇÃO
 * no meio da fila é como se obriga o balcão a escrever "sangria" no campo e
 * seguir a vida: a exigência sobrevive e a informação morre. Com opções para
 * tocar, ele responde a única pergunta que a trilha precisa depois: **para onde
 * foi**.
 *
 * ⚠️ A ENTRADA vem com lista vazia, e isso é deliberado: "entrada de caixa" já
 * é a resposta inteira, e um campo com uma opção só ensina o balcão a preencher
 * qualquer coisa para passar.
 *
 * ⚠️ "Troco" NÃO é motivo de saída, e a ausência é deliberada — há teste que
 * trava, no servidor. Trocar uma nota não muda o dinheiro que existe na gaveta:
 * saem R$ 50, entram 5×R$ 10, o total é o mesmo. Lançar como saída derruba o
 * esperado por um dinheiro que nunca saiu, e o turno fecha com falta fantasma.
 * Quem precisa de troco PEDE troco, que é outro fluxo e é net zero.
 */
export function movementReasons(
  cashManagement: POSCashManagementCapability | null | undefined,
  kind: string,
): readonly string[] {
  return cashManagement?.movement_reasons?.[kind] || [];
}

/** Por que o fundo da abertura estava errado (prévia aprovada pelo dono em 28/12/2026). */
export const FLOAT_CORRECTION_REASONS = ["Digitei errado", "Contei errado", "Entrou mais troco"] as const;

/**
 * Se o movimento pode ser registrado.
 *
 * A tela reprova ANTES para o operador não convocar o gerente e só então
 * descobrir que faltava um campo. O servidor reprova de novo, e é lá que a
 * regra vale: contrato que só a superfície cobra não é contrato.
 *
 * O motivo é exigido só na SAÍDA. Na entrada não há o que perguntar.
 */
export function canRegisterMovement(kind: string, amount: string, reason: string): boolean {
  // Movimento de zero não move nada: o valor precisa ser legível E positivo.
  // Antes bastava "não vazio", e um "1,2,3" colado virava "0" no servidor.
  const amountQ = amountToQ(amount);
  if (!kind || amountQ === null || amountQ <= 0) return false;
  return kind === "sangria" ? Boolean(reason.trim()) : true;
}

/**
 * Abertura e fechamento exigem um valor EXPLÍCITO e legível — zero incluso.
 *
 * Zero é resposta de verdade nas duas pontas: abrir sem fundo de troco e
 * fechar uma gaveta esvaziada acontecem. O que não pode é campo vazio virar
 * "0" calado (era o defeito do fechar caixa): vazio não é contagem, é
 * pergunta sem resposta.
 */
export function canSubmitCashAmount(raw: string): boolean {
  return amountToQ(raw) !== null;
}

/**
 * A mensagem inline de valor ilegível — "" quando não há o que acusar.
 *
 * Vazio não acusa nada: o CTA desarmado já diz que falta responder, e gritar
 * antes de a pessoa digitar é validação que atrapalha. A mensagem só aparece
 * quando existe texto e ele não é um valor.
 */
export function amountInputError(raw: string): string {
  if (!String(raw ?? "").trim()) return "";
  return amountToQ(raw) === null ? "Valor ilegível. Use números, como 25,00." : "";
}

/**
 * Format the shift opening timestamp for the panel header (pt-BR, short). Falls
 * back to the raw string if it is not a parseable date, and to an em dash when
 * absent.
 */
export function formatOpenedAt(raw: string | null | undefined): string {
  // Sem hora, nada: a frase que a usa se escreve sem ela (copy sem travessão).
  if (!raw) return "";
  const date = new Date(raw);
  return Number.isNaN(date.getTime())
    ? raw
    : formatDateClock(date, { day: "2-digit", month: "2-digit" }, { timeZone: STORE_TIME_ZONE });
}

/**
 * Whether selling requires an open cash shift — the sale screen redirects to
 * the session lobby (`/session`) when there is none. Contract-driven via the
 * checkout capability (absent flag = required, the safe default).
 */
export function requiresOpenShiftForSale(
  cashManagement: POSCashManagementCapability | null | undefined,
): boolean {
  return cashManagement?.requires_open_shift_for_sale !== false;
}

// ── A volta depois de abrir o caixa ────────────────────────────────────────
//
// Sem caixa aberto, a venda manda o operador para a antesala. Ele tinha vindo
// fazer alguma coisa ("Nova encomenda" = `/?new=order`, "Refazer" =
// `/?redo=<ref>`): a ida leva esse destino em `?next=` e, aberto o caixa, a
// antesala volta para ele, não para a venda vazia.

/** Para onde a antesala volta quando não há destino guardado: a venda. */
export const SALE_HOME = "/";

/**
 * A ida para a antesala sem turno: `open=1` cai direto no diálogo de abertura,
 * e `next` guarda o destino original (caminho + query) quando ele não é a
 * própria venda vazia.
 */
export function openShiftGate(fullPath: string): { path: string; query: Record<string, string> } {
  const query: Record<string, string> = { open: "1" };
  const next = cashOpenReturnTarget(fullPath);
  if (next !== SALE_HOME) query.next = next;
  return { path: "/session", query };
}

/**
 * O destino da volta depois de abrir o caixa, lido de `?next=`. Só vale caminho
 * INTERNO do PDV: começa com uma barra só, sem esquema nem host, sem barra
 * invertida nem quebra de linha. Qualquer outra coisa (`https://x`, `//x`,
 * `/\x`) cai na venda, para o parâmetro não virar um redirecionamento aberto.
 */
export function cashOpenReturnTarget(raw: unknown): string {
  const value = Array.isArray(raw) ? raw[0] : raw;
  if (typeof value !== "string") return SALE_HOME;
  const target = value.trim();
  if (!target.startsWith("/") || target.startsWith("//")) return SALE_HOME;
  if (/[\\\s]/.test(target)) return SALE_HOME;
  const base = "http://pdv.invalid";
  let resolved: URL;
  try {
    resolved = new URL(target, base);
  } catch {
    return SALE_HOME;
  }
  if (resolved.origin !== base) return SALE_HOME;
  // Voltar para a própria antesala seria andar em círculo.
  if (resolved.pathname === "/session" || resolved.pathname.startsWith("/session/")) return SALE_HOME;
  return target;
}

// ── Pedido de troco ────────────────────────────────────────────────────────
//
// Quando falta troco, o operador saía do balcão com dinheiro até o cofre: parte
// do trajeto tem câmera, parte não, e a falta só apareceria no fechamento. Aqui
// ele PEDE, alguém traz, e a troca acontece no balcão entre duas pessoas.
//
// ⚠️ Trocar dinheiro é NET ZERO — saem R$ 50, entram 5×R$ 10. Nada nesta seção
// fala de valor esperado, movimento ou fechamento, e não pode passar a falar:
// somar um pedido ao caixa inventaria uma diferença que não existe.

/**
 * As cédulas e moedas que o balcão pode pedir — vindas do SERVIDOR.
 *
 * Repetir os números aqui seria assinar uma divergência para o dia em que uma
 * moeda saísse de circulação: o pedido passaria a falar de um dinheiro que não
 * existe, e ninguém descobriria pela tela.
 */
export function changeDenominations(
  cashManagement: POSCashManagementCapability | null | undefined,
): readonly POSChangeDenomination[] {
  return cashManagement?.change_denominations || [];
}

/**
 * O valor é sempre exigido, e é EXATO.
 *
 * Antes havia um pedido "aproximado" ao lado de "moedas" e "notas pequenas":
 * quem ia buscar o troco lia "moedas", tinha de adivinhar quanto, e voltava com
 * o que achou. Um número pedido de verdade é o que faz a viagem valer.
 *
 * As denominações NÃO são exigidas: "me traz R$ 100" é um pedido completo, e
 * travar a fila por um refino que o gerente resolve com o que tem no cofre
 * seria trocar a fila por nada.
 */
export function canRequestChange(amount: string): boolean {
  return Boolean(amount.trim()) && parseAmountToQ(amount) > 0;
}

/** "120,50" / "120.50" / "120" → centavos. Ilegível vira 0, e o CTA não arma. */
export function parseAmountToQ(raw: string): number {
  return amountToQ(raw) ?? 0;
}

/**
 * "120,50" / "120.50" / "120" → centavos; `null` quando NÃO é um valor.
 *
 * O `null` existe porque "0" e "ilegível" são respostas diferentes: no
 * fechamento, zero é uma contagem (gaveta esvaziada) e ilegível é falta de
 * resposta. `parseAmountToQ` esmaga os dois em 0 — serve ao pedido de troco,
 * que só aceita valor positivo, e não serve à contagem.
 */
export function amountToQ(raw: string): number | null {
  let limpo = String(raw ?? "").trim().replace(/\s/g, "").replace(/^R\$/i, "");
  // Com vírgula, ela é o decimal e o ponto é milhar ("5.000,00", como a própria
  // tela escreve o valor de volta). Sem vírgula, o ponto segue sendo o decimal.
  // Mesma regra do servidor (`parse_money_to_q`).
  if (limpo.includes(",")) {
    if (!/^\d{1,3}(\.\d{3})*,\d{0,2}$|^\d+,\d{0,2}$/.test(limpo)) return null;
    limpo = limpo.replace(/\./g, "").replace(",", ".").replace(/\.$/, "");
  }
  if (!/^\d+(\.\d{1,2})?$/.test(limpo)) return null;
  return Math.round(Number(limpo) * 100);
}

/**
 * O valor digitado, por extenso em reais, para o operador conferir ANTES de
 * registrar: "5000" vira "R$ 5.000,00". O campo é texto livre (5000 é cinco mil,
 * a mesma leitura do teclado do pagamento), e sem o eco um R$ 50,00 digitado sem
 * vírgula passava como R$ 5.000,00 até o comprovante (beta 05/11, PDV-01).
 * "" quando não há valor legível: o erro do campo já fala nesse caso.
 */
export function amountEcho(raw: string): string {
  const q = amountToQ(raw);
  return q === null || q <= 0 ? "" : formatBRL(q);
}

/** Centavos → o texto que um campo de valor aceita de volta: 12050 → "120,50". */
export function formatAmountInput(q: number): string {
  return (Math.max(0, Math.round(q)) / 100).toFixed(2).replace(".", ",");
}

/**
 * Soma do contador de denominações: quantidade × cédula/moeda, em centavos.
 *
 * As chaves são o `q` da denominação; os valores, a quantidade digitada.
 * Quantidade ilegível ou vazia conta como zero — o contador é AJUDA para
 * quem conta nota por nota, nunca um segundo lugar onde a contagem trava.
 */
export function denominationCountTotalQ(counts: Record<number | string, string>): number {
  let total = 0;
  for (const [q, qty] of Object.entries(counts)) {
    const n = Number.parseInt(String(qty ?? "").trim(), 10);
    if (Number.isFinite(n) && n > 0) total += Number(q) * n;
  }
  return total;
}

/** Como a denominação se lê num resumo de uma linha: "R$ 20", "0,50". */
export function denominationLabel(
  cashManagement: POSCashManagementCapability | null | undefined,
  q: number,
): string {
  return changeDenominations(cashManagement).find((d) => d.q === q)?.label || String(q);
}

/**
 * A linha que o gerente lê antes de sair para buscar: quanto, e em quê.
 *
 * Sem denominação escolhida, o resumo é só o valor — e isso é um pedido
 * inteiro, não um pedido pela metade.
 */
export function changeRequestSummary(
  request: POSChangeRequestProjection,
  cashManagement?: POSCashManagementCapability | null,
): string {
  const valor = request.amount_display || "";
  // "em 2" não dizia 2 o quê (beta 05/11, PDV-24): a frase diz notas e moedas,
  // com o símbolo, como se pede no balcão.
  const known = changeDenominations(cashManagement);
  const notes: string[] = [];
  const coins: string[] = [];
  for (const q of request.denominations || []) {
    const denom = known.find((d) => d.q === q);
    const label = denom ? `R$ ${denom.label}` : formatBRL(q);
    (denom?.shape === "coin" ? coins : notes).push(label);
  }
  const groups = [
    notes.length ? `${notes.length > 1 ? "notas" : "nota"} de ${joinPt(notes)}` : "",
    coins.length ? `${coins.length > 1 ? "moedas" : "moeda"} de ${joinPt(coins)}` : "",
  ].filter(Boolean);
  if (!groups.length) return valor;
  const em = `em ${groups.join(" e ")}`;
  return valor ? `${valor} ${em}` : em;
}

/** "a", "a e b", "a, b e c". */
function joinPt(list: string[]): string {
  if (list.length <= 1) return list[0] || "";
  return `${list.slice(0, -1).join(", ")} e ${list[list.length - 1]}`;
}

/** Format the request timestamp for the pending list (pt-BR, hour and minute). */
export function formatRequestedAt(raw: string | null | undefined): string {
  if (!raw) return "";
  const date = new Date(raw);
  return Number.isNaN(date.getTime())
    ? raw
    : formatClock(date);
}

/** The lobby's single screen state — drives which card the antesala shows. */
export function sessionScreenState(
  runtime: POSCashRuntimeProjection,
  hasOpenShift: boolean,
): "open" | "closed" {
  // Havia um terceiro estado, `occupied`: a gaveta tinha turno de OUTRA pessoa e
  // quem chegava ficava preso sem vender. Ele morreu com a custódia da gaveta —
  // o turno do terminal é o turno de quem está nele, e o balcão se reveza sem
  // fechar nada. `runtime` fica na assinatura porque a antessala ainda deriva
  // dela o resto da tela.
  void runtime;
  return hasOpenShift ? "open" : "closed";
}

// ── Antesala: tudo é card ──────────────────────────────────────────────────
//
// A antesala respondia tudo de uma vez: formulários grandes abertos o turno
// inteiro, pendências em listas no meio das ações raras, e — com o caixa
// fechado — um formulário de abertura e dois cartões com botão dentro. Pedido
// do dono (25/09/2026): TODAS as opções são cards que abrem. A tela vira uma
// grade de atos com nome, ícone e uma linha dizendo o que vai acontecer; o
// formulário (ou a lista) só aparece quando o operador escolhe.
//
// As seções, de cima para baixo, na ordem em que o balcão pergunta:
//
//   Caixa             — abrir (fechado) ou continuar vendendo (aberto)
//   Precisa de você   — só existe com pendência; um card por natureza
//   Gaveta            — pedir troco, entrada/saída, abrir sem venda
//   Fim do expediente — fechar caixa → fechamento do dia → relatório
//
// "Fechar caixa" saiu da Gaveta para o Fim do expediente: é o primeiro passo
// do corredor da noite, não um ato de gaveta no meio do turno. As funções são
// puras para a página só desenhar.

/**
 * SE o bloco "Precisa de você" existe — nunca o número que ele mostra.
 *
 * ⚠️ Esta soma junta três naturezas com três donos e três urgências: devolução
 * em dinheiro (gaveta aberta, PIN de gerente), pedido de troco (alguém precisa
 * trazer cédulas ao balcão) e conta na casa (saldo que pode esperar a semana
 * inteira). Como crachá — "4 pendências" — ela decidia se o operador largava o
 * balcão sem dizer para quê. Cada card carrega o próprio número; aqui só
 * interessa se zero ou não.
 */
export function attentionCount(input: {
  pendingCashRefunds: readonly unknown[];
  pendingCardMachineRefunds?: readonly unknown[];
  pendingChangeRequests: readonly unknown[];
  accountBalances: readonly unknown[];
}): number {
  return input.pendingCashRefunds.length
    + (input.pendingCardMachineRefunds?.length ?? 0)
    + input.pendingChangeRequests.length
    + input.accountBalances.length;
}

/**
 * Um card da antesala. A `key` é a identidade do card E do que ele abre (o
 * diálogo `data-session-dialog`, ou a página): a página só faz o `switch`.
 * Movimento leva o tipo na chave e em `kind`: `movement:sangria`.
 */
export interface SessionTile {
  key: string;
  icon: string;
  label: string;
  description: string;
  disabled: boolean;
  /**
   * - `primary`: o próximo gesto óbvio da tela (abrir caixa, continuar
   *   vendendo, o passo seguinte do fim de dia) — card cheio;
   * - `attention`: pendência que pede gente;
   * - `destructive`: encerra algo — vermelho SÓ no ícone, nunca no card todo;
   * - `default`: o resto.
   */
  tone: "default" | "primary" | "attention" | "destructive";
  /** Só para movimento: o tipo pré-escolhido ao abrir o diálogo. */
  kind?: string;
  /** Selo curto no canto (quantidade de pendências, "Próximo passo", "Feito"). */
  badge?: string;
}

// O tile de movimento fala pelo TIPO. O rótulo continua o de `movementLabel`
// (Entrada/Saída de caixa), pela mesma razão de sempre: quem confere dias
// depois não precisa saber o que é sangria. A descrição diz o gesto e, na
// saída, avisa do PIN antes de o gerente ser chamado.
const MOVEMENT_TILES: Record<string, { icon: string; description: string }> = {
  sangria: { icon: "lucide:banknote-arrow-down", description: "Tirar dinheiro da gaveta · PIN do gerente" },
  suprimento: { icon: "lucide:banknote-arrow-up", description: "Colocar dinheiro na gaveta" },
};

/**
 * O card da seção "Caixa" com o caixa FECHADO: abrir. É o gesto óbvio de quem
 * chega, e por isso `primary` — a não ser que o fim de dia esteja em curso
 * (acabou de fechar e o fechamento do dia está pendente), quando o destaque
 * passa ao próximo passo do corredor.
 */
export function openShiftTile(input: {
  floatSuggestionDisplay: string;
  endOfDayInProgress: boolean;
}): SessionTile {
  return {
    key: "open_shift",
    icon: "lucide:wallet",
    label: "Abrir caixa",
    description: input.floatSuggestionDisplay
      ? `Conferir o fundo de troco (${input.floatSuggestionDisplay}) e vender`
      : "Informar o fundo de troco e vender",
    disabled: false,
    tone: input.endOfDayInProgress ? "default" : "primary",
  };
}

/**
 * Os cards de "Precisa de você" — um por natureza, cada um com o SEU número.
 * Natureza sem pendência não vira card: dado opcional faz a tela crescer.
 */
export function attentionTiles(input: {
  pendingCashRefunds: readonly unknown[];
  pendingCardMachineRefunds?: readonly unknown[];
  pendingChangeRequests: readonly unknown[];
  accountBalances: readonly unknown[];
}): SessionTile[] {
  const tiles: SessionTile[] = [];
  const refunds = input.pendingCashRefunds.length;
  if (refunds) {
    tiles.push({
      key: "attention:refunds",
      icon: "lucide:rotate-ccw",
      label: refunds === 1 ? "Devolução em dinheiro" : "Devoluções em dinheiro",
      description: "Entregar ao cliente · PIN do gerente",
      disabled: false,
      tone: "attention",
      badge: String(refunds),
    });
  }
  // Venda paga na maquininha cancelada ou devolvida, ou encomenda que ficou mais
  // barata: o estorno é feito NA maquininha, e registrado aqui. Nada sai da gaveta.
  const machine = input.pendingCardMachineRefunds?.length ?? 0;
  if (machine) {
    tiles.push({
      key: "attention:card_machine",
      icon: "lucide:credit-card",
      label: machine === 1 ? "Estorno na maquininha" : "Estornos na maquininha",
      description: "Estornar no cartão do cliente · PIN do gerente",
      disabled: false,
      tone: "attention",
      badge: String(machine),
    });
  }
  const change = input.pendingChangeRequests.length;
  if (change) {
    tiles.push({
      key: "attention:change",
      icon: "lucide:coins",
      label: change === 1 ? "Pedido de troco" : "Pedidos de troco",
      description: "Troco a caminho do balcão · atender quando chegar",
      disabled: false,
      tone: "attention",
      badge: String(change),
    });
  }
  const accounts = input.accountBalances.length;
  if (accounts) {
    tiles.push({
      key: "attention:accounts",
      icon: "lucide:book-user",
      label: "Contas na casa",
      description: accounts === 1 ? "Um cliente com saldo em aberto" : `${accounts} clientes com saldo em aberto`,
      disabled: false,
      tone: "attention",
      badge: String(accounts),
    });
  }
  return tiles;
}

/**
 * Os cards da seção "Gaveta", na ordem em que o balcão os usa: pedir troco,
 * os movimentos que a capability oferece e abrir a gaveta.
 *
 * ⚠️ Sem caminho de software a gaveta NÃO some: o card fica desabilitado e a
 * descrição diz por quê. Sumir calado fez o dono procurar um botão que nunca
 * ia aparecer, achando que o PDV estava quebrado.
 */
export function sessionActionTiles(input: {
  movementKinds: readonly string[];
  canOpenDrawer: boolean;
  drawerUnavailableReason: string;
}): SessionTile[] {
  const tiles: SessionTile[] = [
    {
      key: "request_change",
      icon: "lucide:coins",
      label: "Pedir troco",
      description: "O troco vem até o balcão",
      disabled: false,
      tone: "default",
    },
  ];
  for (const kind of input.movementKinds) {
    const tile = MOVEMENT_TILES[kind];
    tiles.push({
      key: `movement:${kind}`,
      kind,
      icon: tile?.icon || "lucide:banknote",
      label: movementLabel(kind),
      description: tile?.description || "",
      disabled: false,
      tone: "default",
    });
  }
  tiles.push({
    key: "open_drawer",
    icon: "lucide:archive",
    label: "Abrir gaveta",
    description: input.canOpenDrawer ? "Sem venda, com motivo registrado" : input.drawerUnavailableReason,
    disabled: !input.canOpenDrawer,
    tone: "default",
  });
  return tiles;
}

/**
 * Os cards de "Fim do expediente", na ordem do corredor da noite: fechar o
 * caixa (só com turno aberto), o fechamento do dia (quem a API deixou entrar —
 * `dayClosing` nulo = 401/403 na sondagem) e o relatório (quem AUDITA).
 *
 * O PRÓXIMO PASSO se destaca sozinho: fechado o caixa, com o dia por fechar, o
 * card do fechamento do dia vira `primary` com o selo "Próximo passo". Três
 * telas que não se falavam viravam três lembranças; agora são um corredor.
 */
export function endOfDayTiles(input: {
  shiftOpen?: boolean;
  /**
   * Quem opera fecha o caixa? A mesma régua do servidor (`can_close_day`). Sem ela,
   * o card fica, apagado e com o motivo: a Caixa contava a gaveta inteira e só no
   * último toque ouvia "Fechar o caixa é da gerência" (beta 07/11). Ausente = fecha.
   */
  canCloseShift?: boolean;
  justClosedShift?: boolean;
  canAuditCash: boolean;
  /**
   * Este dispositivo é um balcão (posto vinculado)? A leitura X/Z é da gaveta de
   * um balcão, e o relatório recusa fora dele: o card levava o Dono a "Este
   * dispositivo não é um balcão" (beta 05/11, PDV-21). Ausente = balcão.
   */
  atCounter?: boolean;
  dayClosing: { already_closed: boolean; today_display: string; existing_closing_display: string } | null;
}): SessionTile[] {
  const tiles: SessionTile[] = [];
  if (input.shiftOpen) {
    tiles.push({
      key: "close_shift",
      icon: "lucide:lock",
      label: "Fechar caixa",
      description: input.canCloseShift === false
        ? "Fechar o caixa é da gerência. Chame quem fecha o dia."
        : "Contagem cega · encerra o turno",
      disabled: input.canCloseShift === false,
      // Destrutivo no ÍCONE, não no card inteiro: é a ação que encerra, e a
      // tela precisa dizer isso sem pintar um quadrado de vermelho na frente
      // do operador o turno todo.
      tone: "destructive",
    });
  }
  if (input.dayClosing) {
    const done = input.dayClosing.already_closed;
    const nextStep = !done && !input.shiftOpen && !!input.justClosedShift;
    tiles.push({
      key: "day_closing",
      icon: done ? "lucide:circle-check" : "lucide:clipboard-check",
      label: done ? "Ver fechamento do dia" : "Fechamento do dia",
      description: done
        ? input.dayClosing.existing_closing_display
        : `${input.dayClosing.today_display} · contar as sobras do que a casa produz`,
      disabled: false,
      tone: nextStep ? "primary" : "default",
      badge: nextStep ? "Próximo passo" : done ? "Feito" : undefined,
    });
  }
  if (input.canAuditCash && input.atCounter !== false) {
    tiles.push({
      key: "cash_report",
      icon: "lucide:receipt-text",
      label: "Relatório de caixa",
      description: input.shiftOpen
        ? "Parcial do turno aberto, turnos fechados e o total do dia"
        : "Turnos fechados e o total do dia",
      disabled: false,
      tone: "default",
    });
  }
  return tiles;
}

/**
 * O aviso de balcão compartilhado na antesala do caixa.
 *
 * Vários dispositivos no mesmo terminal é postura decidida (D-007): dividem a
 * gaveta e o turno. Com um só, não há o que dizer (`""`). Com dois ou mais, a
 * tela diz quantos e, se a gaveta já está aberta, que o caixa já foi aberto, e
 * que o que se vende aqui entra no mesmo turno. Informação, nunca bloqueio: o
 * `terminal_occupied` saiu de propósito quando a custódia passou à gaveta.
 */
export function stationDevicesNotice(runtime: POSCashRuntimeProjection | null | undefined): string {
  const devices = runtime?.station_devices ?? 0;
  if (devices < 2) return "";
  const shared = `Há ${devices} dispositivos neste balcão, na mesma gaveta.`;
  return runtime?.has_open_shift
    ? `${shared} Caixa já aberto: o que for vendido aqui entra no mesmo turno.`
    : shared;
}

/**
 * Fechar o caixa encerra o turno da GAVETA, e a gaveta é de todos os
 * dispositivos do balcão: os outros param de vender até alguém abrir o caixa de
 * novo. O diálogo dizia só "O turno encerra aqui" (beta 05/11, PDV-20).
 * "" com um dispositivo só.
 */
export function closeShiftDevicesWarning(runtime: POSCashRuntimeProjection | null | undefined): string {
  const others = (runtime?.station_devices ?? 0) - 1;
  if (others < 1) return "";
  return others === 1
    ? "O outro dispositivo desta gaveta para de vender até alguém abrir o caixa de novo."
    : `Os outros ${others} dispositivos desta gaveta param de vender até alguém abrir o caixa de novo.`;
}

/**
 * A linha do turno no Fim do dia: o balcão, a hora em que ABRIU e quem abriu.
 *
 * Quem abriu é `opened_by_username`, não quem opera agora: "turno aberto às
 * 08:45 · por joyce" atribuía à joyce a abertura do admin (beta 05/11, PDV-19).
 */
export function shiftOpenedLine(input: {
  terminalLabel: string;
  openedAt: string | null | undefined;
  openedBy?: string | null;
}): string {
  if (!input.openedAt) return "";
  const at = new Date(input.openedAt);
  const time = Number.isNaN(at.getTime())
    ? ""
    : formatClock(at, STORE_TIME_ZONE);
  const opened = time ? `turno aberto às ${time}${input.openedBy ? ` por ${input.openedBy}` : ""}` : "";
  return [input.terminalLabel, opened].filter(Boolean).join(" · ");
}

/**
 * As cédulas e moedas do Real, para CONTAR A GAVETA (Fim do dia, v4 passo 1).
 *
 * Não é a lista do pedido de troco (`change_denominations`, que a casa configura
 * com o que se pede ao cofre e por isso não tem R$ 200 nem R$ 100): na gaveta pode
 * haver qualquer cédula, e uma que falte na lista vira dinheiro que não se conta.
 */
export const DRAWER_DENOMINATIONS: readonly POSChangeDenomination[] = [
  { q: 20000, label: "200", shape: "note" },
  { q: 10000, label: "100", shape: "note" },
  { q: 5000, label: "50", shape: "note" },
  { q: 2000, label: "20", shape: "note" },
  { q: 1000, label: "10", shape: "note" },
  { q: 500, label: "5", shape: "note" },
  { q: 200, label: "2", shape: "note" },
  { q: 100, label: "1", shape: "coin" },
  { q: 50, label: "0,50", shape: "coin" },
  { q: 25, label: "0,25", shape: "coin" },
  { q: 10, label: "0,10", shape: "coin" },
  { q: 5, label: "0,05", shape: "coin" },
];

/**
 * O aviso do fechamento quando há venda sem conexão "a conferir": cobrada por um
 * preço que o catálogo não explica. A venda entrou (o dinheiro está na gaveta);
 * o caixa só fecha com o gerente. Conta as VENDAS, não os itens.
 */
export function offlineReviewClosingNotice(sales: readonly POSOfflineReviewSaleProjection[]): string {
  const count = new Set(sales.map((sale) => sale.order_ref)).size;
  if (!count) return "";
  return count === 1
    ? "1 venda sem conexão a conferir"
    : `${count} vendas sem conexão a conferir`;
}

/**
 * Uma linha por item: o que foi cobrado, o que o catálogo pedia naquela hora e
 * quem cobrou. "Pão (PAO): cobrado R$ 0,01, catálogo R$ 12,00. Marina, 14:32."
 */
export function offlineReviewLine(sale: POSOfflineReviewSaleProjection): string {
  const item = sale.qty_display && sale.qty_display !== "1"
    ? `${sale.qty_display} × ${sale.name} (${sale.sku})`
    : `${sale.name} (${sale.sku})`;
  const catalog = sale.catalog_price_display
    ? `catálogo ${sale.catalog_price_display}`
    : "fora do catálogo";
  const who = [sale.operator, sale.captured_at_display].filter(Boolean).join(", ");
  return `${item}: cobrado ${sale.charged_price_display}, ${catalog}.${who ? ` ${who}.` : ""}`;
}

/**
 * O título do aviso do pendurado no fechamento (WP-E11): "1 pendência no caixa",
 * "3 pendências no caixa". O mesmo vocabulário da recusa do servidor.
 */
export function closePendenciesTitle(count: number): string {
  return count === 1 ? "1 pendência no caixa" : `${count} pendências no caixa`;
}

/**
 * O que quem fecha digita às cegas além do dinheiro (dono, 16/12/2026, #5257): o
 * total do relatório de cada maquininha e o Pix da venda mista (o que o balcão
 * conferiu com "Recebi o Pix"). O Pix pelo QR da venda já é confirmado pelo banco.
 * O esperado nunca chega à tela; quem confere é o dono, no Fim do dia.
 */
export interface NoncashCount {
  card: string[];
  pix: string;
}

export function emptyNoncashCount(): NoncashCount {
  return { card: [""], pix: "" };
}

/** O primeiro valor ilegível do cartão ou do Pix, como mensagem; "" quando tudo se lê. */
export function noncashCountError(count: NoncashCount): string {
  return [...count.card, count.pix].map(amountInputError).find(Boolean) ?? "";
}

/**
 * O corpo `noncash_count` do fechamento: só as maquininhas preenchidas, e o Pix
 * em branco vale zero, como o valor em branco do contador da gaveta.
 */
export function noncashCountBody(count: NoncashCount): { card: string[]; pix: string } {
  return {
    card: count.card.map((value) => String(value ?? "").trim()).filter(Boolean),
    pix: String(count.pix ?? "").trim() || "0",
  };
}
