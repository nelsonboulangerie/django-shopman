// O volume dos avisos deste dispositivo como estado da tela: todo controle de volume
// (KDS, Gestor, PDV, Central) lê e grava o MESMO valor, e outra aba do mesmo dispositivo
// que mudar o volume aparece aqui pelo evento `storage`. Quem toca lê o valor gravado na
// hora de tocar (`useAlertSound`), então não depende desta tela estar aberta.
import {
  DEVICE_VOLUME_DEFAULT,
  DEVICE_VOLUME_KEY,
  readDeviceVolume,
  writeDeviceVolume,
} from "../utils/deviceVolume";

const shared = ref<number | null>(null);
let listening = false;

export function useDeviceVolume() {
  // Só no navegador: no servidor o volume é o padrão, e quem mostra o número o faz
  // depois de montar (o controle abre num popover ou mora num ClientOnly).
  if (import.meta.client) {
    if (shared.value === null) shared.value = readDeviceVolume();
    if (!listening) {
      listening = true;
      window.addEventListener("storage", (event) => {
        if (event.key === DEVICE_VOLUME_KEY) shared.value = readDeviceVolume();
      });
    }
  }
  const volume = computed(() => shared.value ?? DEVICE_VOLUME_DEFAULT);
  function setVolume(value: number) {
    shared.value = writeDeviceVolume(value);
  }
  return { volume, setVolume };
}
