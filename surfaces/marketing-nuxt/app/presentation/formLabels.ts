/**
 * Rótulos acessíveis de formulário do Marketing, numa fonte só.
 *
 * A spec visual consulta os campos pelo nome acessível. Quando o rótulo morava
 * também na spec, renomear no componente quebrava o retrato por um motivo que
 * não era visual (#1513, #2399). Componente e spec importam daqui.
 */
export const MARKETING_FORM_LABELS = {
  announcementBody: "Texto",
  announcementHashtags: "Hashtags",
  dispatchVia: "Disparado via",
  campaignName: "Nome da campanha",
  campaignWhen: "Quando acontecer",
  offerCouponCode: "Código do cupom",
  offerProducts: "Produtos",
  offerValidityPeriod: "Período de validade",
  offerValidityTimes: "Horário de início e fim",
} as const;
