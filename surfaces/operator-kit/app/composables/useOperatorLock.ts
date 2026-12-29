// A trava do operador, leitura e escrita. Lê o estado da antessala, lista quem
// pode destravar ESTA superfície, destrava por PIN ou crachá, e trava. Todo I/O
// passa pelo proxy do Django (CSRF resolvido lá). A permissão da superfície vai
// junto para o seletor e o destrave ficarem restritos a quem pode usar este app.
//
// Destravar prova a pessoa no servidor. Travar fecha só a capability desta
// superfície: a sessão compartilhada continua viva para o Gestor na aba ao lado.
import type { Ref } from "vue";
import type {
  OperatorCard,
  OperatorEligibleResponse,
  OperatorSession,
} from "../types/operator";
import {
  buildUnlockPayload,
  isLocked,
  operatorChangeNotice,
  type UnlockInput,
} from "../presentation/operatorLock";
import {
  operatorSessionState,
  type OperatorSessionRequestStatus,
} from "../presentation/operatorSessionState";
import { httpError, httpErrorMessage } from "../utils/httpError";
import { useOperatorSession } from "./useOperatorSession";
import { useStationLock } from "./useStationLock";

export function useOperatorLock(perm: string) {
  // A antessala vem do runtime config, não de um literal, e a razão é de
  // segurança. Numa estação AUTÔNOMA (painel de parede da Produção) não há quem
  // digite PIN: o servidor resolve a conta declarada no terminal — mas SÓ sob
  // `/api/v1/backstage/production/`, porque o cookie de estação vale em todo o
  // domínio e sem esse corte a conta do painel viraria operador no PDV da aba ao
  // lado. A Produção aponta esta chave para a antessala dela; os demais apps,
  // atendidos, seguem na compartilhada. Uma chave por app = todo `useOperatorLock`
  // do mesmo app concorda, sem cada chamada ter de lembrar.
  const sessionPath =
    (useRuntimeConfig().public.operatorSessionPath as string) ||
    "/api/v1/backstage/operator/session/";
  const { data, refresh, status, error } = useFetch<OperatorSession>(
    sessionPath,
    {
      // A chave continua sendo `operator-session` (e não o caminho): é por ela
      // que `operatorSessionOnError` manda releitura via `refreshNuxtData`.
      key: "operator-session",
      server: true,
      query: { perm },
    },
  );

  // O cadeado visto pelo servidor (403 `station_locked`) entra no `locked` junto
  // com a sessão: a sessão pode estar velha, e enquanto ela mente a tela segue
  // montada com toda leitura negada. Estado puro no kit; aqui ele é composto.
  const station = useStationLock();
  const operatorSession = useOperatorSession();

  const session = computed<OperatorSession | null>(() => data.value ?? null);
  // Alguém identificado nesta carga do app: a partir daqui um 401 é sessão que
  // TERMINOU (e o login diz isso). Antes, é só a primeira visita.
  watch(
    () => Boolean(session.value?.operator),
    (identified) => {
      if (identified) operatorSession.markAuthenticated();
    },
    { immediate: true },
  );
  const sessionState = computed(() =>
    operatorSessionState({
      expired: operatorSession.expired.value,
      requestStatus: status.value as OperatorSessionRequestStatus,
      session: session.value,
    }),
  );
  const sessionUnavailable = computed(
    () =>
      status.value === "error" &&
      ![401, 403].includes(httpError(error.value).status ?? 0),
  );
  followOperatorAcrossApps({
    read: () =>
      $fetch<OperatorSession>(sessionPath, {
        credentials: "same-origin",
        query: { perm },
        timeout: REREAD_TIMEOUT_MS,
      }),
    status,
    unavailable: sessionUnavailable,
  });
  // Este dispositivo pode PEDIR identificação? Sim quando a antessala respondeu — ou
  // seja, quando ele é uma estação reconhecida, ou já tem alguém logado. Quando
  // não é nenhum dos dois o endpoint responde 403 (`data` nulo) e a única saída
  // é a tela de senha.
  //
  // Era `authenticated`, e media outra coisa: se existia sessão de DISPOSITIVO
  // (`device_user`). Como não há mais conta de máquina, a pergunta que a tela
  // realmente faz é esta — e o nome antigo mandaria pedir senha num balcão que
  // só precisa de PIN.
  const canIdentify = computed(() => session.value !== null);
  const stationRef = computed(() => session.value?.station ?? "");
  const locked = computed(() => isLocked(session.value) || station.denied.value);

  /** Ergue a bandeira do servidor e relê a sessão para reconciliar. `since`: o
   *  `mark()` da saída do pedido (ver `useStationLock`). */
  function flagIfStationLocked(error: unknown, since?: number): boolean {
    if (!station.flagIfStationLocked(error, since)) return false;
    refresh();
    return true;
  }
  const operator = computed<OperatorCard | null>(
    () => session.value?.operator ?? null,
  );
  // O operador foi resetado pelo gerente (PIN temporário) → força a troca.
  const mustChange = computed(() => Boolean(session.value?.pin_must_change));

  // A lista de quem destrava sobrevive entre aberturas da trava (por permissão).
  // Era um `ref` novo a cada montagem: a trava subia VAZIA, o teclado de
  // identificação só montava quando a busca voltava, e o que se digitava nesse
  // meio-tempo caía no chão. Agora a segunda trava em diante abre com a lista
  // de antes, já ouvindo, e a busca só a atualiza.
  const eligible = useState<OperatorCard[]>(`operator-eligible:${perm}`, () => []);
  // Em que pé está a lista. Sem isto, a lista VAZIA de quem ainda está lendo e a
  // lista vazia de verdade eram a mesma tela, e a trava dizia "Nenhum operador
  // habilitado" por alguns segundos antes de mostrar a Fran e a Joyce (beta 05/11,
  // PDV2-16). E falha de rede não é lista vazia: ela diz que não leu.
  const eligibleStatus = useState<"idle" | "pending" | "ready" | "error">(
    `operator-eligible-status:${perm}`,
    () => "idle",
  );
  /** `quiet`: relê sem passar pelo "lendo" (a lista já está na tela e só muda um
   *  detalhe dela, como a marca do PIN de 4 fixos depois de uma troca). */
  async function loadEligible(options: { quiet?: boolean } = {}): Promise<void> {
    if (!options.quiet) eligibleStatus.value = "pending";
    try {
      const res = await $fetch<OperatorEligibleResponse>(
        "/api/v1/backstage/operator/eligible/",
        {
          credentials: "same-origin",
          query: { perm },
        },
      );
      eligible.value = res.operators ?? [];
      eligibleStatus.value = "ready";
    } catch {
      // Relida em silêncio, a lista de antes continua valendo: o teclado só fica
      // com o Confirmar até a próxima leitura.
      if (!options.quiet) eligibleStatus.value = "error";
    }
  }

  const busy = ref(false);
  // A recusa do destrave mora JUNTO do teclado, e não num aviso no canto da tela
  // que some sozinho (beta 05/11, CEN-01 e GES-14): é ali que a pessoa olha. O
  // PIN bloqueado chega com a frase do servidor ("até 07:05, peça a um gerente").
  const unlockError = ref("");

  async function unlock(input: Omit<UnlockInput, "perm">): Promise<boolean> {
    if (busy.value) return false;
    busy.value = true;
    unlockError.value = "";
    try {
      await $fetch("/api/v1/backstage/operator/unlock/", {
        method: "POST",
        credentials: "same-origin",
        body: buildUnlockPayload({ ...input, perm }),
      });
      station.clear();
      operatorSession.reset();
      await refresh();
      // Os fetches que rodaram TRANCADOS falharam (403) e ficariam com o erro grudado na
      // tela até o próximo poll (≤15s) — destravou, recarrega tudo já (paridade POS/Produção).
      await refreshNuxtData();
      return true;
    } catch (err) {
      unlockError.value = httpErrorMessage(err, "Não deu para entrar. Tente de novo.");
      return false;
    } finally {
      busy.value = false;
    }
  }

  async function lock(): Promise<void> {
    try {
      await $fetch("/api/v1/backstage/operator/lock/", {
        method: "POST",
        credentials: "same-origin",
        body: { perm },
      });
      await refresh();
    } catch (err) {
      // Travar que falha calado deixa a pessoa achando que saiu, com a sessão dela
      // aberta no balcão (beta 05/11, PDV2-02). Ela precisa saber, ali mesmo.
      useSonner.error(
        httpErrorMessage(err, "Não foi possível trocar de operador. Sua sessão continua aberta: tente de novo."),
      );
    }
  }

  const changeError = ref("");
  // Trocar o próprio PIN provando o atual. `operatorId` identifica o alvo na lock
  // screen (fluxo forçado, onde o "atual" é o PIN temporário); ausente = operador ativo.
  async function changePin(input: {
    operatorId?: number;
    currentPin: string;
    newPin: string;
  }): Promise<boolean> {
    if (busy.value) return false;
    busy.value = true;
    changeError.value = "";
    try {
      await $fetch("/api/v1/backstage/operator/pin/change/", {
        method: "POST",
        credentials: "same-origin",
        body: {
          operator_id: input.operatorId,
          current_pin: input.currentPin,
          new_pin: input.newPin,
        },
      });
      await refresh();
      // O PIN trocado é de 4 fixos (#3223): a lista de quem destrava passa a dizer
      // isso, e o próximo destrave já entra sozinho no quarto dígito. Sem reler, a
      // lista era a de antes da troca e pedia o Confirmar (achado na prévia).
      void loadEligible({ quiet: true });
      return true;
    } catch (err) {
      changeError.value = httpErrorMessage(err, "Não foi possível trocar o PIN.");
      return false;
    } finally {
      busy.value = false;
    }
  }

  // "Perdi meu crachá": o crachá morre agora, sem esperar uso indevido. Provar o
  // PIN é a autorização (mesmo contrato da troca de PIN), então funciona na
  // trava, antes de haver sessão — que é onde a pessoa está às 6h.
  const lostBadgeError = ref("");
  async function reportBadgeLost(input: {
    operatorId: number;
    pin: string;
  }): Promise<boolean> {
    if (busy.value) return false;
    busy.value = true;
    lostBadgeError.value = "";
    try {
      await $fetch("/api/v1/backstage/operator/badge/lost/", {
        method: "POST",
        body: { operator_id: input.operatorId, pin: input.pin, confirm: true },
      });
      await refresh();
      return true;
    } catch (err) {
      lostBadgeError.value = httpErrorMessage(
        err,
        "Não foi possível invalidar o crachá.",
      );
      return false;
    } finally {
      busy.value = false;
    }
  }

  return {
    session,
    sessionState,
    sessionUnavailable,
    canIdentify,
    stationRef,
    locked,
    flagIfStationLocked,
    operator,
    mustChange,
    eligible,
    eligibleStatus,
    loadEligible,
    unlock,
    unlockError,
    lock,
    changePin,
    changeError,
    reportBadgeLost,
    lostBadgeError,
    refresh,
    busy,
  };
}

