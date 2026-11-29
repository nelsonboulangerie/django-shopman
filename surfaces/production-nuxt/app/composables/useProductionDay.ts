// Que dia é hoje, à meia-noite (WP-F19, P1-09).
//
// O tablet do chão fica dias aberto. Antes, cada tela calculava "hoje" uma vez, ao
// montar, e às 0h01 a grade seguia dizendo "Hoje, seg 23/11" sobre o dia que já tinha
// acabado; só o Letreiro virava o dia. Agora toda tela pergunta aqui.
//
// - `todayISO` vira sozinho: um tique de 15 s, e de novo quando a tela volta a ficar
//   visível (o tablet que dormiu de madrugada acorda no dia certo).
// - `follow(selected)`: a data que a tela mostra acompanha a virada SE estava em hoje
//   (a regra pura `resolveDayRollover`, a mesma do Letreiro). Quem espiava outro dia
//   continua nele: virar o dia não tira o operador do que ele escolheu ver.
// - O fuso é o da loja (`isoForOffset`), nunca o do dispositivo.
import { computed, getCurrentInstance, onMounted, onUnmounted, readonly, ref, type Ref } from "vue";

import { isoForOffset, resolveDayRollover } from "~/presentation/production";

export const PRODUCTION_DAY_TICK_MS = 15_000;

export function useProductionDay() {
  const todayISO = ref(isoForOffset(0));
  const yesterdayISO = computed(() => isoForOffset(-1, midday(todayISO.value)));
  const followers: Ref<string>[] = [];

  function tick(now: Date = new Date()): void {
    const previous = todayISO.value;
    const next = resolveDayRollover(previous, "", now);
    if (!next.rolled) return;
    for (const selected of followers) {
      selected.value = resolveDayRollover(previous, selected.value, now).selectedDate;
    }
    todayISO.value = next.todayISO;
  }

  function follow(selected: Ref<string>): void {
    followers.push(selected);
  }

  if (getCurrentInstance()) {
    let timer: ReturnType<typeof setInterval> | null = null;
    const onVisible = () => {
      if (document.visibilityState === "visible") tick();
    };
    onMounted(() => {
      tick();
      timer = setInterval(() => tick(), PRODUCTION_DAY_TICK_MS);
      document.addEventListener("visibilitychange", onVisible);
    });
    onUnmounted(() => {
      if (timer) clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    });
  }

  return { todayISO: readonly(todayISO), yesterdayISO, follow, tick };
}

/** 15h UTC do dia ISO: um instante que cai nesse mesmo dia no fuso da loja. */
function midday(iso: string): Date {
  return new Date(`${iso}T15:00:00Z`);
}
