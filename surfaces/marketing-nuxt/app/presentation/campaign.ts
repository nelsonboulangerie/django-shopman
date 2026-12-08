// Apresentação pura do Marketing — sem Vue, sem fetch, sem Date.now() implícito.
// Traduz o contrato da projection para o que o gestor lê no card.
//
// Regra que vale para todo este arquivo: número que o backend não mandou não
// se inventa. Audiência vazia é resposta normal (ninguém opt-in ainda), e a
// frase precisa dizer isso em vez de fingir alcance.

import type {
  AudienceRules,
  PlatformResult,
} from "~/types/campaign";
import { formatDateClock } from "../../../operator-kit/app/presentation/clock";

/** Rótulos das origens de audiência, na ordem em que a frase os lê. */
const AUDIENCE_LABELS: ReadonlyArray<readonly [string, string]> = [
  ["favorites_count", "favoritos"],
  ["bought_count", "recompraram"],
  ["alerts_count", "alertas"],
];

const PT_BR_INTEGER = new Intl.NumberFormat("pt-BR", {
  maximumFractionDigits: 0,
});

/** Inteiro operacional localizado sem abreviar nem esconder ordem de grandeza. */
export function formatCount(value: number): string {
  return PT_BR_INTEGER.format(Number.isFinite(value) ? value : 0);
}

/**
 * "12 favoritos, 28 recompraram, 3 alertas = 43 clientes".
 *
 * O total vem do backend (já deduplicado por telefone), NÃO da soma das partes:
 * quem favoritou e também recomprou é uma pessoa só, e somar mentiria pra cima.
 */
export function audienceSummary(
  audience: Record<string, unknown> | undefined,
): string {
  const raw = audience ?? {};
  const counts: Record<string, number> = {};
  for (const [key, value] of Object.entries(raw))
    if (typeof value === "number") counts[key] = value;
  const parts = AUDIENCE_LABELS.filter(([key]) => (counts[key] ?? 0) > 0).map(
    ([key, label]) => `${formatCount(counts[key] ?? 0)} ${label}`,
  );
  const total = counts.total ?? 0;

  if (total === 0) {
    // Achou gente e barrou no envio: o card diz quem e por quê, senão "ninguém para
    // avisar" ao lado de "1 favoritos" parece contradição.
    const excluded = raw.excluded_by_reason;
    const notes = exclusionNotes(
      excluded && typeof excluded === "object"
        ? (excluded as Record<string, number>)
        : undefined,
    );
    if (parts.length && notes.length)
      return `${parts.join(", ")}, mas ninguém pôde receber: ${notes.join("; ")}`;
    return alertsNote(counts) || "Ninguém para avisar por enquanto";
  }
  if (parts.length === 0)
    return `${formatCount(total)} ${total === 1 ? "cliente" : "clientes"}`;
  return `${parts.join(", ")} = ${formatCount(total)} ${total === 1 ? "cliente" : "clientes"}`;
}

/**
 * Por que a fila de "me avise" deste produto está vazia — em uma frase.
 *
 * ⚠️ O gestor abriu o Marketing, leu "ninguém para avisar" na Baguette e achou que o
 * sistema tinha perdido a inscrição que o pai dele acabara de fazer. Não tinha: a
 * inscrição existia, o estoque voltou 7 minutos depois, o aviso saiu e a linha foi
 * consumida. A conta estava certa e a tela, muda — e tela muda com número surpreendente
 * é indistinguível de tela quebrada.
 *
 * Fala só do pedaço "alertas", nunca do total: com outras regras ligadas o total tem
 * outros donos, e uma frase sobre a fila de avisos continua verdadeira ao lado deles.
 *
 * Vazio quando a regra `alerts` nem rodou (sem produto no evento, ou desligada) ou
 * quando ela achou alguém — só o zero precisa de voz.
 */
export function alertsNote(
  counts: { alerts_count?: number; alerts_notified_count?: number } | undefined,
): string {
  const pending = counts?.alerts_count;
  if (pending === undefined || pending > 0) return "";
  const already = counts?.alerts_notified_count ?? 0;
  if (already === 1)
    return "A pessoa que pediu aviso deste produto já foi avisada";
  if (already > 1)
    return `As ${already} pessoas que pediram aviso deste produto já foram avisadas`;
  return "Ninguém pediu para ser avisado deste produto ainda";
}

