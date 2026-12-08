import { describe, expect, it } from "vitest";
import {
  alertsNote,
  audienceRulesSummary,
  audienceSummary,
  displayHashtag,
  exclusionHint,
  exclusionNotes,
  formatCount,
  hasSavedAudience,
  parseHashtags,
  platformsSummary,
  announcementOutcome,
  shortDateTime,
  vipSummary,
  zeroExplanation,
} from "~/presentation/campaign";
import type { PlatformResult } from "~/types/campaign";

describe("formatCount", () => {
  it("localiza toda ordem de grandeza sem abreviar", () => {
    expect(formatCount(0)).toBe("0");
    expect(formatCount(1)).toBe("1");
    expect(formatCount(999)).toBe("999");
    expect(formatCount(1_000)).toBe("1.000");
    expect(formatCount(99_999)).toBe("99.999");
    expect(formatCount(1_000_000)).toBe("1.000.000");
  });
});

function result(platform: string, status: string): PlatformResult {
  return { platform, label: platform, status, detail: "", url: "" };
}

describe("alertsNote", () => {
  it("separates an empty queue from a queue already served", () => {
    expect(alertsNote({ alerts_count: 0, alerts_notified_count: 0 })).toBe(
      "Ninguém pediu para ser avisado deste produto ainda",
    );
    expect(alertsNote({ alerts_count: 0, alerts_notified_count: 1 })).toBe(
      "A pessoa que pediu aviso deste produto já foi avisada",
    );
    expect(alertsNote({ alerts_count: 0, alerts_notified_count: 4 })).toBe(
      "As 4 pessoas que pediram aviso deste produto já foram avisadas",
    );
  });

  it("stays quiet when the rule did not run or found somebody", () => {
    expect(alertsNote(undefined)).toBe("");
    expect(alertsNote({})).toBe("");
    expect(alertsNote({ alerts_count: 3, alerts_notified_count: 4 })).toBe("");
  });
});

describe("audienceSummary", () => {
  it("lists each source and closes with the deduplicated total", () => {
    expect(
      audienceSummary({
        favorites_count: 12,
        bought_count: 28,
        alerts_count: 3,
        total: 43,
      }),
    ).toBe("12 favoritos, 28 recompraram, 3 alertas = 43 clientes");
  });

  it("uses the backend total instead of summing the parts", () => {
    // Quem favoritou E recomprou é uma pessoa só: somar (12+28) mentiria pra cima.
    expect(
      audienceSummary({ favorites_count: 12, bought_count: 28, total: 30 }),
    ).toBe("12 favoritos, 28 recompraram = 30 clientes");
  });

  it("omits sources that resolved to nobody", () => {
    expect(
      audienceSummary({ favorites_count: 5, alerts_count: 0, total: 5 }),
    ).toBe("5 favoritos = 5 clientes");
  });

  it("says nobody rather than showing a zero", () => {
    expect(audienceSummary({ total: 0 })).toBe(
      "Ninguém para avisar por enquanto",
    );
    expect(audienceSummary(undefined)).toBe("Ninguém para avisar por enquanto");
  });

  it("explains a zero that came from an already-served alert queue", () => {
    // O caso do Pablo: quatro pessoas pediram aviso da Baguette, o estoque voltou e
    // todas foram avisadas. "Ninguém para avisar" era verdade e parecia bug.
    expect(
      audienceSummary({ alerts_count: 0, alerts_notified_count: 4, total: 0 }),
    ).toBe("As 4 pessoas que pediram aviso deste produto já foram avisadas");
  });

  it("agrees in the singular", () => {
    expect(audienceSummary({ alerts_count: 1, total: 1 })).toBe(
      "1 alertas = 1 cliente",
    );
  });

  it("explains a zero that came from people the rules found but the delivery barred", () => {
    // A Baguete Gergelim de 16/09: o gestor favoritou pelo celular, a regra achou 1,
    // e o envio barrou por falta de confirmação de maioridade. O card dizia "ninguém para avisar".
    expect(
      audienceSummary({
        favorites_count: 1,
        total: 0,
        excluded_by_reason: { age_not_declared: 1 },
      }),
    ).toBe(
      "1 favoritos, mas ninguém pôde receber: 1 pessoa sem confirmação de maioridade (feita ao entrar na loja)",
    );
  });

  it("ignores non-numeric summary keys when reading the parts", () => {
    expect(
      audienceSummary({
        favorites_count: 2,
        total: 2,
        degraded_sources: [],
        excluded_by_reason: {},
        policy_version: "marketing-audience-v1",
      }),
    ).toBe("2 favoritos = 2 clientes");
  });

  it("falls back to the bare total when no source is broken out", () => {
    expect(audienceSummary({ total: 7 })).toBe("7 clientes");
  });
});

