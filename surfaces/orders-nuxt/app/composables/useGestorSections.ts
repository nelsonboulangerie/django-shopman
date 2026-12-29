import { getCurrentInstance, onMounted, watch } from "vue";
import { coalesceRefresh } from "../utils/coalesceRefresh";
import {
  accessResolved,
  deliveriesWaitingBadge,
  deniedSettingsSection,
  gestorSections,
  gestorSettingsSections,
} from "~/presentation/gestorSections";

/** O que o painel conta ao rail (selos de Pedidos e Saída, e se o posto é a Saída).
 *  Vale enquanto o painel está montado; fora dele, `useGestorRailCounts` lê a contagem. */
export interface GestorRailState {
  onBoard: boolean;
  exitPost: boolean;
  intake: number;
  exit: number;
}

export function useGestorRail() {
  return useState<GestorRailState>("gestor-rail", () => ({
    onBoard: false,
    exitPost: false,
    intake: 0,
    exit: 0,
  }));
}

export interface GestorOffBoardCounts {
  intake: number;
  exit: number;
  /** Os novos que pedem alguém agora, na régua do painel: é por eles que o som toca. */
  new_attention?: string[];
  /** Os já aceitos em que algo pede alguém: negociação do iFood, aceite que não chegou ao
   *  iFood e promessa em risco. */
  other_attention?: Array<{ ref: string; attention: string; attention_since_iso: string }>;
  service_day?: string;
}

/** Os selos fora do painel: `orders/rail-counts/` a cada aviso do canal de pedidos (e a
 *  cada minuto, sem ele) enquanto `active()`. Leitura que falha não vira zero mentiroso:
 *  o selo some até a próxima dar certo, e o que pedia alguém continua pedindo. */
export function useGestorRailCounts(active: () => boolean) {
  const counts = useState<GestorOffBoardCounts>(
    "gestor-rail-counts",
    () => ({ intake: 0, exit: 0 }),
  );
  if (import.meta.server || !getCurrentInstance()) return counts;
  const read = coalesceRefresh(async () => {
    if (!active()) return;
    try {
      counts.value = await $fetch<GestorOffBoardCounts>(
        "/api/v1/backstage/orders/rail-counts/",
      );
    } catch {
      counts.value = { ...counts.value, intake: 0, exit: 0 };
    }
  });
  onMounted(() => void read());
  useBackstageEvents("orders", () => void read(), { pollMs: 60_000 });
  watch(active, (now) => {
    if (now) void read();
    // No painel quem toca é ele: ao sair, o que foi tratado ali não toca de novo.
    else counts.value = { ...counts.value, new_attention: [], other_attention: [] };
  });
  return counts;
}

