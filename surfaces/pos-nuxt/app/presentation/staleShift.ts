// Presentation: a gaveta que ficou aberta de um dia para o outro.
//
// Fechar o caixa é da gerência; sem ninguém dela no fim do expediente, a gaveta segue
// aberta e as vendas do dia seguinte entram no caixa de ontem. O balcão não para por
// isso (fila de cliente nunca espera o fechamento), mas também não mistura os dias em
// silêncio: o aviso aparece na venda e no Caixa, com o dia e o que fazer, até alguém
// fechar. Quem pode fechar ganha o caminho; quem não pode, a quem chamar.

import type { OperatorScreenAlert } from "../../../operator-kit/app/presentation/screenState";
import { screenNoAction } from "../../../operator-kit/app/presentation/screenState";
import type { POSCashRuntimeProjection } from "~/types/pos";

/** O aviso do caixa de outro dia ainda aberto, ou nada quando a gaveta abriu hoje. */
export function staleShiftAlert(
  runtime: Pick<POSCashRuntimeProjection, "has_open_shift" | "opened_before_today" | "opened_day_display"> | null | undefined,
  options: {
    canCloseShift: boolean;
    /** Já no Caixa: o gesto abre o fechamento aqui mesmo. Fora dele, o link leva ao Caixa com o fechamento aberto. */
    onClose?: () => void;
  },
): OperatorScreenAlert | null {
  if (!runtime?.has_open_shift || runtime.opened_before_today !== true) return null;
  const day = runtime.opened_day_display?.trim() || "";
  const which = day ? `de ${day}` : "de outro dia";
  const base = {
    id: `stale-shift:${day}`,
    color: "warning" as const,
    icon: "i-lucide-calendar-clock",
    title: `O caixa ${which} ainda está aberto.`,
  };
  if (!options.canCloseShift)
    return {
      ...base,
      description: `As vendas de hoje estão entrando no caixa ${which}. Dá para seguir vendendo; chame a gerência para contar a gaveta e fechar esse caixa.`,
      noAction: screenNoAction("fechar o caixa é da gerência"),
    };
  const label = `Fechar o caixa ${which}`;
  const onClose = options.onClose;
  return {
    ...base,
    description: "As vendas de hoje estão entrando nele. Conte a gaveta e feche esse caixa; depois abra o caixa de hoje.",
    action: onClose ? { label, onSelect: () => onClose() } : { label, to: "/session?close=1" },
  };
}
