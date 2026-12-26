import type { ComputedRef } from "vue";
import type { AgentDrawerLock } from "~/presentation/terminalHealth";
import { toast } from "vue-sonner";

import type { POSCashDrawerProjection, POSDeviceAgentProjection, POSProjection } from "~/types/pos";
import {
  callLocalDeviceAgent,
  localDeviceAgentErrorMessage,
  printWithLocalDeviceAgent,
} from "../../../operator-kit/app/utils/localDeviceAgent";
/**
 * O caminho físico que abre a gaveta de dinheiro.
 *
 * A gaveta não tem cabo próprio: ela pendura no RJ11 da impressora e abre
 * quando a impressora recebe `ESC p m t1 t2`. O navegador não fala ESC/POS e
 * não pode reivindicar a interface USB (o driver do sistema já é dono dela — é
 * assim que a impressão do recibo funciona). Então quem manda os cinco bytes é
 * um agente local, e quem alcança esse agente é ESTA página: ele vive na
 * loopback do balcão, longe do servidor.
 *
 * **Um caminho para os quatro momentos** — venda em dinheiro, sangria,
 * suprimento e abrir sem venda. Se algum ficasse de fora, o operador voltaria à
 * chave física e o controle de caixa se perderia junto.
 *
 * O que este composable NÃO faz é decidir *quem pode* abrir. Isso é da política
 * de caixa (retirada exige PIN em qualquer valor), que mora no servidor.
 */

/** Loopback responde em microssegundos; 3s só existe para agente pendurado. */
const AGENT_TIMEOUT_MS = 3000;
/**
 * A leitura da gaveta acontece no toque que INICIA a venda. Se o agente pendurar,
 * o balcão não pode esperar 3s por cliente: 1s e a resposta vira "não sei", que
 * é o modo de falha desejado (sem controle, nunca fila parada).
 */
const DRAWER_READ_TIMEOUT_MS = 1000;
/**
 * A medição pergunta os quatro status da impressora; no Windows cada pergunta
 * sem resposta espera o spooler e depois o USB (2 s cada). 20 s cobre o pior caso.
 */
const CALIBRATE_TIMEOUT_MS = 20_000;

/** O que aconteceu com o papel. `skipped` = este balcão não tem impressora. */
/**
 * ``printed`` é "o agente entregou à impressora"; ``confirmed`` diz se a
 * impressora confirmou o papel. Sem confirmação, ``detail`` diz por quê.
 * ``jobId`` é o trabalho na fila do agente, para cruzar o log dele com o livro.
 */
export type PrintOutcome = { status: "printed" | "failed" | "skipped"; detail: string; confirmed?: boolean; jobId?: string };

/**
 * A gaveta está aberta AGORA? Só duas respostas honestas: sei (e é isto), ou não
 * sei (e é por isto). Nunca um palpite: quem trava uma venda por palpite ensina o
 * balcão a ignorar a trava, e o aviso legítimo morre junto.
 */
export type DrawerState =
  | { known: true; open: boolean; raw: string }
  | { known: false; reason: string; calibrated: boolean; reachable?: boolean; contradicted?: boolean };

/**
 * `calibrated` separa dois "não sei" que exigem respostas opostas.
 *
 * - `false` — esta estação nunca mediu a gaveta. A trava não existe aqui, e
 *   isso é fato de instalação: ficar quieto é o certo.
 * - `true` — a estação MEDIU e o sensor parou de responder. A trava existia e
 *   sumiu, e essa é a fuga mais barata que existe contra ela: puxar o cabo da
 *   gaveta custa menos que deixá-la aberta, e desliga a proteção para sempre.
 *   Continua sem travar o balcão (fila na frente manda), mas não pode ser
 *   silencioso — "falhar aberto" é aceitável, "falhar aberto e calado" não.
 */

/**
 * O agente da estação é mais antigo que o recurso que acabou de ser pedido.
 *
 * Vale a classe própria porque a saída é diferente de toda outra falha: não é
 * fila parada, não é cabo solto, não é token errado. É software velho, e o
 * conserto é uma frase — reinstalar. Sem isto, a tela repetia "rota
 * desconhecida" e mandava o operador procurar defeito na impressora.
 */