/** A releitura desiste em 8 s: rede que não responde não segura a próxima volta. */
const REREAD_TIMEOUT_MS = 8_000;
/** Com a sessão ainda não lida (rede ou atualização no ar), tenta sozinha. */
const UNAVAILABLE_RETRY_MS = 15_000;

/**
 * A aba que volta ao foco relê quem opera. Uma vez por app (o `nuxtApp` guarda a
 * marca), por mais componentes que chamem `useOperatorLock`: os ouvintes vivem o
 * tempo do app, e o aviso sai uma vez só. Ver `operatorChangeNotice`.
 *
 * Com alguém na tela, a pergunta é feita POR FORA do `useFetch`: relê-lo põe o estado
 * em "pending" e, se falhar, apaga a sessão, e os apps desmontavam a página inteira a
 * cada volta do celular (o texto digitado sumia e, sem rede, também a fila e o som).
 * Só a RESPOSTA do servidor muda a tela: sessão travada, vencida, sem acesso ou de
 * outra pessoa vale na hora, como antes. Rede que falha não é resposta.
 */
function followOperatorAcrossApps(session: {
  read: () => Promise<OperatorSession>;
  status: Readonly<Ref<string>>;
  unavailable: Readonly<Ref<boolean>>;
}): void {
  if (!import.meta.client) return;
  const nuxtApp = useNuxtApp() as ReturnType<typeof useNuxtApp> & { _operatorFollow?: boolean };
  if (nuxtApp._operatorFollow) return;
  nuxtApp._operatorFollow = true;
  const { data } = useNuxtData<OperatorSession>("operator-session");
  const reload = () => nuxtApp.runWithContext(() => refreshNuxtData("operator-session"));

  async function readBehindThePage(before: OperatorSession): Promise<void> {
    let fresh: OperatorSession;
    try {
      fresh = await session.read();
    } catch (error) {
      if ([401, 403].includes(httpError(error).status ?? 0)) await reload();
      // silêncio-deliberado: sem resposta, a tela fica; a próxima volta ou a rede pergunta de novo.
      return;
    }
    // Travar, destravar ou trocar de pessoa enquanto a pergunta viajava vence a resposta velha.
    if (data.value === before && session.status.value !== "pending") data.value = fresh;
  }

  let inFlight = false;
  async function reread(): Promise<void> {
    if (inFlight || document.visibilityState !== "visible" || session.status.value === "pending") return;
    inFlight = true;
    try {
      const before = data.value ?? null;
      await (before ? readBehindThePage(before) : reload());
      const notice = operatorChangeNotice(before, data.value ?? null);
      if (!notice) return;
      useSonner.info(notice);
      // O que está na tela foi lido por outra pessoa (fila, permissões, rascunho).
      await nuxtApp.runWithContext(() => refreshNuxtData());
    } finally {
      inFlight = false;
    }
  }
  window.addEventListener("focus", () => void reread());
  window.addEventListener("online", () => void reread());
  document.addEventListener("visibilitychange", () => void reread());
  setInterval(() => {
    if (session.unavailable.value) void reread();
  }, UNAVAILABLE_RETRY_MS);
}
