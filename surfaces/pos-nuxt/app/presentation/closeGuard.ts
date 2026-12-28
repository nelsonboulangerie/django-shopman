/**
 * O aviso da trava contra cobrança duplicada — o que a faixa vermelha no topo
 * do PDV diz, e se ela aparece.
 *
 * A trava (`usePosSale`) grava um marcador no navegador ANTES de pedir o
 * fechamento ao servidor e o apaga quando a resposta prova que o pedido
 * nasceu. Enquanto ESTA aba espera essa resposta, o marcador existe e a venda
 * está correndo normalmente: isso não é aviso, é o botão ocupado do Validar. Antes
 * a faixa acendia em toda venda, durante o POST, com o título "Cobrança em
 * processamento ou interrompida" e um botão para liberar — alarme falso no
 * caminho feliz, e um convite a liberar a trava no meio da própria cobrança.
 *
 * Os estados em que a faixa tem algo verdadeiro a dizer são estes, e cada um
 * diz o que houve e o que fazer — nunca "processamento OU interrompida", que
 * obriga o operador a adivinhar qual das duas.
 */

import { orderUrl, ordersQueueUrl } from "./crossAppLinks";

export type CloseGuardSituation =
  /** Nada a avisar: sem marcador, ou a cobrança em voo é desta aba. */
  | "none"
  /** Outra aba deste navegador segura a trava agora: está cobrando. */
  | "other_tab_charging"
  /** Marcador "em andamento" sem ninguém segurando a trava: a aba que
   *  cobrava fechou ou recarregou antes da resposta. */
  | "interrupted"
  /** O servidor respondeu sem provar o pedido, ou a rede caiu no meio. */
  | "uncertain"
  /** A venda de Pix sozinho nasceu, mas o Pix não: nada foi cobrado. */
  | "charge_not_created"
  /** O servidor respondeu: a venda nasceu e o pagamento não ficou registrado. */
  | "order_created"
  /** O navegador não consegue gravar/ler a trava ou coordenar abas. */
  | "browser_unavailable";

export interface CloseGuardInput {
  /** Há trava ativa (marcador gravado ou falha do navegador). */
  blocked: boolean;
  /** A cobrança em voo pertence a ESTA aba (ela segura a trava agora). */
  inFlightHere: boolean;
  /** O marcador está em "pending" (cobrança iniciada, sem resposta gravada). */
  pending: boolean;
  /** Outra aba segura a trava neste instante. */
  heldElsewhere: boolean;
  /** Mensagem de falha do próprio navegador (storage/locks), se houver. */
  browserFailure: string;
  /** Base do Gestor (`runtimeConfig.public.ordersUrl`). Vazio = sem link. */
  ordersUrl?: string;
  /**
   * O fechamento sem resposta pode ser REENVIADO igual (o corpo e a chave estão
   * guardados): "Conferir agora" pergunta ao servidor pela mesma venda.
   */
  replayable?: boolean;
  /**
   * A venda de Pix sozinho que nasceu sem o Pix (`sale_charge_not_created`): o
   * servidor provou o pedido e provou que nada foi cobrado. Não é dúvida: é a
   * venda esperando o Pix, com duas saídas (gerar de novo, receber de outra forma).
   */
  chargeNotCreatedOrderRef?: string;
  /** O que não nasceu: o Pix da venda ou o link de pagamento da encomenda. */
  notCreatedArtifact?: NotCreatedArtifact;
  /**
   * O 409 com `order_created` (#5504): o servidor respondeu, com o pedido e a
   * frase do que fazer. Não é "sem resposta": é a venda criada sem o pagamento
   * registrado, e o aviso diz o pedido e a frase dele.
   */
  committedSale?: CommittedSale | null;
}

/** A recusa de uma venda que já existe, como o servidor a disse. */
export interface CommittedSale {
  orderRef: string;
  code: string;
  message: string;
  recovery: string;
  /**
   * O navegador não guardou o fato no marcador: recarregar a página o perde. O
   * aviso diz isto, para o operador anotar o pedido antes.
   */
  unsaved?: boolean;
}

/**
 * O único código de venda criada cuja resposta muda sozinha: a cobrança está em
 * consulta e o servidor manda consultar de novo. Os outros (contexto que falta,
 * registro que falhou, caixa fechado) devolvem a mesma recusa a cada reenvio, e
 * "Conferir agora" seria um botão que não leva a lugar nenhum.
 */
const COMMITTED_SALE_STILL_RESOLVING = new Set(["sale_payment_outcome_unknown"]);

export type NotCreatedArtifact = "pix" | "link";

/** As duas saídas do aviso, com o nome do que não nasceu (o link não se "recebe de outra forma"). */
export interface NotCreatedExits {
  icon: string;
  regenerate: string;
  regenerating: string;
  release: string;
  releasing: string;
}

const NOT_CREATED_EXITS: Record<NotCreatedArtifact, NotCreatedExits> = {
  pix: { icon: "i-lucide-qr-code", regenerate: "Gerar o Pix de novo", regenerating: "Gerando o Pix…",
    release: "Receber de outra forma", releasing: "Desfazendo a venda…" },
  link: { icon: "i-lucide-link", regenerate: "Gerar o link de novo", regenerating: "Gerando o link…",
    release: "Cancelar encomenda", releasing: "Cancelando a encomenda…" },
};

/** Um destino em OUTRO app — o `href` já pronto e o que o botão diz. */
export interface CloseGuardLink {
  href: string;
  label: string;
}