/**
 * Por que alguém que as regras ACHARAM não recebe — um motivo por linha, na voz do gestor.
 *
 * ⚠️ O caso da Baguete Gergelim, de novo, com outra causa: o Pablo favoritou o produto
 * pelo celular, abriu o Marketing e leu "0 pessoas recebem — ninguém se encaixa". A regra
 * tinha achado 1 pessoa; o envio a excluiu por falta de confirmação de maioridade (sem
 * ela não há marketing direto; a loja a colhe ao ENTRAR, não pede data de nascimento) e
 * por falta de consentimento de WhatsApp. O backend mandava
 * `excluded_by_reason` desde sempre; a tela é que não lia. Zero calado com 1 achado é
 * indistinguível de tela quebrada.
 *
 * Chaves são as do resolvedor (`services/audience.py`); chave desconhecida vira uma linha
 * genérica em vez de sumir, porque motivo novo no servidor não pode virar silêncio aqui.
 */
const EXCLUSION_LABELS: ReadonlyArray<readonly [string, string]> = [
  ["age_not_declared", "sem confirmação de maioridade (feita ao entrar na loja)"],
  ["known_minor", "com menos de 18 anos"],
  ["missing_consent", "sem consentimento para receber no WhatsApp"],
  ["global_optout", "pediram para não receber"],
  ["consent_unavailable", "com consentimento que não pôde ser conferido agora"],
  ["rule_mismatch", "fora do cruzamento (não se encaixam em todas as regras)"],
  ["invalid_contact", "com telefone que não serve para WhatsApp"],
  [
    "outside_exclusive_groups",
    "fora do grupo que tem esta campanha como exclusiva",
  ],
];

export function exclusionNotes(
  excluded: Record<string, number> | undefined,
): string[] {
  const counts = excluded ?? {};
  const known = EXCLUSION_LABELS.filter(([key]) => (counts[key] ?? 0) > 0).map(
    ([key, label]) => sentence(counts[key] ?? 0, label),
  );
  const unknown = Object.keys(counts)
    .filter((key) => (counts[key] ?? 0) > 0 && !EXCLUSION_LABELS.some(([k]) => k === key))
    .sort()
    // A chave crua é inglês do backend e não diz nada ao gestor. Ela fica — é o
    // escape que permite descobrir um motivo novo —, mas com a frase que diz o
    // que ela é e o que fazer com ela.
    .map((key) =>
      sentence(
        counts[key] ?? 0,
        `fora por um motivo novo (${key}). Avise quem cuida do sistema`,
      ),
    );
  return [...known, ...unknown];
}

function sentence(count: number, label: string): string {
  const people = count === 1 ? "pessoa" : "pessoas";
  // "1 pessoa pediram" não existe: o rótulo no plural se ajusta ao singular.
  const agreed =
    count === 1 ? label.replace(/^pediram /, "pediu ").replace(/se encaixam/, "se encaixa") : label;
  return `${formatCount(count)} ${people} ${agreed}`;
}

/** Onde o cliente conserta o que o deixou de fora — só quando há o que consertar. */
export function exclusionHint(
  excluded: Record<string, number> | undefined,
): string {
  const counts = excluded ?? {};
  const fixes: string[] = [];
  // A maioridade é confirmada ao ENTRAR na loja (toda porta carimba o cadastro);
  // quem entrou antes dessa regra ganha a confirmação no próximo login.
  if ((counts.age_not_declared ?? 0) > 0) fixes.push("a maioridade, ele confirma ao entrar na loja de novo");
  if ((counts.missing_consent ?? 0) > 0) fixes.push("o WhatsApp, ele liga em Conta › Preferências");
  if (fixes.length === 0) return "";
  return `O cliente resolve isso na loja: ${fixes.join("; ")}.`;
}

/**
 * A frase do zero, dita pelo que ACONTECEU: nada achado é uma coisa; achado e barrado no
 * envio é outra, e o gestor precisa saber qual das duas está lendo.
 */
export function zeroExplanation(count: {
  total: number;
  empty_selection: boolean;
  parts: { label: string; count: number }[];
}): string {
  if (count.empty_selection || count.total > 0) return "";
  const found = count.parts.filter((part) => part.count > 0);
  if (found.length === 0)
    return "Ninguém se encaixa neste público hoje. Nada será enviado.";
  // Uma regra só: o número é exato. Mais de uma: a mesma pessoa pode estar em várias, e
  // somar mentiria pra cima — a lista de parcelas logo abaixo conta cada uma.
  if (found.length === 1) {
    const n = found[0]!.count;
    return n === 1
      ? "As regras acharam 1 pessoa, mas ela não pode receber. Nada será enviado."
      : `As regras acharam ${formatCount(n)} pessoas, mas nenhuma pode receber. Nada será enviado.`;
  }
  return "As regras acharam gente, mas ninguém pode receber. Nada será enviado.";
}

