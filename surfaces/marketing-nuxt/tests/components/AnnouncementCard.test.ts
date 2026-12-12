import { flushPromises, mount } from "@vue/test-utils";
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import {
  afterEach,
  beforeAll,
  beforeEach,
  describe,
  expect,
  it,
  vi,
} from "vitest";
import AnnouncementCard from "~/components/AnnouncementCard.vue";
import AnnouncementPreview from "~/components/AnnouncementPreview.vue";
import DraftRecoveryNotice from "~/components/DraftRecoveryNotice.vue";
import GoogleBusinessPostOptions from "~/components/GoogleBusinessPostOptions.vue";
import type { Announcement } from "~/types/campaign";
import { installMemoryLocalStorage } from "../support/localStorage";

// Sem runtime Nuxt: os auto-imports viram globais e o Icon vira stub.
beforeAll(() => {
  Object.assign(globalThis, {
    computed,
    flagMarketingSessionError: () => false,
    httpErrorMessage: (_error: unknown, fallback: string) => fallback,
    onBeforeUnmount,
    onMounted,
    ref,
    watch,
  });
  installMemoryLocalStorage();
});

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-07-18T12:00:00Z"));
  window.localStorage.clear();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const PLATFORMS = [
  { value: "instagram", label: "Instagram" },
  { value: "google_business", label: "Google Meu Negócio" },
  { value: "whatsapp", label: "WhatsApp" },
];

function makeAnnouncement(over: Partial<Announcement> = {}): Announcement {
  return {
    pk: 7,
    version: 1,
    status: "pending_review",
    status_label: "aguardando aprovação",
    body: "Croissant disponível a partir das 10h",
    image_url: "",
    hashtags: ["padaria"],
    link: "/p/croissant",
    platforms: ["instagram"],
    audience: { favorites_count: 12, alerts_count: 3, total: 15 },
    audience_total: 15,
    platform_results: [],
    trigger: "production_finished",
    trigger_label: "Produção concluída",
    rule_name: "Lote de pães",
    template_name: "Lote",
    sku: "CRO-001",
    created_at: "2026-07-18T07:00:00-03:00",
    expires_at: "",
    expires_in_minutes: 20,
    published_at: "",
    approved_by: "",
    rejected_by: "",
    rejected_reason: "",
    scheduled_for: "",
    ai_suggestion_enabled: false,
    ...over,
  };
}

function mountCard(
  announcement: Announcement,
  draftOwner = "",
  shopTimezone = "America/Sao_Paulo",
  aiAssistAvailable = false,
  quietHoursSuspendedForLocalSimulation = false,
  extra: Record<string, unknown> = {},
) {
  return mount(AnnouncementCard, {
    props: {
      announcement,
      platformOptions: PLATFORMS,
      draftOwner,
      shopTimezone,
      aiAssistAvailable,
      quietHoursSuspendedForLocalSimulation,
      ...extra,
    },
    global: {
      components: { DraftRecoveryNotice, GoogleBusinessPostOptions },
      stubs: { Icon: true, NuxtLink: true },
    },
  });
}

