import type { ComputedRef } from "vue";

import { appScopedKey } from "../../../operator-kit/app/utils/appScopedKey";

type Counts = Record<string, string>;

/** Só texto por SKU: rascunho ilegível ou de outra versão conta como vazio. */
function readCounts(raw: unknown): Counts {
  if (!raw || typeof raw !== "object") return {};
  return Object.fromEntries(Object.entries(raw).filter(([, value]) => typeof value === "string" && value !== ""));
}

/**
 * A contagem do Fim do dia guardada NESTE dispositivo (#6319), como a montagem das
 * Entregas (#4557): recarregar a página não apaga o que já foi contado.
 *
 * Uma chave por balcão, com o dia dentro: a contagem de outro dia é ignorada e a
 * primeira de hoje escreve por cima dela. Some quando o dia fecha, aqui ou em outro
 * dispositivo. O esperado nunca entra aqui: só o que a pessoa digitou.
 */
export function useClosingCountDraft(options: {
  /** O dia que o servidor está fechando (`closing.today`). */
  day: ComputedRef<string>;
  closed: ComputedRef<boolean>;
  terminalRef: string;
  quantities: Counts;
  expired: Counts;
}) {
  const { day, closed, quantities, expired } = options;
  const key = appScopedKey(`closing-count:${options.terminalRef}`, useRuntimeConfig().app.baseURL);

  function restore() {
    if (!day.value || closed.value) return;
    try {
      const draft = JSON.parse(localStorage.getItem(key) || "null") as { day?: unknown; quantities?: unknown; expired?: unknown } | null;
      if (draft?.day !== day.value) return;
      // O que já está na tela (a volta do "Sair") vale mais que o rascunho.
      Object.assign(quantities, { ...readCounts(draft.quantities), ...readCounts(quantities) });
      Object.assign(expired, { ...readCounts(draft.expired), ...readCounts(expired) });
    } catch {
      // silêncio-deliberado: armazenamento negado ou rascunho ilegível, a contagem começa limpa.
    }
  }

  function remember() {
    // Sem a leitura do servidor não se sabe de que dia é: não grava nem apaga.
    if (!day.value) return;
    const counts = { quantities: readCounts(quantities), expired: readCounts(expired) };
    const empty = !Object.keys(counts.quantities).length && !Object.keys(counts.expired).length;
    try {
      if (closed.value || empty) localStorage.removeItem(key);
      else localStorage.setItem(key, JSON.stringify({ day: day.value, ...counts }));
    } catch {
      // silêncio-deliberado: sem armazenamento, a contagem vale enquanto a tela vive.
    }
  }

  // No servidor não há dispositivo: a leitura espera a página montar.
  onMounted(() => {
    restore();
    remember();
    // A tela não troca de dia (`useDayClosing`): o dia só chega depois se a primeira leitura falhou.
    watch(day, restore);
    watch([day, closed, quantities, expired], remember, { deep: true });
  });
}
