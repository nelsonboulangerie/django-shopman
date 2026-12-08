// O selo de conexão do cabeçalho da Produção (WP-F15, P1-17): "Ao vivo" só onde é
// verdade. O tom e o texto são os do `OperatorLiveStatus` do kit:
//
//   sem dado nenhum, a leitura falhou   off   "Sem conexão"
//   com dado, a última leitura falhou   late  "Sem atualizar"
//   canal da Produção aberto            live  "Ao vivo"
//   canal fechado ou ainda abrindo      calm  "Atualiza sozinho a cada 30 s"
//   tela sem canal que relê sozinha     calm  "Atualiza sozinho a cada 5 min" (Timers)
//   tela sem canal nem releitura        calm  "Não atualiza sozinha" (Relatórios)
//
// "Ao vivo" só com o canal declarado e aberto: a tela que não declara o tempo real
// (`realtime` ausente) não tem canal, e o selo diz o que ela faz (#3670).
import type { ProductionRealtime } from "~/composables/useProductionLive";
import {
  SCREEN_STATE_RETRY_LABEL,
  type OperatorScreenAlert,
} from "../../../operator-kit/app/presentation/screenState";

export type LiveSealTone = "live" | "calm" | "late" | "off";

export interface LiveSeal {
  tone: LiveSealTone;
  label: string;
  shortLabel: string;
  detail: string;
}

export function productionLiveSeal(opts: {
  stale: boolean;
  offline?: boolean;
  realtime?: ProductionRealtime | null;
  pollMs?: number | null;
}): LiveSeal {
  if (opts.offline) {
    return {
      tone: "off",
      label: "Sem conexão",
      shortLabel: "",
      detail: "A leitura falhou e a tela tenta de novo sozinha.",
    };
  }
  if (opts.stale) {
    return {
      tone: "late",
      label: "Sem atualizar",
      shortLabel: "",
      detail: "A última leitura falhou: a tela mostra o que tinha.",
    };
  }
  if (opts.realtime === "live") {
    return { tone: "live", label: "Ao vivo", shortLabel: "", detail: "" };
  }
  // Sem canal, a cadência é só a que a tela declara; com o canal caído, o poll de
  // reserva (30 s se a tela não disser). Cadência que não é positiva não existe:
  // o selo diz que a tela não relê sozinha, nunca "a cada 0 s".
  const pollMs = opts.realtime == null ? opts.pollMs : (opts.pollMs ?? 30_000);
  if (pollMs == null || !Number.isFinite(pollMs) || pollMs <= 0) {
    return {
      tone: "calm",
      label: "Não atualiza sozinha",
      shortLabel: "",
      detail: "Para ler de novo, use Atualizar no menu da tela.",
    };
  }
  const every = cadence(pollMs);
  return {
    tone: "calm",
    label: `Atualiza sozinho a cada ${every}`,
    shortLabel: `A cada ${every}`,
    detail:
      opts.realtime == null
        ? "A tela lê de novo nesse intervalo."
        : "O aviso imediato dos lotes está fora; a tela lê de novo nesse intervalo.",
  };
}

/** "30 s", "60 s", "90 s"; em minutos só o que passa de 60 s e é minuto inteiro ("5 min"). */
function cadence(pollMs: number): string {
  if (pollMs > 60_000 && pollMs % 60_000 === 0) return `${pollMs / 60_000} min`;
  return `${Math.max(1, Math.round(pollMs / 1000))} s`;
}

/**
 * O aviso de dado velho (P2-07): a última leitura falhou e a tela segue mostrando a
 * anterior. Mora nos `alerts` do `OperatorPageHeader` (com X, e volta enquanto a causa
 * durar), nunca numa pílula solta, e traz a saída: ler de novo agora.
 */
export function staleReadAlert(
  what: string,
  retry: () => unknown,
  description = "",
): OperatorScreenAlert {
  return {
    id: "stale-read",
    color: "warning",
    icon: "i-lucide-wifi-off",
    title: `Sem atualizar: a tela mostra ${what} da última leitura`,
    ...(description ? { description } : {}),
    action: { label: SCREEN_STATE_RETRY_LABEL, onSelect: () => void retry() },
  };
}