describe("AnnouncementCard", () => {
  // V6-MKT (v4): o nome da ocasião e o prazo moram no cabeçalho da página (o prazo em
  // âmbar); o cartão abre pela origem do texto e mostra o público por extenso.
  it("abre pela origem do texto e mostra o público, sem repetir o prazo", () => {
    const text = mountCard(
      makeAnnouncement({ platforms: ["whatsapp"] }),
    ).text();
    expect(text).toContain("Rascunho do modelo: Lote");
    expect(text).toContain("12 favoritos, 3 alertas = 15 clientes");
    expect(text).not.toContain("Expira em");
  });

  // ⚠️ O cabeçalho mostrava o SKU em monoespaçado e a foto dizia "Foto de CRO-001".
  // O gestor fala o nome do produto; o código só quando o catálogo não deu nome.
  it("mostra o nome do produto no lugar do SKU quando o catálogo o dá", () => {
    const wrapper = mountCard(
      makeAnnouncement({ image_url: "/media/croissant.jpg" }),
      "",
      "America/Sao_Paulo",
      false,
      false,
      {
        productOptions: [{ value: "CRO-001", label: "Croissant de manteiga" }],
      },
    );

    expect(wrapper.text()).not.toContain("CRO-001");
    expect(wrapper.get("img").attributes("alt")).toBe(
      "Foto de Croissant de manteiga",
    );
  });

  it("cai no SKU só quando não há rótulo", () => {
    const wrapper = mountCard(makeAnnouncement({ image_url: "/media/c.jpg" }));

    expect(wrapper.get("img").attributes("alt")).toBe("Foto de CRO-001");
  });

  // ⚠️ As plataformas apareciam iguais e a recusa só vinha no comprovante. Aprovar
  // continua possível: a pré-condição é de publicar, e o gestor fica sabendo AGORA.
  it("conta antes de aprovar onde o anúncio não vai sair", async () => {
    const wrapper = mountCard(
      makeAnnouncement({ platforms: ["instagram"] }),
      "",
      "America/Sao_Paulo",
      false,
      false,
      {
        platformReadiness: [
          {
            platform: "instagram",
            state: "blocked",
            ready: false,
            reason:
              "A integração existe, mas está sem credencial neste ambiente.",
            limitation: "",
            source_status: "live",
          },
          {
            platform: "whatsapp",
            state: "degraded",
            ready: true,
            reason: "",
            limitation: "Sem fila segura, o envio é um por vez.",
            source_status: "live",
          },
        ],
      },
    );
    const text = wrapper.text();

    // Uma linha por plataforma (v4): o aviso fica embaixo do nome, e uma frase só
    // resume o porquê para todas.
    const blocked = wrapper.find('[data-readiness="blocked"]').text();
    expect(blocked).toContain("Instagram");
    expect(blocked).toContain("não publica");
    const limited = wrapper.find('[data-readiness="limited"]').text();
    expect(limited).toContain("WhatsApp");
    expect(limited).toContain("limitada");
    expect(wrapper.get("[data-review-readiness]").text()).toContain("Instagram");
    expect(text).not.toContain("um por vez");

    const publishNow = wrapper.get("[data-testid=publish-now]");
    expect((publishNow.element as HTMLButtonElement).disabled).toBe(false);
    await publishNow.trigger("click");
    expect(wrapper.emitted("approve")).toHaveLength(1);
  });

  it("does not present a contact audience as recipient of a public post", () => {
    const text = mountCard(
      makeAnnouncement({ platforms: ["instagram"] }),
    ).text();

    expect(text).toContain("Postagem pública. Não escolhe contatos.");
    // "Publicação" é o termo do ciclo anterior; o nome do resultado público é POSTAGEM.
    expect(text).not.toContain("Publicação");
    expect(text).not.toContain("12 favoritos, 3 alertas = 15 clientes");
  });

  it("a decisão desta tela é binária e não promete o disparo", () => {
    // Este botão NÃO dispara: leva à caixa, onde o botão final se chama pelo ato
    // (Enviar/Publicar/Disparar/Agendar). Ele também não muda de nome com o destino —
    // quem carrega o destino é a caixa. E "Recusar" vem ANTES, pedido do dono.
    for (const platforms of [
      ["instagram", "whatsapp"],
      ["whatsapp"],
      ["instagram"],
    ]) {
      const wrapper = mountCard(makeAnnouncement({ platforms }));
      const action = wrapper.get("[data-testid=publish-now]");
      expect(action.text()).toContain("Continuar");
      expect(action.text()).not.toContain("agora");
      const rotulos = wrapper
        .findAll("button")
        .map((b) => b.text())
        .filter((t) => t === "Recusar" || t === "Continuar");
      expect(rotulos).toEqual(["Recusar", "Continuar"]);
    }
  });

  it("pre-selects exactly the platforms the rule chose", () => {
    const wrapper = mountCard(
      makeAnnouncement({ platforms: ["instagram", "whatsapp"] }),
    );
    // Uma linha por plataforma com a chave (v4): o estado vive em `aria-checked`.
    const checked = wrapper
      .findAll('[role="switch"]')
      .filter((chip) => chip.attributes("aria-checked") === "true");
    expect(checked).toHaveLength(2);
  });

  it("sends the edited text and platforms together with the approval", async () => {
    // Um request só: salvar e publicar em duas chamadas abriria a janela de
    // publicar a versão anterior.
    const wrapper = mountCard(makeAnnouncement());
    await wrapper.find("textarea").setValue("Texto revisado");
    await wrapper.find("input[type=text]").setValue("#paes #fornada");
    await wrapper.get("[data-testid=publish-now]").trigger("click");

    expect(wrapper.emitted("approve")).toBeTruthy();
    const [pk, edits] = wrapper.emitted("approve")![0] as [
      number,
      Record<string, unknown>,
    ];
    expect(pk).toBe(7);
    expect(edits.body).toBe("Texto revisado");
    expect(edits.hashtags).toEqual(["paes", "fornada"]);
    expect(edits.platforms).toEqual(["instagram"]);
    expect(wrapper.emitted("approve")![0]![2]).toBe("now");
  });

  it("a prévia da revisão pede o anúncio gravado com as mesmas edições da aprovação", async () => {
    // Sem `announcement`, o servidor caía na prévia do formulário e inventava um produto
    // de exemplo (com link) para um anúncio que não tinha produto — medido em 25/09/2026.
    const fetch = vi.fn().mockReturnValue(new Promise(() => {}));
    vi.stubGlobal("$fetch", fetch);
    const wrapper = mount(AnnouncementCard, {
      props: {
        announcement: makeAnnouncement({ sku: "" }),
        platformOptions: PLATFORMS,
        draftOwner: "",
        shopTimezone: "America/Sao_Paulo",
        aiAssistAvailable: false,
        quietHoursSuspendedForLocalSimulation: false,
      },
      global: {
        components: { AnnouncementPreview, DraftRecoveryNotice },
        stubs: {
          AnnouncementSimulatedPreview: true,
          Icon: true,
          NuxtLink: true,
        },
      },
    });
    // A prévia fica recolhida (v4): abre no "Ver como fica em cada plataforma".
    await wrapper.get("[data-review-preview-toggle]").trigger("click");
    await wrapper.find("textarea").setValue("Texto revisado");
    await wrapper.find("input[type=text]").setValue("#paes #fornada");
    await vi.advanceTimersByTimeAsync(400);

    const previews = fetch.mock.calls.filter(
      ([url]) => url === "/api/v1/backstage/marketing/preview/",
    );
    expect(previews.at(-1)![1].body).toEqual({
      announcement: 7,
      body: "Texto revisado",
      hashtags: ["paes", "fornada"],
      platforms: ["instagram"],
    });
    wrapper.unmount();
  });

  it("refuses to publish an empty announcement", async () => {
    const wrapper = mountCard(makeAnnouncement());
    await wrapper.find("textarea").setValue("   ");
    const publish = wrapper.get("[data-testid=publish-now]");

    expect((publish.element as HTMLButtonElement).disabled).toBe(true);
    await publish.trigger("click");
    expect(wrapper.emitted("approve")).toBeFalsy();
  });

  it("refuses to publish with no platform selected", async () => {
    const wrapper = mountCard(makeAnnouncement({ platforms: [] }));
    expect(
      (wrapper.get("[data-testid=publish-now]").element as HTMLButtonElement)
        .disabled,
    ).toBe(true);
    expect(wrapper.text()).toContain("Escolha ao menos uma plataforma");
  });

  // ⚠️ "Quando" deixou de ser botão e virou CAMPO: Imediato | Agendado. O botão
  // "Agendar" não agendava — abria o seletor de hora — e por isso nunca encaixou ao
  // lado de "Recusar", que decide o destino da coisa.
  it("fora do silêncio, o envio abre em Imediato e nada recomenda esperar", () => {
    const wrapper = mountCard(makeAnnouncement());

    // ⚠️ O rodapé mandava "Aprovar" num card que não tem botão "Aprovar" — e "selar" é
    // palavra de ADR, não de padaria. Ele descreve o que a próxima tela mostra.
    expect(wrapper.text()).toContain(
      "O texto que você conferir na próxima tela é o que vai",
    );
    expect(wrapper.text()).not.toMatch(/\bAprovar\b|\bsela\b/);
    expect(
      wrapper.get("[data-testid=delivery-now]").attributes("aria-pressed"),
    ).toBe("true");
    expect(
      wrapper
        .get("[data-testid=delivery-scheduled]")
        .attributes("aria-pressed"),
    ).toBe("false");
    expect(wrapper.get("[data-testid=publish-now]").text()).toContain(
      "Continuar",
    );
    expect(wrapper.text()).not.toContain("silêncio");
  });

  // ⚠️ `announcement.image_url` é o campo óbvio e quase sempre está VAZIO: a foto de
  // verdade mora no conteúdo por plataforma, porque cada mural tem o seu formato. Lendo
  // só o campo do topo, o cartão mostrava o quadrado tracejado em anúncio que TEM foto
  // — e o gestor aprovava achando que ia sair sem imagem. A armadilha já estava
  // documentada em `outgoingImageUrl()`; era o cartão que não a usava.
  it("mostra a foto que vai com o anúncio, não o campo do topo que vive vazio", () => {
    const wrapper = mountCard(
      makeAnnouncement({
        image_url: "",
        platform_content: {
          instagram: { image_url: "https://cdn.example.test/croissant.jpg" },
        },
      } as Partial<Announcement>),
    );

    const photo = wrapper.find("img[alt^='Foto de']");
    expect(photo.exists()).toBe(true);
    expect(photo.attributes("src")).toBe(
      "https://cdn.example.test/croissant.jpg",
    );
    expect(wrapper.text()).not.toContain("Sem foto");
  });

  it("sem foto em lugar nenhum, o lugar dela DIZ que não há foto", () => {
    const wrapper = mountCard(makeAnnouncement({ image_url: "" }));

    expect(wrapper.find("img[alt^='Foto de']").exists()).toBe(false);
    expect(wrapper.text()).toContain("Sem foto");
  });

  it("no silêncio do WhatsApp, a tela diz o porquê de agendar — sem mandar", () => {
    vi.setSystemTime(new Date("2026-07-18T00:30:00Z")); // 21:30 no relógio da loja.
    const wrapper = mountCard(makeAnnouncement({ platforms: ["whatsapp"] }));

    // O aviso mora junto da escolha de hora, que é onde ele serve. O envio continua
    // abrindo em Imediato: quem decide é o gestor, a tela só conta o fato.
    expect(wrapper.text()).toContain(
      "O WhatsApp está em silêncio das 20h às 8h",
    );
    expect(
      (wrapper.get("[data-testid=publish-now]").element as HTMLButtonElement)
        .disabled,
    ).toBe(true);
  });

  it("publicação pública no silêncio não recomenda esperar: o silêncio é do WhatsApp", () => {
    vi.setSystemTime(new Date("2026-07-18T00:30:00Z")); // 21:30 on the shop clock.
    const wrapper = mountCard(makeAnnouncement({ platforms: ["instagram"] }));

    // "Agendado" é o nome fixo da opção de envio — campo não muda de nome com a hora.
    // O fato que este teste protege está no aviso: ele é do WhatsApp, e aqui não há
    // WhatsApp, então não pode aparecer nem travar o envio imediato.
    expect(wrapper.get("[data-testid=delivery-scheduled]").text()).toBe(
      "Agendado",
    );
    expect(wrapper.text()).not.toContain("está em silêncio");
    expect(
      (wrapper.get("[data-testid=publish-now]").element as HTMLButtonElement)
        .disabled,
    ).toBe(false);
  });

  it("only asks for a date after the gestor chooses to schedule", async () => {
    const wrapper = mountCard(makeAnnouncement());
    expect(wrapper.find("input[type=datetime-local]").exists()).toBe(false);

    await wrapper.get("[data-testid=delivery-scheduled]").trigger("click");
    expect(wrapper.find("input[type=datetime-local]").exists()).toBe(true);
  });

  it("carries publish_at when scheduling", async () => {
    const wrapper = mountCard(makeAnnouncement());
    await wrapper.get("[data-testid=delivery-scheduled]").trigger("click");
    await wrapper
      .find("input[type=datetime-local]")
      .setValue("2026-07-19T07:00");
    await wrapper.find("input[type=datetime-local]").trigger("change");

    const confirm = wrapper.findAll("button").at(-1)!;
    await confirm.trigger("click");

    const [, edits] = wrapper.emitted("approve")![0] as [
      number,
      Record<string, unknown>,
    ];
    expect(edits.publish_at).toBe("2026-07-19T07:00:00-03:00");
    expect(wrapper.emitted("approve")![0]![2]).toBe("scheduled");
  });

  it("replaces a quiet-hours guess with the next permitted WhatsApp time", async () => {
    vi.setSystemTime(new Date("2026-07-18T00:30:00Z")); // 21:30 on the shop clock.
    const wrapper = mountCard(makeAnnouncement({ platforms: ["whatsapp"] }));

    expect(
      (wrapper.get("[data-testid=publish-now]").element as HTMLButtonElement)
        .disabled,
    ).toBe(true);
    expect(wrapper.text()).toContain(
      "WhatsApp está em silêncio das 20h às 8h",
    );

    await wrapper.get("[data-testid=delivery-scheduled]").trigger("click");

    expect(
      (wrapper.find("input[type=datetime-local]").element as HTMLInputElement)
        .value,
    ).toBe("2026-07-18T08:00");
  });

  it("allows an after-hours send only when the server marks the hermetic rehearsal", async () => {
    vi.setSystemTime(new Date("2026-07-18T00:30:00Z")); // 21:30 on the shop clock.
    const wrapper = mountCard(
      makeAnnouncement({ platforms: ["whatsapp"] }),
      "",
      "America/Sao_Paulo",
      false,
      true,
    );
    const publishNow = wrapper.get("[data-testid=publish-now]");

    expect((publishNow.element as HTMLButtonElement).disabled).toBe(false);
    expect(wrapper.text()).toContain("Ensaio local");
    expect(wrapper.text()).toContain(
      "nenhuma mensagem é enviada deste computador",
    );
    await publishNow.trigger("click");
    expect(wrapper.emitted("approve")![0]![2]).toBe("now");
  });

  it("does not allow a schedule at the exact expiry boundary", async () => {
    const wrapper = mountCard(
      makeAnnouncement({
        expires_at: "2026-07-19T07:00:00-03:00",
      }),
    );
    await wrapper.get("[data-testid=delivery-scheduled]").trigger("click");
    await wrapper
      .find("input[type=datetime-local]")
      .setValue("2026-07-19T07:00");

    expect(wrapper.text()).toContain("expiraria antes desse horário");
    const confirm = wrapper.get("[data-testid=publish-now]");
    expect((confirm.element as HTMLButtonElement).disabled).toBe(true);
  });

  it("waits for the operator to choose one of two DST occurrences", async () => {
    vi.setSystemTime(new Date("2026-10-31T12:00:00Z"));
    const wrapper = mountCard(makeAnnouncement(), "", "America/New_York");
    await wrapper.get("[data-testid=delivery-scheduled]").trigger("click");
    await wrapper
      .find("input[type=datetime-local]")
      .setValue("2026-11-01T01:30");

    expect(wrapper.text()).toContain("acontece duas vezes");
    const confirm = wrapper.get("[data-testid=publish-now]");
    expect((confirm.element as HTMLButtonElement).disabled).toBe(true);

    await wrapper.findAll('[role="radio"]').at(-1)!.trigger("click");
    await confirm.trigger("click");
    const [, edits] = wrapper.emitted("approve")![0] as [
      number,
      Record<string, unknown>,
    ];
    expect(edits.publish_at).toBe("2026-11-01T01:30:00-05:00");
  });

  it("asks the parent to confirm the rejection instead of rejecting itself", async () => {
    const wrapper = mountCard(makeAnnouncement());
    const rejectButton = wrapper
      .findAll("button")
      .find((b) => b.text().includes("Recusar"))!;
    await rejectButton.trigger("click");
    expect(wrapper.emitted("reject")![0]).toEqual([7]);
  });

  it("keeps the in-progress edit when the same announcement is refetched", async () => {
    // Poll/SSE não pode apagar o que o gestor está escrevendo.
    const wrapper = mountCard(makeAnnouncement());
    await wrapper.find("textarea").setValue("rascunho do gestor");

    await wrapper.setProps({
      announcement: makeAnnouncement({ body: "texto do servidor" }),
    });

    expect(
      (wrapper.find("textarea").element as HTMLTextAreaElement).value,
    ).toBe("rascunho do gestor");
  });

  it("resets the draft when a different announcement takes its place", async () => {
    const wrapper = mountCard(makeAnnouncement());
    await wrapper.find("textarea").setValue("rascunho do announcement 7");

    await wrapper.setProps({
      announcement: makeAnnouncement({ pk: 9, body: "outro announcement" }),
    });

    expect(
      (wrapper.find("textarea").element as HTMLTextAreaElement).value,
    ).toBe("outro announcement");
  });

  it("offers a placeholder when the product has no photo", () => {
    expect(
      mountCard(makeAnnouncement({ image_url: "" }))
        .find("img")
        .exists(),
    ).toBe(false);
  });

  // Decisão do dono em #2444 (a): sem foto do produto, a prévia mostra a marca da
  // loja no lugar e mantém o botão "Tirar foto". O quadrado tracejado e a palavra
  // "Sem foto" sozinhos não diziam de que loja era o anúncio.
  it("sem foto, a prévia mostra a marca da loja e o gesto de tirar a foto", () => {
    const wrapper = mountCard(
      makeAnnouncement({ image_url: "" }),
      "",
      "America/Sao_Paulo",
      false,
      false,
      { brandName: "Nelson" },
    );

    expect(wrapper.text()).toContain("Nelson");
    const brand = wrapper.find("[data-review-brand]");
    expect(brand.exists()).toBe(true);
    expect(brand.text()).toContain("Nelson");
    expect(brand.text()).toContain("Sem foto do produto");
    expect(wrapper.text()).toContain("Tirar foto");
  });

  it("keeps the operator draft untouched until a structured suggestion is accepted", async () => {
    const fetch = vi
      .fn()
      .mockResolvedValueOnce({
        suggestion: {
          ref: "11111111-1111-4111-8111-111111111111",
          body: "Croissant disponível a partir das 10h.",
          hashtags: ["Croissant", "Fornada"],
          used_fact_ids: ["product_name"],
          warnings: ["operator_should_verify_tone"],
          policy_version: "marketing-ai-v2.1",
          model_ref: "test-model",
          suggestion_hash: "a".repeat(64),
          facts_hash: "b".repeat(64),
          base_version: 1,
          facts: [{ id: "product_name", label: "Produto", value: "Croissant" }],
        },
      })
      .mockResolvedValue({ ok: true });
    vi.stubGlobal("$fetch", fetch);
    const wrapper = mountCard(
      makeAnnouncement({ ai_suggestion_enabled: true }),
      "",
      "America/Sao_Paulo",
      true,
    );
    const original = (wrapper.find("textarea").element as HTMLTextAreaElement)
      .value;

    await wrapper
      .findAll("button")
      .find((button) => button.text() === "Sugerir texto")!
      .trigger("click");
    await flushPromises();

    expect(fetch).toHaveBeenNthCalledWith(
      1,
      "/api/v1/backstage/marketing/announcements/7/rewrite/",
      { method: "POST", credentials: "same-origin", body: { body: original } },
    );
    expect(
      (wrapper.find("textarea").element as HTMLTextAreaElement).value,
    ).toBe(original);
    expect(wrapper.get("[data-testid=ai-suggestion-compare]").text()).toContain(
      "Seu texto",
    );
    expect(wrapper.text()).toContain("Produto: Croissant");
    expect(wrapper.text()).toContain("Nada é publicado");
    expect(wrapper.emitted("approve")).toBeFalsy();

    await wrapper.get("[data-testid=use-ai-suggestion]").trigger("click");
    expect(fetch).toHaveBeenNthCalledWith(
      2,
      "/api/v1/backstage/marketing/announcements/7/suggestions/11111111-1111-4111-8111-111111111111/disposition/",
      {
        method: "POST",
        credentials: "same-origin",
        body: { action: "accept_draft" },
      },
    );
    expect(
      (wrapper.find("textarea").element as HTMLTextAreaElement).value,
    ).toBe("Croissant disponível a partir das 10h.");
    expect(wrapper.emitted("approve")).toBeFalsy();

    await wrapper.get("[data-testid=publish-now]").trigger("click");
    const [, edits] = wrapper.emitted("approve")![0] as [
      number,
      Record<string, unknown>,
    ];
    expect(edits.ai_suggestion_ref).toBe(
      "11111111-1111-4111-8111-111111111111",
    );
  });

  it("preserves body and hashtags when the assistant fails", async () => {
    vi.stubGlobal("$fetch", vi.fn().mockRejectedValue(new Error("timeout")));
    const wrapper = mountCard(
      makeAnnouncement({ ai_suggestion_enabled: true }),
      "",
      "America/Sao_Paulo",
      true,
    );
    await wrapper.find("textarea").setValue("Meu texto insubstituível");
    await wrapper.find("input[type=text]").setValue("#minhatag");

    await wrapper
      .findAll("button")
      .find((button) => button.text() === "Sugerir texto")!
      .trigger("click");
    await flushPromises();

    expect(
      (wrapper.find("textarea").element as HTMLTextAreaElement).value,
    ).toBe("Meu texto insubstituível");
    expect(
      (wrapper.find("input[type=text]").element as HTMLInputElement).value,
    ).toBe("#minhatag");
    expect(wrapper.get("[data-testid=ai-assist-error]").text()).toContain(
      "segue aqui",
    );
  });

  it("undoes an accepted suggestion in one gesture", async () => {
    vi.stubGlobal(
      "$fetch",
      vi.fn().mockResolvedValue({
        suggestion: {
          ref: "22222222-2222-4222-8222-222222222222",
          body: "Sugestão segura.",
          hashtags: [],
          used_fact_ids: [],
          warnings: [],
          policy_version: "marketing-ai-v2.1",
          model_ref: "test",
          suggestion_hash: "a",
          facts_hash: "b",
          base_version: 1,
          facts: [],
        },
      }),
    );
    const wrapper = mountCard(
      makeAnnouncement({ ai_suggestion_enabled: true }),
      "",
      "America/Sao_Paulo",
      true,
    );

    await wrapper
      .findAll("button")
      .find((button) => button.text() === "Sugerir texto")!
      .trigger("click");
    await flushPromises();
    await wrapper.get("[data-testid=use-ai-suggestion]").trigger("click");
    await wrapper.get("[data-testid=undo-ai-suggestion]").trigger("click");

    expect(
      (wrapper.find("textarea").element as HTMLTextAreaElement).value,
    ).toBe("Croissant disponível a partir das 10h");
  });

  it("restores a draft after refresh or a failed authenticated command", async () => {
    const first = mountCard(makeAnnouncement(), "operator:7");
    await first.find("textarea").setValue("rascunho que não pode sumir");
    await first.get("[data-testid=publish-now]").trigger("click");
    first.unmount();

    const restored = mountCard(makeAnnouncement(), "operator:7");
    await flushPromises();

    expect(
      (restored.find("textarea").element as HTMLTextAreaElement).value,
    ).toBe("rascunho que não pode sumir");
    expect(restored.text()).toContain("Rascunho restaurado");
  });

  it("confirms the local autosave within the 400 ms feedback budget", async () => {
    vi.useFakeTimers();
    const wrapper = mountCard(makeAnnouncement(), "operator:7");
    await wrapper.find("textarea").setValue("Rascunho salvo sem outro gesto");

    await vi.advanceTimersByTimeAsync(400);

    expect(wrapper.text()).toContain("Rascunho salvo");
    expect(wrapper.text()).not.toContain("neste dispositivo");
  });

  it("flushes the last keystroke when the browser page is leaving", async () => {
    const first = mountCard(makeAnnouncement(), "operator:7");
    await first.find("textarea").setValue("Último texto antes do refresh");
    window.dispatchEvent(new Event("pagehide"));
    first.unmount();

    const restored = mountCard(makeAnnouncement(), "operator:7");
    await flushPromises();

    expect(
      (restored.find("textarea").element as HTMLTextAreaElement).value,
    ).toBe("Último texto antes do refresh");
  });

  it("never restores another operator's draft", async () => {
    const alice = mountCard(makeAnnouncement(), "operator:7");
    await alice.find("textarea").setValue("texto da Alice");
    alice.unmount();

    const bob = mountCard(makeAnnouncement(), "operator:8");
    await flushPromises();

    expect((bob.find("textarea").element as HTMLTextAreaElement).value).toBe(
      "Croissant disponível a partir das 10h",
    );
    expect(bob.text()).not.toContain("Rascunho restaurado");
  });

  it("rebases independent changes automatically", async () => {
    const first = mountCard(makeAnnouncement(), "operator:7");
    await first.find("input[type=text]").setValue("#meu-rascunho");
    first.unmount();

    const restored = mountCard(
      makeAnnouncement({ version: 2, body: "Texto atualizado no servidor" }),
      "operator:7",
    );
    await flushPromises();

    expect(
      (restored.find("textarea").element as HTMLTextAreaElement).value,
    ).toBe("Texto atualizado no servidor");
    expect(
      (restored.find("input[type=text]").element as HTMLInputElement).value,
    ).toBe("#meu-rascunho");
    expect(restored.text()).toContain("Rascunho combinado com a versão atual");
  });

  it("shows a field diff and waits when both sides changed the same content", async () => {
    const first = mountCard(makeAnnouncement(), "operator:7");
    await first.find("textarea").setValue("Minha revisão");
    first.unmount();

    const conflicted = mountCard(
      makeAnnouncement({ version: 2, body: "Revisão de outra sessão" }),
      "operator:7",
    );
    await flushPromises();

    expect(
      (conflicted.find("textarea").element as HTMLTextAreaElement).value,
    ).toBe("Revisão de outra sessão");
    expect(conflicted.text()).toContain(
      "Este conteúdo também mudou em outra sessão",
    );
    expect(conflicted.text()).toContain("Minha revisão");
    expect(conflicted.text()).toContain("Revisão de outra sessão");

    await conflicted
      .findAll("button")
      .find((button) => button.text() === "Manter minhas mudanças")!
      .trigger("click");
    await flushPromises();
    expect(
      (conflicted.find("textarea").element as HTMLTextAreaElement).value,
    ).toBe("Minha revisão");
  });
});