describe("exclusionNotes", () => {
  // O caso da Baguete Gergelim: 1 favoritou, 0 recebem, e a tela não dizia por quê.
  it("names each reason in the manager's words, singular and plural", () => {
    expect(
      exclusionNotes({ age_not_declared: 1, missing_consent: 2 }),
    ).toEqual([
      "1 pessoa sem confirmação de maioridade (feita ao entrar na loja)",
      "2 pessoas sem consentimento para receber no WhatsApp",
    ]);
    expect(exclusionNotes({ global_optout: 1 })).toEqual([
      "1 pessoa pediu para não receber",
    ]);
    expect(exclusionNotes({ global_optout: 3 })).toEqual([
      "3 pessoas pediram para não receber",
    ]);
    expect(exclusionNotes({ rule_mismatch: 1 })).toEqual([
      "1 pessoa fora do cruzamento (não se encaixa em todas as regras)",
    ]);
  });

  it("never turns a new server reason into silence", () => {
    expect(exclusionNotes({ some_new_gate: 2 })).toEqual([
      "2 pessoas fora por um motivo novo (some_new_gate). Avise quem cuida do sistema",
    ]);
  });

  it("stays quiet on zeros and absence", () => {
    expect(exclusionNotes(undefined)).toEqual([]);
    expect(exclusionNotes({})).toEqual([]);
    expect(exclusionNotes({ missing_consent: 0 })).toEqual([]);
  });
});

describe("exclusionHint", () => {
  it("points to the store only when the customer can fix it there", () => {
    // A maioridade é confirmada ao ENTRAR — a dica não aponta mais para o perfil.
    expect(exclusionHint({ age_not_declared: 1 })).toBe(
      "O cliente resolve isso na loja: a maioridade, ele confirma ao entrar na loja de novo.",
    );
    expect(exclusionHint({ missing_consent: 1 })).toBe(
      "O cliente resolve isso na loja: o WhatsApp, ele liga em Conta › Preferências.",
    );
    expect(exclusionHint({ age_not_declared: 2, missing_consent: 1 })).toBe(
      "O cliente resolve isso na loja: a maioridade, ele confirma ao entrar na loja de novo; o WhatsApp, ele liga em Conta › Preferências.",
    );
    expect(exclusionHint({ age_not_declared: 1 })).not.toContain("Perfil");
    expect(exclusionHint({ global_optout: 1 })).toBe("");
    expect(exclusionHint(undefined)).toBe("");
  });
});

