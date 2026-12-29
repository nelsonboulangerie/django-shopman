// As Entregas a partir do PDV. A tela é a do Gestor; aqui moram só o selo do menu e a
// saída: gravar o que está na mão, abrir a tela na mesma janela e, na volta, reabrir a
// comanda (`/?tab=`).
import type { Ref } from "vue";
import { toast } from "vue-sonner";

import { deliveriesWaitingBadge, sectionBadge } from "../../../operator-kit/app/presentation/deliveriesWaiting";
import { deliveriesUrl } from "~/presentation/crossAppLinks";

/**
 * O item "Entregas" da barra lateral: se aparece, e quantas esperam entregador. A
 * permissão é por sondagem, como em Encomendas: a contagem recusada (401/403) tira o
 * item. Sem conexão o número some, para não mostrar conta velha, e o item fica.
 */
export function usePosDeliveriesRail(isOnline: Ref<boolean>) {
  const apiPath = useApiPath();
  const ordersUrl = String(useRuntimeConfig().public.ordersUrl || "");
  const { data, error, refresh } = useFetch<{ waiting?: number | null }>(
    () => apiPath("/api/v1/backstage/deliveries/count/"),
    { key: "pos-deliveries-waiting", credentials: "include", server: false, lazy: true },
  );
  const known = useState<boolean>("pos-deliveries-allowed", () => false);
  watch(data, (value) => { if (value && "waiting" in value) known.value = true; }, { immediate: true });
  watch(error, (value) => { if (isDenied(value)) known.value = false; }, { immediate: true });

  const allowed = computed(() => known.value && Boolean(ordersUrl));
  const badge = computed(() =>
    isOnline.value ? sectionBadge(deliveriesWaitingBadge(data.value, Boolean(error.value))) : undefined);
  /** Relê com o aviso de pedidos. Recusa de permissão não se repete. */
  const reread = () => { if (!isDenied(error.value)) void refresh(); };
  return { allowed, badge, reread };
}

/** "Entregas" pedido de dentro da tela da venda: quem tem a comanda na mão é ela. */
const usePosDeliveriesRequest = () => useState<number>("pos-deliveries-request", () => 0);

/** Na mesma janela, com a comanda na mão, se houver. */
const openDeliveries = (ordersUrl: string, tabRef = "") => navigateTo(deliveriesUrl(ordersUrl, tabRef), { external: true });

/** O toque em "Entregas", de qualquer tela do PDV. */
export function usePosDeliveriesGesture(isOnline: Ref<boolean>) {
  const route = useRoute();
  const ordersUrl = String(useRuntimeConfig().public.ordersUrl || "");
  const request = usePosDeliveriesRequest();
  const paymentHold = useState("pos-payment-hold", () => false);

  return () => {
    if (!isOnline.value) {
      toast.info("As Entregas precisam de internet.", {
        description: "Sua venda continua aqui. Abra de novo quando a conexão voltar.",
      });
    } else if (paymentHold.value) {
      toast.info("Termine o pagamento, ou saia dele, antes de abrir as Entregas.");
    } else if (route.path === "/") request.value += 1;
    else void openDeliveries(ordersUrl);
  };
}

/**
 * A tela da venda atende o pedido: a venda só dá lugar às Entregas depois de guardada
 * (`leaveSale`, de `usePosSale`; `null` = não deu, e a venda já disse por quê).
 */
export function usePosDeliveriesExit(options: { editing: Ref<boolean>; leaveSale: (retry: () => void) => Promise<string | null> }) {
  const ordersUrl = String(useRuntimeConfig().public.ordersUrl || "");
  const request = usePosDeliveriesRequest();
  watch(request, async () => {
    if (options.editing.value) {
      toast.info("Salve ou descarte as alterações da encomenda antes de abrir as Entregas.");
      return;
    }
    const tabRef = await options.leaveSale(() => { request.value += 1; });
    if (tabRef !== null) void openDeliveries(ordersUrl, tabRef);
  });
}