// A Revisão (fase 2): a decisão mora na PÁGINA (ação na base do kit e barra do topo),
// e o cartão expõe o estado e os gestos. Sem a página (o painel), ele a desenha em fluxo.
describe("AnnouncementCard — decisão montada pela página", () => {
  type Exposed = {
    canContinue: boolean;
    continueBlockedReason: string;
    continueDecision: () => void;
    askToReject: () => void;
    openScheduling: () => void;
  };

  it("na página, não desenha a própria barra e expõe o que a página monta", async () => {
    const wrapper = mountCard(makeAnnouncement(), "", "America/Sao_Paulo", false, false, {
      decisionInPage: true,
    });
    const card = wrapper.vm as unknown as Exposed;

    expect(wrapper.find("[data-review-actions]").exists()).toBe(false);
    expect(wrapper.find("[data-testid=publish-now]").exists()).toBe(false);
    // A frase do que vem depois continua no cartão: ela explica o Continuar de onde ele estiver.
    expect(wrapper.text()).toContain(
      "O texto que você conferir na próxima tela é o que vai",
    );
    expect(card.canContinue).toBe(true);
    expect(card.continueBlockedReason).toBe("");

    card.continueDecision();
    expect(wrapper.emitted("approve")![0]![2]).toBe("now");
    card.askToReject();
    expect(wrapper.emitted("reject")![0]).toEqual([7]);
  });

  it("diz por que Continuar não pode, com a frase do campo que falta", async () => {
    const wrapper = mountCard(makeAnnouncement(), "", "America/Sao_Paulo", false, false, {
      decisionInPage: true,
    });
    const card = wrapper.vm as unknown as Exposed;

    await wrapper.find("textarea").setValue("   ");
    expect(card.canContinue).toBe(false);
    expect(card.continueBlockedReason).toBe("O anúncio precisa de um texto.");

    await wrapper.find("textarea").setValue("x".repeat(2201));
    expect(card.canContinue).toBe(false);
    expect(card.continueBlockedReason).toContain("passou do limite");

    card.continueDecision();
    expect(wrapper.emitted("approve")).toBeFalsy();
  });

  it("no silêncio do WhatsApp, o motivo aponta o Agendado; agendar abre a hora sugerida", async () => {
    vi.setSystemTime(new Date("2026-07-18T00:30:00Z")); // 21:30 no relógio da loja.
    const wrapper = mountCard(
      makeAnnouncement({ platforms: ["whatsapp"] }),
      "",
      "America/Sao_Paulo",
      false,
      false,
      { decisionInPage: true },
    );
    const card = wrapper.vm as unknown as Exposed;

    expect(card.canContinue).toBe(false);
    expect(card.continueBlockedReason).toContain("Agendado");

    card.openScheduling();
    await wrapper.vm.$nextTick();
    expect(card.canContinue).toBe(true);
    card.continueDecision();
    expect(wrapper.emitted("approve")![0]![2]).toBe("scheduled");
  });

  it("silêncio que passa do prazo: diz a saída (tirar o WhatsApp) e ela destrava o agora (ge:MKT-07)", async () => {
    vi.setSystemTime(new Date("2026-07-18T10:21:00Z")); // 07:21 no relógio da loja.
    const wrapper = mountCard(
      makeAnnouncement({
        platforms: ["instagram", "whatsapp"],
        expires_at: "2026-07-18T07:45:00-03:00",
      }),
      "",
      "America/Sao_Paulo",
      false,
      false,
      { decisionInPage: true },
    );
    const card = wrapper.vm as unknown as Exposed;

    expect(card.canContinue).toBe(false);
    expect(card.continueBlockedReason).toBe(
      "O WhatsApp só envia a partir das 8h e este anúncio vence às 7h45. Tire o WhatsApp para postar agora.",
    );
    const alert = wrapper.get("[data-quiet-outlasts-deadline]");
    const remove = alert.findAll("button").find((button) => button.text() === "Tirar o WhatsApp");
    await remove!.trigger("click");
    expect(card.canContinue).toBe(true);
    card.continueDecision();
    const [, edits, mode] = wrapper.emitted("approve")![0]! as [number, { platforms: string[] }, string];
    expect(mode).toBe("now");
    expect(edits.platforms).toEqual(["instagram"]);
  });

  it("silêncio que passa do prazo com só o WhatsApp: a saída é outra plataforma, não tirá-lo (ge:MKT-07)", () => {
    vi.setSystemTime(new Date("2026-07-18T10:21:00Z")); // 07:21 no relógio da loja.
    const wrapper = mountCard(
      makeAnnouncement({
        platforms: ["whatsapp"],
        expires_at: "2026-07-18T07:45:00-03:00",
      }),
      "",
      "America/Sao_Paulo",
      false,
      false,
      { decisionInPage: true },
    );
    const card = wrapper.vm as unknown as Exposed;

    expect(card.canContinue).toBe(false);
    expect(card.continueBlockedReason).toBe(
      "O WhatsApp só envia a partir das 8h e este anúncio vence às 7h45. Escolha outra plataforma para postar agora.",
    );
    const alert = wrapper.get("[data-quiet-outlasts-deadline]");
    expect(alert.findAll("button").some((button) => button.text() === "Tirar o WhatsApp")).toBe(false);
  });

  it("o nome da plataforma é rótulo da chave: a linha inteira é alvo de toque (ge:MKT-26)", () => {
    const wrapper = mountCard(makeAnnouncement({ platforms: ["instagram"] }));
    const row = wrapper.get('[data-review-platform="whatsapp"]');
    const label = row.get("[data-review-platform-label]");
    const control = row.get('[role="switch"]');
    expect(label.attributes("for")).toBe("review-platform-7-whatsapp");
    expect(control.attributes("id")).toBe("review-platform-7-whatsapp");
  });

  it("sem a capacidade de aprovar, Recusar e Continuar ficam travados com o motivo (ge:MKT-03)", async () => {
    const reason = "Seu perfil não aprova anúncios. Peça a quem aprova.";
    const wrapper = mountCard(makeAnnouncement(), "", "America/Sao_Paulo", false, false, {
      rejectBlockedReason: reason,
      proceedBlockedReason: reason,
    });
    const card = wrapper.vm as unknown as Exposed;

    expect(wrapper.get("[data-review-badge]").text()).toBe("Aguarda quem aprova");
    expect(card.canContinue).toBe(false);
    expect(card.continueBlockedReason).toBe(reason);
    const reject = wrapper.get("[data-review-actions]").findAll("button")[0]!;
    expect(reject.attributes("disabled")).toBeDefined();
    card.askToReject();
    card.continueDecision();
    expect(wrapper.emitted("reject")).toBeFalsy();
    expect(wrapper.emitted("approve")).toBeFalsy();
  });
});