export function useCounterAgent(pos: ComputedRef<POSProjection | null>) {
  const config = computed<POSCashDrawerProjection | null>(() => pos.value?.cash_drawer ?? null);
  /**
   * A IMPRESSORA é capacidade própria, e ler isto de `cash_drawer` custou caro.
   *
   * O Admin liga impressora e gaveta de forma independente — há balcão com
   * bobina e gaveta de chave. Enquanto a impressão pendurava no `can_kick`, o
   * dono configurava a impressora no gestor e o PDV respondia que não havia
   * impressora, com frase de GAVETA. O servidor já separava os dois lados
   * (`DeviceAgentConfig`); quem não tinha separado era esta tela.
   */
  const printer = computed<POSDeviceAgentProjection | null>(() => pos.value?.device_agent ?? null);

  /** Este balcão tem caminho de software? `false` = gaveta de chave. */
  const canKick = computed(() => Boolean(config.value?.can_kick));
  /** Este balcão manda papel para a bobina? Independe da gaveta. */
  const canPrint = computed(() => Boolean(printer.value?.can_print));
  /** Alguma capacidade local — é o que a sonda de saúde do agente pergunta. */
  const hasAgent = computed(() => canPrint.value || canKick.value);
  /**
   * Por que não dá, quando não dá — para a tela DIZER em vez de esconder.
   *
   * Esconder o card fez o dono procurar um botão que nunca ia aparecer,
   * achando que o PDV estava quebrado. O servidor manda a frase pronta; aqui só
   * sobra o caso de o terminal não ter mandado nada.
   */
  const unavailableReason = computed(
    () => config.value?.reason || "Gaveta não configurada neste balcão. Chame o gerente.",
  );
  /**
   * A frase da IMPRESSORA. Nunca a da gaveta: quem tem bobina e abre a gaveta
   * com a chave lia "Gaveta não configurada" e ia procurar defeito no lugar
   * errado — o defeito nem existia.
   */
  const printUnavailableReason = computed(
    () => printer.value?.reason || "Impressora não configurada neste balcão. Chame o gerente.",
  );
  /** O dono quer que a gaveta abra sozinha ao fechar venda em dinheiro? */
  const opensOnCashSale = computed(() => canKick.value && Boolean(config.value?.open_on_cash_sale));

  const probing = ref(false);

  async function callAgent(path: string, body?: Record<string, unknown>, timeoutMs = AGENT_TIMEOUT_MS) {
    const drawer = config.value;
    const payload = await callLocalDeviceAgent(drawer, path, body, timeoutMs);
    rememberAnsweredHere();
    return payload;
  }

  /**
   * O transporte da SONDA. É um agente só por dispositivo, mas o endereço pode
   * chegar por qualquer das duas capacidades: um terminal só-impressora não
   * manda bloco de gaveta nenhum, e sondar por `cash_drawer` ali não alcançava
   * ninguém.
   */
  async function callAgentForHealth(path: string, timeoutMs = AGENT_TIMEOUT_MS) {
    const transport = canPrint.value ? printer.value : config.value;
    const payload = await callLocalDeviceAgent(transport, path, undefined, timeoutMs);
    rememberAnsweredHere();
    return payload;
  }

  /**
   * Chuta a gaveta. Devolve `true` se o agente aceitou o trabalho.
   *
   * **Nunca lança.** Nos quatro momentos o dinheiro já mudou de mão e o
   * servidor já registrou; derrubar a tela agora só transformaria uma gaveta
   * emperrada numa venda perdida. Mas também nunca falha calado: gaveta que não
   * abriu e ninguém avisou é o operador procurando defeito na chave enquanto a
   * fila cresce.
   */
  /**
   * `onFailure` leva a falha para quem tem um diálogo aberto (a gaveta sem venda,
   * na antessala): ali o toast nasceria atrás do véu (#2726). Sem ele, toast.
   */
  async function kick(reason: string, opts: { onFailure?: (detail: string) => void } = {}): Promise<boolean> {
    if (!import.meta.client || !canKick.value) return false;
    try {
      const payload = await callAgent("/kick", { reason, pulse: config.value?.pulse });
      if (payload?.ok === false) throw new Error(payload?.error || "O agente recusou o comando.");
      announcePulse();
      return true;
    } catch (error) {
      const detail = messageOf(error);
      if (opts.onFailure) opts.onFailure(/[.!?]$/.test(detail) ? detail : `${detail}.`);
      else toast.error(`A gaveta não abriu: ${detail}`);
      return false;
    }
  }

  /**
   * Sonda o agente. É o quanto dá para saber sem tocar no dispositivo: a fila do
   * sistema está de pé. Se a gaveta está plugada na impressora, ou se abriu,
   * isto NÃO sabe — a resposta viria pelo canal bidirecional, que um trabalho
   * de spool não tem. Por isso o teste termina no olho do operador.
   */
  async function probe(): Promise<{ ok: boolean; message: string; drawerLock?: AgentDrawerLock; build?: string }> {
    // A sonda é do AGENTE, não da gaveta: um balcão só-impressora tem agente
    // para sondar, e gatear em `canKick` deixava o card de saúde mudo lá.
    if (!hasAgent.value) {
      return { ok: false, message: `${printUnavailableReason.value} ${unavailableReason.value}` };
    }
    probing.value = true;
    try {
      const payload = await callAgentForHealth("/health");
      // A versão vai junto porque o balcão só se atualiza pelo download do
      // Admin — sem rede, sem pendrive. Comparar o que a estação roda com o que
      // o Admin entrega é a única forma de saber se a máquina está atrasada.
      const versao = payload?.build ? ` Versão ${payload.build}.` : "";
      // A trava está armada nesta estação? Só o agente sabe (a medição vive no
      // `agent.json` do balcão), e sem isto o card de saúde não tinha como
      // mostrar a diferença entre balcão protegido e balcão sem medição.
      const drawerLock = payload?.drawer_lock
        ? {
            calibrated: payload.drawer_lock.calibrated === true,
            unreadable: payload.drawer_lock.unreadable === true,
            unchanged: Number(payload.drawer_lock.unchanged) || 0,
            // A última abertura pelo sistema ficou sem leitura do sensor (agente novo; o antigo não manda).
            ...(payload.drawer_lock.unproven === true ? { unproven: true, unprovenAt: String(payload.drawer_lock.unproven_at || "") } : {}),
          }
        : undefined;
      // O carimbo cru: a tela diz "agente desatualizado" antes do tropeço (DEV-2026-1486).
      const build = payload?.build ? String(payload.build) : undefined;
      return payload?.ok
        ? { ok: true, message: `Fila ${payload.queue} respondendo.${versao}`, drawerLock, build }
        : { ok: false, message: (payload?.reason || "A fila não está aceitando trabalho.") + versao, drawerLock, build };
    } catch (error) {
      return { ok: false, message: messageOf(error) };
    } finally {
      probing.value = false;
    }
  }

  /**
   * Imprime bytes que o SERVIDOR compôs. O agente é um cano; esta função
   * também. Nenhuma das duas sabe o que é sangria.
   *
   * Devolve o que aconteceu, porque o servidor precisa registrar: papel que
   * faltou tem que constar como falha, senão parece papel que alguém escondeu.
   */
  async function print(payloadB64: string, title: string): Promise<PrintOutcome> {
    if (!import.meta.client) return { status: "skipped", detail: "Impressão fora do navegador." };
    // A GAVETA não manda na bobina. Era aqui que o balcão com impressora e
    // gaveta de chave perdia recibo, DANFE, ficha e comprovante de caixa.
    if (!canPrint.value) return { status: "skipped", detail: printUnavailableReason.value };
    try {
      const answer = await printWithLocalDeviceAgent(printer.value || {}, payloadB64, title);
      // Agente antigo não diz nada do papel: vale como enviado, sem confirmação.
      const jobId = String(answer.job_id || "");
      if (answer.paper === "confirmed") return { status: "printed", detail: "", confirmed: true, jobId };
      return { status: "printed", detail: String(answer.paper_reason || ""), confirmed: false, jobId };
    } catch (error) {
      return { status: "failed", detail: messageOf(error) };
    }
  }

  /**
   * Este dispositivo É o Balcão? Só ele alcança o agente na própria loopback.
   *
   * O tablet vinculado ao mesmo caixa recebe a MESMA configuração de gaveta (ela
   * é do terminal), mas o agente vive no PC do Balcão: ali o chute local falha.
   * A pergunta honesta é a rede, não a config: o agente responde aqui ou não. A
   * resposta positiva fica guardada; a negativa é refeita depois de um tempo
   * (o agente pode ter subido).
   */
  let reachableUntil = 0;
  let reachableAnswer = false;
  async function reachable(): Promise<boolean> {
    if (!import.meta.client || !canKick.value) return false;
    const now = Date.now();
    if (now < reachableUntil) return reachableAnswer;
    try {
      const payload = await callAgent("/health", undefined, DRAWER_READ_TIMEOUT_MS);
      reachableAnswer = Boolean(payload);
    } catch {
      reachableAnswer = false;
    }
    reachableUntil = now + (reachableAnswer ? 10 * 60_000 : 30_000);
    return reachableAnswer;
  }

  /**
   * Lê se a gaveta está aberta agora. **Nunca lança**: toda falha vira
   * `{ known: false }` com o motivo.
   *
   * O agente responde `{known, open, raw}` e só diz `known: true` quando ESTA
   * estação mediu a polaridade (`--drawer-status`): no balcão da Nelson o bit
   * está LIGADO com a gaveta fechada, o inverso do que o manual sugere, e uma
   * constante cravada aqui gritaria o dia inteiro com a gaveta fechada. Por isso
   * a leitura é dado do agente, nunca conta desta função.
   *
   * Sem agente (gaveta de chave) nem tenta: a resposta é "não sei" na hora, sem
   * rede, e a trava simplesmente não existe naquele balcão.
   */
  async function readState(timeoutMs = DRAWER_READ_TIMEOUT_MS): Promise<DrawerState> {
    if (!import.meta.client || !canKick.value) {
      return { known: false, reason: "Este balcão não tem agente para ler a gaveta.", calibrated: false };
    }
    try {
      const payload = await callAgent("/drawer", undefined, timeoutMs);
      if (payload?.known === true && typeof payload.open === "boolean") {
        return { known: true, open: payload.open, raw: String(payload.raw ?? "") };
      }
      return {
        known: false,
        reason: String(payload?.reason || "O agente não sabe o estado da gaveta."),
        calibrated: payload?.calibrated === true,
        // Agente novo: a última abertura pelo sistema o sensor não viu. Agente antigo não manda o campo.
        ...(payload?.contradicted === true ? { contradicted: true } : {}),
      };
    } catch (error) {
      // Agente fora do ar / velho demais: não dá para afirmar que ESTA estação
      // tinha medição, então não acusa regressão. O silêncio aqui é honesto —
      // e o card de saúde já mostra "agente offline" em vermelho.
      return { known: false, reason: messageOf(error), calibrated: false, reachable: false };
    }
  }

  /**
   * Um dos dois tempos da medição da gaveta (`closed`, depois `open`), que liga
   * a trava nesta estação. **Nunca lança**: devolve o que o agente disse, porque
   * "esta impressora não informa a gaveta" é resposta, não falha.
   */
  async function calibrate(step: "closed" | "open"): Promise<{ ok: boolean; reason: string }> {
    try {
      const payload = await callAgent("/drawer/calibrate", { step }, CALIBRATE_TIMEOUT_MS);
      if (payload?.ok === true) return { ok: true, reason: "" };
      return { ok: false, reason: String(payload?.reason || payload?.error || "O agente não mediu a gaveta.") };
    } catch (error) {
      return { ok: false, reason: messageOf(error) };
    }
  }

  return {
    canKick,
    unavailableReason,
    canPrint,
    printUnavailableReason,
    hasAgent,
    opensOnCashSale,
    probing,
    kick,
    print,
    probe,
    readState,
    reachable,
    answeredHere,
    calibrate,
  };
}