// As seções do rail (operação + Ajustes) e as do andar Ajustes. As perguntas de
// permissão são as mesmas da antessala, sobre quem está operando: o servidor responde
// sim/não, sem listar permissões. Troca de operador relê.
export function useGestorSections() {
  // Canal ou feed desligado, pausado ou divergente: um ponto âmbar em Ajustes e em
  // Canais. Estado normal não mostra nada.
  const { attention } = useChannelAttention();
  const { data: session } = useNuxtData<{ operator?: { id: number } }>(
    "operator-session",
  );
  const operatorId = computed(() => session.value?.operator?.id ?? null);
  // As perguntas de permissão têm chave ESTÁVEL, sem o operador: no servidor o rail
  // monta antes de a sessão do operador chegar ("unidentified") e, no navegador, a
  // sessão já vem no payload; com o operador na chave, o navegador não achava a
  // resposta do servidor e desenhava o rail sem Catálogo e Canais (hidratação
  // divergente, PR #2331). Trocar de operador relê pelo `watch: [operatorId]`.
  const ACCESS_KEY = (resource: string) => `orders:rail:${resource}`;
  // Clientes só para quem pode usar a seção (`shop.manage_customers`, 24/09/2026).
  const { data: customersAccess, status: customersStatus } = useFetch<{ authorized?: boolean }>(
    "/api/v1/backstage/operator/session/",
    {
      key: ACCESS_KEY("customers-access"),
      query: { perm: "shop.manage_customers" },
      server: true,
      watch: [operatorId],
    },
  );
  // Postos só para quem gere operadores (vincula dispositivos e cadastra postos).
  const { data: workstationsAccess, status: workstationsStatus } = useFetch<{ authorized?: boolean }>(
    "/api/v1/backstage/operator/session/",
    {
      key: ACCESS_KEY("workstations-access"),
      query: { perm: "cashman.manage_operators" },
      server: true,
      watch: [operatorId],
    },
  );
  // Catálogo e Canais só para quem cuida do catálogo (`shop.manage_catalog`): o
  // servidor já recusava; a tela mostrava as duas e depois "Sem conexão".
  const { data: catalogAccess, status: catalogStatus } = useFetch<{ authorized?: boolean }>(
    "/api/v1/backstage/operator/session/",
    {
      key: ACCESS_KEY("catalog-access"),
      query: { perm: "shop.manage_catalog" },
      server: true,
      watch: [operatorId],
    },
  );
  const { expeditesOnly, catalogOnly } = useGestorAccess();
  const rail = useGestorRail();
  // Fora do painel (Catálogo, Clientes, Canais) os selos continuam (G26, v4
  // `catalogo-produto`: "Pedidos 10"): uma contagem leve, com a régua do painel.
  const offBoard = useGestorRailCounts(() => !rail.value.onBoard);
  // O selo de Entregas: entregas do dia sem corrida chamada, relido a cada push
  // do canal de pedidos (e no poll calmo de fallback). `waiting: null` (o servidor
  // não conseguiu contar) e a leitura que falhou viram "?", nunca zero.
  const {
    data: deliveries,
    error: deliveriesError,
    refresh: refreshDeliveries,
  } = useDeliveriesWaiting();
  if (import.meta.client) useBackstageEvents("orders", () => void refreshDeliveries(), { pollMs: 60_000 });

  const input = computed(() => ({
    channelsAttention: attention.value?.label || "",
    canManageCustomers: customersAccess.value?.authorized === true,
    canManageWorkstations: workstationsAccess.value?.authorized === true,
    canManageCatalog: catalogAccess.value?.authorized === true,
    expeditesOnly: expeditesOnly.value,
    catalogOnly: catalogOnly.value,
    intakeCount: rail.value.onBoard ? rail.value.intake : offBoard.value.intake,
    deliveriesWaiting: deliveriesWaitingBadge(deliveries.value, Boolean(deliveriesError.value)),
  }));
  const sections = computed(() => gestorSections(input.value));
  const settings = computed(() => gestorSettingsSections(input.value));
  const route = useRoute();
  const current = computed(() => {
    if (catalogOnly.value) {
      return route.path.startsWith("/feeds") || route.path.startsWith("/channels")
        ? "feeds"
        : "catalog";
    }
    if (route.path.startsWith("/delivery")) return "deliveries";
    return route.path === "/" ? "orders" : undefined;
  });
  // As três perguntas de permissão já voltaram: a grade de Ajustes desenha inteira.
  const ready = computed(() =>
    accessResolved([
      customersStatus.value,
      workstationsStatus.value,
      catalogStatus.value,
    ]),
  );
  // A URL direta numa seção que o acesso não inclui: só depois de as três
  // perguntas responderem com sucesso (enquanto carrega, a página monta como antes).
  const accessReady = computed(() =>
    [customersStatus, workstationsStatus, catalogStatus].every(
      (s) => s.value === "success",
    ),
  );
  const denied = computed(() =>
    accessReady.value
      ? deniedSettingsSection(route.path, [...sections.value, ...settings.value])
      : "",
  );
  return { sections, settings, current, ready, denied };
}