/** Chaves que só AJUSTAM a entrega; sozinhas não escolhem ninguém. */
const DELIVERY_ONLY_RULE_KEYS = new Set([
  "match",
  "vip_first_minutes",
  "preferred_hour_window_hours",
]);

/** A campanha tem alguma regra que escolhe gente? (`{ vip_first_minutes: 15 }` não tem.) */
export function hasSavedAudience(rules: AudienceRules | undefined): boolean {
  return Object.entries(rules ?? {}).some(
    ([key, value]) =>
      !DELIVERY_ONLY_RULE_KEYS.has(key) &&
      value !== undefined &&
      value !== null &&
      value !== false &&
      value !== "" &&
      !(Array.isArray(value) && value.length === 0),
  );
}

/** Quantos VIPs recebem antes, e com quanto de vantagem. */
export function vipSummary(
  audience: Record<string, number> | undefined,
): string {
  const counts = audience ?? {};
  const vips = counts.vip_count ?? 0;
  const delay = counts.vip_delay_minutes ?? 0;
  if (vips === 0 || delay === 0) return "";
  return `${formatCount(vips)} ${vips === 1 ? "VIP recebe" : "VIPs recebem"} ${delay} min antes`;
}

const PLATFORM_ICONS: Record<string, string> = {
  instagram: "lucide:instagram",
  facebook: "lucide:facebook",
  google_business: "lucide:map-pin",
  whatsapp: "lucide:message-circle",
};

export function platformIcon(platform: string): string {
  return PLATFORM_ICONS[platform] ?? "lucide:share-2";
}

/**
 * Um announcement "deu certo"? Só quando TODAS as plataformas alvejadas publicaram.
 *
 * Parcial não é sucesso: se o Google saiu e o Instagram falhou, o gestor
 * precisa ver isso como pendência, não como pronto.
 */
export function announcementOutcome(
  results: PlatformResult[],
): "published" | "partial" | "failed" | "pending" {
  if (results.length === 0) return "pending";
  // `sent` conta como saída: é o "publicado" do WhatsApp.
  const published = results.filter((r) =>
    ["published", "sent", "confirmed"].includes(r.status),
  ).length;
  const failed = results.filter((r) =>
    [
      "failed",
      "partial",
      "failed_retryable",
      "failed_final",
      "unknown",
    ].includes(r.status),
  ).length;

  if (published === results.length) return "published";
  if (failed === results.length) return "failed";
  if (published > 0 || failed > 0) return "partial";
  return "pending";
}