/** Todo pulso que o agente aceitou, de qualquer instância desta tela; a prova da trava ouve aqui. */
const pulseListeners = new Set<() => void>();

export function onDrawerPulse(listener: () => void): () => void {
  pulseListeners.add(listener);
  return () => pulseListeners.delete(listener);
}

function announcePulse(): void {
  for (const listener of [...pulseListeners]) listener();
}

/**
 * O agente já respondeu NESTE dispositivo? Só o Balcão alcança o agente na própria
 * loopback; o tablet nunca. A rede do instante não basta: com o programa da
 * impressora caído, o Balcão não alcança nada e falava como tablet ("leve ao
 * Balcão", depois "Gaveta não configurada", #5637). A resposta positiva fica no
 * dispositivo, e sobrevive a recarregar a página e a reiniciar o computador.
 */
const ANSWERED_HERE_KEY = "shopman.pos.agent-answered-here";

function rememberAnsweredHere(): void {
  try {
    globalThis.localStorage?.setItem(ANSWERED_HERE_KEY, "1");
  } catch {
    // silêncio-deliberado: sem armazenamento, o dispositivo segue a regra da rede, como antes.
  }
}

function answeredHere(): boolean {
  try {
    return globalThis.localStorage?.getItem(ANSWERED_HERE_KEY) === "1";
  } catch {
    // silêncio-deliberado: storage negado; o dispositivo segue a regra da rede, como antes.
    return false;
  }
}

function messageOf(error: unknown): string {
  return localDeviceAgentErrorMessage(error)
    .replace("O agente local não respondeu.", "O agente não respondeu.");
}