export interface CloseGuardNotice {
  situation: Exclude<CloseGuardSituation, "none">;
  title: string;
  body: string;
  /** Liberar só faz sentido quando ninguém está cobrando agora. */
  canRelease: boolean;
  /**
   * "Conferir agora": reenvia o MESMO fechamento com a MESMA chave. O servidor
   * devolve o pedido se ele nasceu, ou fecha agora se não nasceu; nunca cobra duas
   * vezes. É a primeira saída do aviso; a conferência manual fica para quando
   * nem assim o resultado aparece.
   */
  canRecheck: boolean;
  /**
   * "Receber de outra forma": a venda cujo Pix não nasceu sai (nada foi cobrado)
   * e o carrinho segue na tela para fechar em dinheiro ou cartão.
   */
  canPayAnotherWay?: boolean;
  /** Os rótulos das duas saídas da venda cuja cobrança não nasceu. */
  exits?: NotCreatedExits;
  /** A venda que o aviso nomeia, quando o servidor a provou. */
  orderRef?: string;
  /**
   * A saída para o Gestor, quando conferir lá é o próximo passo.
   *
   * O texto dizia "confira em Últimas vendas ou no Gestor" e não levava a lugar
   * nenhum — menção, não ação, com o `ordersUrl` já no `runtimeConfig`. Aqui não
   * há `order_ref` em mão (o que está em dúvida é justamente se o pedido
   * nasceu), então o destino é a FILA do Gestor, e o rótulo promete a fila. Na
   * venda criada (`order_created`) o servidor deu o pedido, e o link vai a ele.
   */
  link?: CloseGuardLink;
}

export function closeGuardSituation(input: CloseGuardInput): CloseGuardSituation {
  if (!input.blocked || input.inFlightHere) return "none";
  if (input.heldElsewhere) return "other_tab_charging";
  if (input.browserFailure) return "browser_unavailable";
  if (input.pending) return "interrupted";
  if (input.chargeNotCreatedOrderRef) return "charge_not_created";
  if (input.committedSale?.orderRef) return "order_created";
  return "uncertain";
}

export function closeGuardNotice(input: CloseGuardInput): CloseGuardNotice | null {
  const situation = closeGuardSituation(input);
  const queue = ordersQueueUrl(input.ordersUrl || "");
  const ordersLink: CloseGuardLink | undefined = queue
    ? { href: queue, label: "Procurar o pedido no Gestor" }
    : undefined;
  switch (situation) {
    case "none":
      return null;
    case "other_tab_charging":
      return {
        situation,
        title: "Outra aba deste PDV está validando uma venda",
        body: "Aguarde o resultado naquela aba. Esta aba volta a cobrar sozinha quando aquela venda terminar.",
        canRelease: false,
        canRecheck: false,
      };
    case "interrupted":
      return {
        situation,
        title: "A última venda foi interrompida antes da resposta",
        body: input.replayable
          ? "A página fechou ou recarregou enquanto a venda era validada. Conferir agora pergunta por esta mesma venda, sem cobrar de novo."
          : "A página fechou ou recarregou enquanto a venda era validada, e não sabemos se o pedido e o pagamento foram criados. Confira antes de cobrar de novo.",
        canRelease: true,
        canRecheck: Boolean(input.replayable),
        link: ordersLink,
      };
    case "uncertain":
      return {
        situation,
        title: "Resultado da cobrança não confirmado",
        body: input.replayable
          ? "A venda ficou sem resposta. Conferir agora pergunta por esta mesma venda, sem cobrar de novo."
          : "Antes de cobrar novamente, confira se o pedido e o pagamento foram criados. Este bloqueio permanece mesmo se a página for recarregada.",
        canRelease: true,
        canRecheck: Boolean(input.replayable),
        link: ordersLink,
      };
    case "charge_not_created":
      return {
        situation,
        ...(input.notCreatedArtifact === "link"
          ? {
              title: "O link de pagamento não foi gerado",
              body: `A encomenda ${input.chargeNotCreatedOrderRef} está registrada e nada foi cobrado. Gere o link de novo ou cancele a encomenda.`,
            }
          : {
              title: "O Pix não foi gerado",
              body: `A venda ${input.chargeNotCreatedOrderRef} está registrada e nada foi cobrado. Gere o Pix de novo ou receba de outra forma.`,
            }),
        exits: NOT_CREATED_EXITS[input.notCreatedArtifact || "pix"],
        canRelease: false,
        canRecheck: Boolean(input.replayable),
        canPayAnotherWay: true,
        orderRef: input.chargeNotCreatedOrderRef,
      };
    case "order_created": {
      const sale = input.committedSale!;
      const href = orderUrl(input.ordersUrl || "", sale.orderRef);
      return {
        situation,
        title: sale.code === "sale_cancelled_uncharged"
          ? `Venda ${sale.orderRef} cancelada`
          : `Venda ${sale.orderRef} criada sem o pagamento registrado`,
        body: [
          [sale.message, sale.recovery].filter(Boolean).join(" ")
            || "O pagamento desta venda ainda precisa ser conferido. Não refaça a venda: confira o pedido no Gestor.",
          sale.unsaved ? `Este navegador não guardou este aviso: anote o pedido ${sale.orderRef} antes de recarregar a página.` : "",
        ].filter(Boolean).join(" "),
        canRelease: true,
        canRecheck: Boolean(input.replayable) && COMMITTED_SALE_STILL_RESOLVING.has(sale.code),
        orderRef: sale.orderRef,
        link: href ? { href, label: "Abrir o pedido no Gestor" } : undefined,
      };
    }
    case "browser_unavailable":
      return {
        situation,
        title: "Cobrança bloqueada neste navegador",
        body: input.browserFailure,
        canRelease: true,
        canRecheck: false,
      };
  }
}
