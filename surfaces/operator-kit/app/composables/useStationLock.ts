import { isStationLockedError } from "../utils/httpError";
import { departureOf } from "../utils/requestDeparture";

/**
 * O cadeado visto pelo SERVIDOR — estado puro, sem I/O.
 *
 * A tela deriva `locked` da sessão do operador, que só é relida em poll ou ação.
 * Entre o instante em que o servidor tranca a estação e o instante em que o
 * cliente descobre, tudo continua montado enquanto cada leitura volta 403: no PDV
 * isso desenhava um quadro de comandas VAZIO, que no balcão se lê como "as
 * comandas sumiram". Um 403 `station_locked` é a informação mais nova que existe
 * sobre o cadeado, e levanta esta bandeira na hora.
 *
 * Vive separado do `useOperatorLock` porque é só estado: o transporte de comandos
 * e a leitura da Projection precisam ERGUER a bandeira sem arrastar junto o fetch
 * da sessão. Quem compõe as duas coisas é o `useOperatorLock`.
 *
 * O desbloqueio vence as respostas que ele atravessou. Um pedido que saiu com a
 * estação travada volta 403 mesmo quando a resposta chega depois do PIN aceito
 * (J10 do run 50348099859: desbloqueio de 11885 a 11954 ms, gravação da comanda
 * saindo a 11934 ms e voltando 403 a 11956 ms), e essa resposta velha erguia a
 * bandeira que o desbloqueio tinha acabado de abaixar: a tela voltava ao PIN com
 * a pessoa já identificada. Cada desbloqueio abre uma geração nova, e a recusa de um
 * pedido de geração anterior é descartada. A geração da saída vem do próprio erro: o
 * plugin da layer a anota em todo pedido (`utils/requestDeparture.ts`, #5552).
 */
export function useStationLock() {
  const denied = useState("operator-lock-denied", () => false);
  const unlocks = useState("operator-lock-unlocks", () => 0);

  /** A geração do desbloqueio em que o pedido sai. Guarde antes do fetch. */
  function mark(): number {
    return unlocks.value;
  }

  /**
   * Marca a estação travada se o erro for a recusa do servidor. A recusa de um
   * pedido que saiu antes do último desbloqueio é descartada: ela fala de um cadeado
   * que já abriu. A saída é `since` (o `mark()` de quem já a guardou) ou a que o kit
   * anotou no pedido do erro; sem nenhuma das duas (leitura do SSR), ergue.
   */
  function flagIfStationLocked(error: unknown, since?: number): boolean {
    if (!isStationLockedError(error)) return false;
    const departure = since ?? departureOf(error);
    if (departure !== undefined && departure !== unlocks.value) return false;
    denied.value = true;
    return true;
  }

  /** Abaixa a bandeira (desbloqueio bem-sucedido) e abre a geração nova. */
  function clear(): void {
    denied.value = false;
    unlocks.value += 1;
  }

  return { denied, mark, flagIfStationLocked, clear };
}