describe("zeroExplanation", () => {
  it("tells 'found nobody' apart from 'found and barred'", () => {
    expect(
      zeroExplanation({
        total: 0,
        empty_selection: false,
        parts: [{ label: "Favoritaram o produto", count: 0 }],
      }),
    ).toBe("Ninguém se encaixa neste público hoje. Nada será enviado.");
    expect(
      zeroExplanation({
        total: 0,
        empty_selection: false,
        parts: [{ label: "Favoritaram o produto", count: 1 }],
      }),
    ).toBe("As regras acharam 1 pessoa, mas ela não pode receber. Nada será enviado.");
    expect(
      zeroExplanation({
        total: 0,
        empty_selection: false,
        parts: [{ label: "Favoritaram o produto", count: 4 }],
      }),
    ).toBe("As regras acharam 4 pessoas, mas nenhuma pode receber. Nada será enviado.");
  });

  it("does not add up parts, because one person can sit in several", () => {
    expect(
      zeroExplanation({
        total: 0,
        empty_selection: false,
        parts: [
          { label: "Etiquetas", count: 2 },
          { label: "Grupo", count: 2 },
        ],
      }),
    ).toBe("As regras acharam gente, mas ninguém pode receber. Nada será enviado.");
  });

  it("says nothing when nothing was chosen or somebody receives", () => {
    expect(zeroExplanation({ total: 0, empty_selection: true, parts: [] })).toBe("");
    expect(
      zeroExplanation({
        total: 2,
        empty_selection: false,
        parts: [{ label: "Etiquetas", count: 2 }],
      }),
    ).toBe("");
  });
});

describe("hasSavedAudience", () => {
  it("needs a rule that picks people, not just a delivery tweak", () => {
    expect(hasSavedAudience({ favorites: true })).toBe(true);
    expect(hasSavedAudience({ tags: ["corredores"] })).toBe(true);
    expect(hasSavedAudience({ vip_first_minutes: 15 })).toBe(false);
    expect(hasSavedAudience({ match: "all", vip_first_minutes: 15 })).toBe(false);
    expect(hasSavedAudience({ tags: [] })).toBe(false);
    expect(hasSavedAudience({ favorites: false })).toBe(false);
    expect(hasSavedAudience({})).toBe(false);
    expect(hasSavedAudience(undefined)).toBe(false);
  });
});

describe("vipSummary", () => {
  it("states the head start", () => {
    expect(vipSummary({ vip_count: 4, vip_delay_minutes: 15 })).toBe(
      "4 VIPs recebem 15 min antes",
    );
  });

  it("stays silent when there is no head start to talk about", () => {
    expect(vipSummary({ vip_count: 4, vip_delay_minutes: 0 })).toBe("");
    expect(vipSummary({ vip_count: 0, vip_delay_minutes: 15 })).toBe("");
    expect(vipSummary(undefined)).toBe("");
  });
});

describe("announcementOutcome", () => {
  it("only calls it published when every platform published", () => {
    expect(
      announcementOutcome([
        result("instagram", "published"),
        result("facebook", "published"),
      ]),
    ).toBe("published");
  });

  it("treats a mixed result as partial, not as success", () => {
    expect(
      announcementOutcome([
        result("instagram", "failed"),
        result("facebook", "published"),
      ]),
    ).toBe("partial");
  });

  it("reports a total failure as failed", () => {
    expect(announcementOutcome([result("instagram", "failed")])).toBe("failed");
  });

  it("counts a WhatsApp-only wave as published once it was sent", () => {
    expect(announcementOutcome([result("whatsapp", "sent")])).toBe("published");
  });

  it("counts a still-queued platform as pending", () => {
    expect(
      announcementOutcome([
        result("instagram", "queued"),
        result("facebook", "pending_manual"),
      ]),
    ).toBe("pending");
  });

  it("treats a announcement with no targeted platform as pending", () => {
    expect(announcementOutcome([])).toBe("pending");
  });
});

describe("hashtags", () => {
  it("reads with a single # no matter how it was stored", () => {
    expect(displayHashtag("padaria")).toBe("#padaria");
    expect(displayHashtag("##padaria")).toBe("#padaria");
    expect(displayHashtag("  ")).toBe("");
  });

  it("parses whatever the gestor pasted", () => {
    expect(parseHashtags("#padaria #fornada")).toEqual(["padaria", "fornada"]);
    expect(parseHashtags("padaria, fornada")).toEqual(["padaria", "fornada"]);
    expect(parseHashtags("  #padaria \n fornada  ")).toEqual([
      "padaria",
      "fornada",
    ]);
    expect(parseHashtags("")).toEqual([]);
  });
});

