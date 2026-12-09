// Push instantâneo (SSE) do acompanhamento — resolve o G1 ("saiu para entrega"
// só aparecia no refresh manual). Abre o EventSource same-origin no BFF
// (/sse/pedido/<ref>), que faz streaming do eventstream do Django (canal
// order-<ref>, autorizado só p/ o dono do pedido). No push, chama onPush() — a
// página refaz o fetch canônico. Reconexão e desistência: `usePushStream`.
//
// O convidado sem login não é dono do canal: o Django devolve 404 e o stream
// nunca abre; ele segue no poll da página.
import { usePushStream } from './usePushStream'

export { BASE_DELAY_MS, CAP_MS, MAX_ATTEMPTS_NEVER_OPENED, STABLE_MS } from './usePushStream'

export function useOrderTrackingStream (
  orderRef: MaybeRefOrGetter<string>,
  onPush: () => void
) {
  const path = () => {
    const ref = toValue(orderRef)
    return ref ? `/sse/pedido/${encodeURIComponent(ref)}` : ''
  }
  // 'order-update' é o event type que o backend emite (shop/handlers/
  // _sse_emitters.py); 'message' cobre o default.
  return usePushStream(path, ['message', 'order-update'], onPush)
}
