// Anota em todo pedido que sai deste app de operador a geração do desbloqueio em que
// ele saiu (`utils/requestDeparture.ts`). Plugin da layer: vale para todos os apps que
// fazem `extends` do kit, e o `useStationLock` descarta sozinho a recusa 403
// `station_locked` de um pedido que o desbloqueio atravessou (#5552).
import { useStationLock } from "../composables/useStationLock";
import { recordRequestDepartures } from "../utils/requestDeparture";

export default defineNuxtPlugin(() => {
  const { mark } = useStationLock();
  recordRequestDepartures(window, mark);
});