describe("audienceRulesSummary", () => {
  const labels = {
    priceTiers: { atacado: "Atacado" },
    segments: { loyal_customer: "Cliente fiel" },
  };

  it("spells out the sources in order", () => {
    expect(
      audienceRulesSummary({
        favorites: true,
        alerts: true,
        bought_within_days: 90,
      }),
    ).toBe("Favoritos, alertas, recompra em 90 dias");
  });

  it("appends the VIP head start", () => {
    expect(
      audienceRulesSummary({ favorites: true, vip_first_minutes: 15 }),
    ).toBe("Favoritos, melhores clientes 15 min antes");
  });

  // ⚠️ O resumo conhecia só três das nove regras. Uma campanha para "cliente fiel" ou
  // para o grupo atacado — configurada, funcionando, alcançando gente — aparecia na lista
  // como "sem audiência". Mentia sobre a decisão mais importante da campanha.
  it("spells out the audiences the manager chooses, not only the event ones", () => {
    expect(audienceRulesSummary({ price_tiers: ["atacado"] }, labels)).toBe(
      "Atacado",
    );
    expect(
      audienceRulesSummary({ rfm_segments: ["loyal_customer"] }, labels),
    ).toBe("Cliente fiel");
    expect(audienceRulesSummary({ churn_risk_min: 0.7 })).toBe(
      "Quem está sumindo",
    );
    expect(audienceRulesSummary({ birthday_today: true })).toBe(
      "Aniversariantes de hoje",
    );
  });

  // Somar e cruzar as MESMAS regras alcançam gente diferente, então o resumo não pode
  // desenhar as duas coisas igual.
  it("says when the rules are crossed instead of added", () => {
    const rules = {
      price_tiers: ["atacado"],
      rfm_segments: ["loyal_customer"],
    };
    expect(audienceRulesSummary(rules, labels)).toBe("Atacado, Cliente fiel");
    expect(
      audienceRulesSummary({ ...rules, match: "all" as const }, labels),
    ).toBe("Cruzando Atacado, Cliente fiel");
  });

  it("does not say 'crossed' with a single rule, where it would mean nothing", () => {
    expect(
      audienceRulesSummary({ price_tiers: ["atacado"], match: "all" }, labels),
    ).toBe("Atacado");
  });

  // Rótulo tem dono no servidor (`CustomerGroup.name`, `RFM_SEGMENTS`). Sem mapa, o ref
  // cru é honesto; inventar tradução aqui é o que cria o segundo dono.
  it("falls back to the raw ref instead of inventing a label", () => {
    expect(audienceRulesSummary({ price_tiers: ["atacado"] })).toBe("atacado");
  });

  it("is explicit when the rule notifies nobody directly", () => {
    expect(audienceRulesSummary({})).toBe("Sem público definido");
    expect(audienceRulesSummary(undefined)).toBe("Sem público definido");
  });
});

describe("platformsSummary", () => {
  const labels = {
    instagram: "Instagram",
    google_business: "Google Meu Negócio",
  };

  it("uses the labels and keeps the chosen order", () => {
    expect(platformsSummary(["google_business", "instagram"], labels)).toBe(
      "Google Meu Negócio, Instagram",
    );
  });

  it("falls back to the ref when a label is unknown", () => {
    expect(platformsSummary(["mastodon"], labels)).toBe("mastodon");
  });

  it("says none instead of rendering an empty string", () => {
    expect(platformsSummary([], labels)).toBe("Nenhuma plataforma");
  });
});

describe("shortDateTime", () => {
  it("returns empty for a missing or unparseable date, never Invalid Date", () => {
    expect(shortDateTime("")).toBe("");
    expect(shortDateTime("amanhã")).toBe("");
  });

  it("formats a real ISO timestamp", () => {
    expect(shortDateTime("2026-07-18T07:30:00-03:00")).toMatch(/\d{2}\/\d{2}/);
  });
});