describe("AnnouncementCard — post do Google", () => {
  it("só pergunta pelo post do Google quando o Google está entre as plataformas", () => {
    expect(
      mountCard(makeAnnouncement({ platforms: ["instagram"] }))
        .find("[data-testid=google-business-options]")
        .exists(),
    ).toBe(false);
    expect(
      mountCard(makeAnnouncement({ platforms: ["google_business"] }))
        .find("[data-testid=google-business-options]")
        .exists(),
    ).toBe(true);
  });

  it("parte do botão do modelo e manda a escolha junto da aprovação", async () => {
    const wrapper = mountCard(
      makeAnnouncement({
        platforms: ["google_business"],
        platform_content: {
          google_business: {
            publication_format: "standard",
            call_to_action: "learn_more",
          },
        },
      }),
    );
    const options = wrapper.get("[data-testid=google-business-options]");
    const call = options
      .findAll('[role="radio"]')
      .find((radio) => radio.text().startsWith("Ligar agora"))!;
    await call.trigger("click");
    await wrapper.get("[data-testid=publish-now]").trigger("click");

    const [, edits] = wrapper.emitted("approve")![0] as [
      number,
      Record<string, unknown>,
    ];
    expect(edits.google_business).toEqual({
      publication_format: "standard",
      call_to_action: "call",
    });
  });

  it("sem link, só sobra Ligar agora ou nenhum botão", () => {
    const wrapper = mountCard(
      makeAnnouncement({ platforms: ["google_business"], link: "" }),
    );
    const radios = wrapper
      .get("[data-testid=google-business-options]")
      .findAll('[role="radio"]');
    const enabled = radios
      .filter((radio) => !(radio.element as HTMLButtonElement).disabled)
      .map((radio) => radio.text());

    expect(enabled.some((text) => text.startsWith("Nenhum"))).toBe(true);
    expect(enabled.some((text) => text.startsWith("Ligar agora"))).toBe(true);
    expect(enabled.some((text) => text.startsWith("Saiba mais"))).toBe(false);
    expect(wrapper.text()).toContain(
      "Este anúncio não tem link: só “Ligar agora” ou nenhum botão.",
    );
  });

  it("sem o Google, a aprovação não leva opções do Google", async () => {
    const wrapper = mountCard(makeAnnouncement({ platforms: ["instagram"] }));
    await wrapper.get("[data-testid=publish-now]").trigger("click");

    const [, edits] = wrapper.emitted("approve")![0] as [
      number,
      Record<string, unknown>,
    ];
    expect(edits).not.toHaveProperty("google_business");
  });
});
