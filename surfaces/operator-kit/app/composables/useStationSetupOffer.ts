// Quando oferecer "Vincular este dispositivo a um posto de trabalho?": a mesma regra nos oito apps.
//
// O shell de cada app passa o que já sabe pela trava (`useOperatorLock`): se há
// alguém identificado, se está travado, e o posto deste dispositivo. A oferta sobe
// quando há gente destravada num dispositivo que ainda não é posto; quem não pode
// vincular nem a vê (o `<OperatorStationSetup>` se dispensa sozinho no 403).
//
// "Usar sem vincular" fica lembrado NESTE navegador (conveniência do dispositivo, não estado
// da casa): no notebook pessoal do gestor a oferta não volta a cada abertura. Vincular o
// dispositivo a um posto depois, pelo Gestor ou por outro app, vence o lembrete.
import type { Ref } from "vue";

import { shouldOfferStationSetup } from "../presentation/workstation";

const DISMISS_KEY = "shopman.stationSetup.dismissed";

function readDismissed(): boolean {
  if (!import.meta.client) return false;
  try {
    return window.localStorage.getItem(DISMISS_KEY) === "1";
  } catch {
    // silêncio-deliberado: storage negado, o lembrete do posto só volta a aparecer
    return false;
  }
}

function writeDismissed(): void {
  try {
    window.localStorage.setItem(DISMISS_KEY, "1");
  } catch {
    // silêncio-deliberado: sem storage, a oferta só volta na próxima abertura.
  }
}

/**
 * Pedir a oferta de vincular de novo, de qualquer tela (o aviso "Vincular a um caixa"
 * do PDV). Vence o "Usar sem vincular" lembrado e um posto que não serve àquela tela.
 */
export function useStationSetupRequest() {
  const requested = useState<boolean>("station-setup-requested", () => false);
  return {
    requested,
    request: () => {
      requested.value = true;
    },
  };
}

/**
 * A oferta de vincular está na tela agora? O convite de instalar espera por ela:
 * dois diálogos de primeira entrada empilhados misturavam os textos no celular
 * (beta test de 05/11/2026, PDV2-25). Primeiro o vínculo, depois o convite.
 */
export function useStationSetupOfferOpen() {
  return useState<boolean>("station-setup-offer-open", () => false);
}

export function useStationSetupOffer(state: {
  canIdentify: Ref<boolean>;
  locked: Ref<boolean>;
  stationRef: Ref<string>;
}) {
  // Começa dispensada até o cliente ler o lembrete: a oferta nunca pisca no SSR
  // para sumir em seguida.
  const dismissed = ref(true);
  onMounted(() => {
    dismissed.value = readDismissed();
  });

  const { requested } = useStationSetupRequest();
  const offer = computed(() =>
    shouldOfferStationSetup({
      canIdentify: state.canIdentify.value,
      locked: state.locked.value,
      stationRef: state.stationRef.value,
      dismissed: dismissed.value,
    }) || (requested.value && state.canIdentify.value && !state.locked.value),
  );

  const offerOpen = useStationSetupOfferOpen();
  watch(offer, (value) => { offerOpen.value = value; }, { immediate: true });

  // KISS (dono, 28/11): a oferta aparece na liberação e, sem resposta, some ao trocar
  // de tela (só nesta abertura; não vira lembrete). Antes ela seguia no topo de toda
  // tela, ~110 px empurrando o trabalho para baixo. O pedido explícito (o "Vincular a
  // um caixa" do PDV) não some assim: quem pediu está respondendo.
  // Só a navegação de verdade, depois de montar: o `useRoute` do app.vue troca de
  // caminho na hidratação e apagava a oferta antes de alguém vê-la.
  let stopAfterEach: (() => void) | undefined;
  // O caminho anterior é guardado aqui, não lido do `from`: no roteador mínimo do Nuxt
  // (app sem pages) o `from` chega igual ao `to`.
  onMounted(() => {
    const router = useRouter();
    let lastPath = router.currentRoute.value.path;
    stopAfterEach = router.afterEach((to) => {
      const changed = to.path !== lastPath;
      lastPath = to.path;
      if (changed && offer.value && !requested.value) dismiss({ remember: false });
    });
  });
  onBeforeUnmount(() => stopAfterEach?.());
  onBeforeUnmount(() => { offerOpen.value = false; });

  /** "Usar sem vincular" (ou sem permissão para vincular): some, e fica lembrado aqui. */
  function dismiss(options: { remember?: boolean } = { remember: true }): void {
    dismissed.value = true;
    requested.value = false;
    if (options.remember) writeDismissed();
  }

  /** Vinculado: recarrega, porque toda leitura muda de mundo (a antessala passa a
   *  existir, o posto passa a ser este). Reconciliar peça por peça é mais caminho
   *  para dar errado do que um reload numa tela que acontece uma vez. */
  function done(): void {
    if (import.meta.client) window.location.reload();
  }

  return { offer, dismiss, done };
}