/** Hashtags são guardadas limpas; o "#" é da leitura, não do dado. */
export function displayHashtag(tag: string): string {
  const clean = tag.trim().replace(/^#+/, "");
  return clean ? `#${clean}` : "";
}

/** Texto colado do gestor vira lista de tags — aceita "#a #b", "a, b" e quebras. */
export function parseHashtags(raw: string): string[] {
  return raw
    .split(/[\s,]+/)
    .map((tag) => tag.trim().replace(/^#+/, ""))
    .filter(Boolean);
}

/** Frase do resumo de público: "Favoritos, alertas, recompra em 90 dias".
 *
 *  ⚠️ Conhecia só três das nove regras. Uma campanha para "leais" ou para o grupo
 *  atacado — configurada, funcionando, alcançando gente — aparecia na lista como "Sem
 *  audiência direta". O resumo mentia justamente sobre a decisão mais importante da
 *  campanha, e o gestor não tinha por que desconfiar dele.
 */
export function audienceRulesSummary(
  rules: AudienceRules | undefined,
  labels: AudienceLabels = {},
): string {
  // `fixed` = frase nossa (copy de UI, começa com maiúscula quando abre o resumo);
  // o resto é rótulo/ref vindo de dados, que fica exatamente como veio.
  const parts: { text: string; fixed: boolean }[] = [];
  if (rules?.favorites) parts.push({ text: "favoritos", fixed: true });
  if (rules?.alerts) parts.push({ text: "alertas", fixed: true });
  if (rules?.bought_within_days) {
    parts.push({
      text: `recompra em ${rules.bought_within_days} dias`,
      fixed: true,
    });
  }
  if (rules?.price_tiers?.length) {
    parts.push({
      text: named(rules.price_tiers, labels.priceTiers),
      fixed: false,
    });
  }
  if (rules?.tags?.length)
    parts.push({ text: named(rules.tags, labels.tags), fixed: false });
  if (rules?.rfm_segments?.length) {
    parts.push({
      text: named(rules.rfm_segments, labels.segments),
      fixed: false,
    });
  }
  if (rules?.churn_risk_min)
    parts.push({ text: "quem está sumindo", fixed: true });
  if (rules?.birthday_today)
    parts.push({ text: "aniversariantes de hoje", fixed: true });
  if (parts.length === 0) return "Sem público definido";

  // "Cruzando" primeiro, porque muda o SENTIDO do que vem depois: a mesma lista de
  // regras alcança gente diferente somada e cruzada.
  const prefix = rules?.match === "all" && parts.length > 1 ? "cruzando " : "";
  const vip = rules?.vip_first_minutes;
  const suffix = vip ? `, melhores clientes ${vip} min antes` : "";
  const summary = prefix + parts.map((part) => part.text).join(", ") + suffix;
  // Sentence case só quando a abertura é copy nossa; rótulo de dado não se reescreve.
  if (!prefix && !parts[0]!.fixed) return summary;
  return summary.charAt(0).toUpperCase() + summary.slice(1);
}

/** Rótulos vindos do servidor. Grupo (`PriceTier`) e segmento têm dono no guestman
 *  (`PriceTier.name`, `RFM_SEGMENTS`), e a projection já os entrega em
 *  `options.price_tiers` / `options.rfm_segments`.
 *
 *  ⚠️ Traduzi esses refs à mão aqui por um instante, e o mapa saiu com quatro segmentos
 *  que este sistema não tem (`potential_loyalist`, `new_customer`, `cant_lose`,
 *  `hibernating` — o vocabulário real tem seis e está em `insights/models.py:15`). É a
 *  demonstração do risco: cópia de vocabulário não avisa quando divergir.
 */
export type AudienceLabels = {
  priceTiers?: Record<string, string>;
  tags?: Record<string, string>;
  segments?: Record<string, string>;
};

/** Refs em rótulos, na ordem escolhida. Ref sem rótulo conhecido volta como veio. */
function named(
  refs: string[],
  labels: Record<string, string> | undefined,
): string {
  return refs.map((ref) => labels?.[ref] ?? ref).join(", ");
}

/** Plataformas que publicam no mural: quem vê não é escolhido, então nunca é exclusivo.
 *  A fonte é a capacidade do servidor (`delivery_kind`); o conjunto fixo só cobre a
 *  tela antes de as capacidades chegarem. */
const PUBLICATION_PLATFORMS = new Set(["instagram", "facebook", "google_business"]);

export function publicationPlatforms(
  platforms: string[],
  deliveryKinds: Record<string, string | undefined> = {},
): string[] {
  return platforms.filter((platform) =>
    deliveryKinds[platform]
      ? deliveryKinds[platform] === "publication"
      : PUBLICATION_PLATFORMS.has(platform),
  );
}

/** "Só para Equipe, Aliança Francesa" — ou vazio quando a campanha não é exclusiva. */
export function exclusiveSummary(
  tiers: string[] | undefined,
  labels: Record<string, string> | undefined,
): string {
  return tiers?.length ? `Só para ${named(tiers, labels)}` : "";
}

/** `Choice[]` (como a projection entrega) em mapa ref → rótulo. */
export function choiceLabels(
  choices: { value: string; label: string }[] | undefined,
) {
  return Object.fromEntries((choices ?? []).map((c) => [c.value, c.label]));
}

/** "Instagram, Google Meu Negócio" a partir dos refs, na ordem escolhida. */
export function platformsSummary(
  platforms: string[],
  labels: Record<string, string>,
): string {
  if (platforms.length === 0) return "Nenhuma plataforma";
  return platforms.map((ref) => labels[ref] ?? ref).join(", ");
}

/** Hora local curta ("18/07, 7h30"). ISO vazio → string vazia, sem "Invalid Date". */
export function shortDateTime(iso: string): string {
  if (!iso) return "";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return "";
  return formatDateClock(parsed, { day: "2-digit", month: "2-digit" });
}
