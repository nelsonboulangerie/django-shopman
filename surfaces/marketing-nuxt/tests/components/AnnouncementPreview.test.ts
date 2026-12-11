import { flushPromises, mount } from "@vue/test-utils";
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import {
  afterEach,
  beforeAll,
  beforeEach,
  describe,
  expect,
  it,
  vi,
} from "vitest";
import AnnouncementPreview from "~/components/AnnouncementPreview.vue";

beforeAll(() => {
  Object.assign(globalThis, {
    computed,
    flagMarketingSessionError: () => false,
    onBeforeUnmount,
    ref,
    watch,
  });
});

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function artifact(platform: string, body: string) {
  return {
    platform,
    body,
    hashtags: platform === "instagram" ? ["padaria"] : [],
    link: "/produto/croissant",
    image_url: "",
    provider_fields: {},
    content_version: 1,
    facts_as_of: "2026-09-09T08:00:00+00:00",
    facts_hash: "a".repeat(64),
  };
}

function batch(values: Record<string, string>) {
  return {
    sku: "CRO-1",
    sample: true,
    product_name: "Croissant",
    fields: { available_qty: "", product_name: "Croissant" },
    ai_writes: false,
    facts: {
      schema_version: 1,
      as_of: "2026-09-09T08:00:00+00:00",
      fresh_until: "2026-09-09T08:05:00+00:00",
      source_hash: "a".repeat(64),
      sku: "CRO-1",
      promotion_ref: "",
      referenced_variables: ["product_name"],
      variables: { product_name: "Croissant" },
      product: {},
      price: {},
      availability: {},
      promotion: {},
      link: {},
    },
    previews: Object.fromEntries(
      Object.entries(values).map(([platform, body]) => [
        platform,
        {
          artifact: artifact(platform, body),
          artifact_hash: (platform === "instagram" ? "b" : "c").repeat(64),
        },
      ]),
    ),
  };
}

function mountPreview(over: Record<string, unknown> = {}) {
  return mount(AnnouncementPreview, {
    props: {
      body: "Primeira versão",
      platforms: ["instagram"],
      platformLabels: {
        instagram: "Instagram",
        whatsapp: "WhatsApp",
      },
      ...over,
    },
    global: { stubs: { AnnouncementSimulatedPreview: true, Icon: true } },
  });
}

describe("AnnouncementPreview — request epoch e fidelidade", () => {
  it("aborta a chamada anterior e nunca deixa sua resposta tardia vencer", async () => {
    const calls: Array<{
      resolve: (value: ReturnType<typeof batch>) => void;
      signal: AbortSignal;
    }> = [];
    vi.stubGlobal(
      "$fetch",
      vi.fn(
        (_url, options: { signal: AbortSignal }) =>
          new Promise((resolve) =>
            calls.push({
              resolve: resolve as (value: ReturnType<typeof batch>) => void,
              signal: options.signal,
            }),
          ),
      ),
    );
    const wrapper = mountPreview();
    await vi.advanceTimersByTimeAsync(400);
    expect(calls).toHaveLength(1);

    await wrapper.setProps({ body: "Segunda versão" });
    await nextTick();
    expect(calls[0]!.signal.aborted).toBe(true);
    expect(wrapper.text()).not.toContain("Primeira versão");
    await vi.advanceTimersByTimeAsync(400);

    calls[1]!.resolve(batch({ instagram: "Segunda versão resolvida" }));
    await flushPromises();
    calls[0]!.resolve(batch({ instagram: "Resposta antiga" }));
    await flushPromises();

    expect(wrapper.text()).toContain("Segunda versão resolvida");
    expect(wrapper.text()).not.toContain("Resposta antiga");
    wrapper.unmount();
  });

  it("envia todas as variantes uma vez e alterna o artefato exato por plataforma", async () => {
    const fetch = vi.fn().mockResolvedValue(
      batch({
        instagram: "Texto exclusivo do Instagram",
        whatsapp: "Texto exclusivo do WhatsApp",
      }),
    );
    vi.stubGlobal("$fetch", fetch);
    const platformContent = {
      instagram: { body: "Texto exclusivo do Instagram" },
      whatsapp: { body: "Texto exclusivo do WhatsApp" },
    };
    const wrapper = mountPreview({
      platforms: ["instagram", "whatsapp"],
      platformContent,
    });

    await vi.advanceTimersByTimeAsync(400);
    await flushPromises();

    expect(fetch).toHaveBeenCalledTimes(1);
    expect(fetch.mock.calls[0]![1].body).toMatchObject({
      platforms: ["instagram", "whatsapp"],
      platform_content: platformContent,
    });
    expect(wrapper.text()).toContain("Texto exclusivo do Instagram");
    expect(wrapper.text()).not.toContain("Texto exclusivo do WhatsApp");
    expect(wrapper.text()).not.toContain("available_qty");

    await wrapper
      .findAll('[role="tab"]')
      .find((tab) => tab.text() === "WhatsApp")!
      .trigger("click");
    expect(wrapper.text()).toContain("Texto exclusivo do WhatsApp");
    expect(wrapper.text()).not.toContain("Texto exclusivo do Instagram");
    wrapper.unmount();
  });

  it("na revisão lê o anúncio gravado: sem produto de exemplo, sem link inventado", async () => {
    // Medido em 25/09/2026 (anúncio 31): a revisão mandava `sku` vazio, o servidor
    // escolhia um produto de exemplo e a prévia mostrava um link que o post não teria.
    const fetch = vi.fn().mockResolvedValue({
      ...batch({ google_business: "Ensaio do Google" }),
      sku: "",
      sample: false,
      product_name: "",
      facts: null,
    });
    vi.stubGlobal("$fetch", fetch);
    const wrapper = mountPreview({
      announcementId: 31,
      body: "Ensaio do Google",
      hashtags: ["padaria"],
      platforms: ["google_business"],
      platformLabels: { google_business: "Google" },
    });

    await vi.advanceTimersByTimeAsync(400);
    await flushPromises();

    expect(fetch.mock.calls[0]![1].body).toEqual({
      announcement: 31,
      body: "Ensaio do Google",
      hashtags: ["padaria"],
      platforms: ["google_business"],
    });
    expect(wrapper.text()).not.toContain("Exemplo com");
    expect(wrapper.text()).toContain("Ensaio do Google");
    wrapper.unmount();
  });

  it("uma plataforma fora da prévia não apaga as outras, e diz o motivo uma vez (ge:MKT-08)", async () => {
    const fetch = vi.fn().mockResolvedValue({
      ...batch({ instagram: "Croissant saiu" }),
      sample: false,
      platform_problems: {
        whatsapp: {
          code: "whatsapp_flow_not_selected",
          detail: "O WhatsApp ainda não tem um fluxo aprovado.",
        },
      },
    });
    vi.stubGlobal("$fetch", fetch);
    const wrapper = mountPreview({ announcementId: 1, platforms: ["instagram", "whatsapp"] });

    await vi.advanceTimersByTimeAsync(400);
    await flushPromises();

    expect(wrapper.find("[data-testid='preview-error']").exists()).toBe(false);
    expect(wrapper.text()).toContain("Croissant saiu");
    const trouble = wrapper.get("[data-preview-platform-problem='whatsapp']").text();
    expect(trouble).toContain("WhatsApp fica fora desta prévia.");
    expect(trouble).toContain("O WhatsApp ainda não tem um fluxo aprovado.");
    wrapper.unmount();
  });

  it("mostra por que o link relativo não pode ser aprovado, com X que volta (MKT-20)", async () => {
    const blocked = {
      ...batch({ instagram: "Croissant saiu" }),
      sample: false,
      publish_blockers: [
        {
          code: "marketing_link_store_address_missing",
          detail: "O link do anúncio está sem o endereço do site da loja. Fora da loja, o cliente não conseguiria abrir.",
          field_detail: "Peça ao suporte técnico para configurar o endereço do site da loja. Depois, atualize a prévia.",
        },
      ],
    };
    vi.stubGlobal("$fetch", vi.fn().mockResolvedValue(blocked));
    const wrapper = mountPreview({ announcementId: 1 });

    await vi.advanceTimersByTimeAsync(400);
    await flushPromises();

    expect(wrapper.text()).toContain("Croissant saiu");
    const selector = "[data-preview-publish-blocker='marketing_link_store_address_missing']";
    const alert = wrapper.get(selector).text();
    expect(alert).toContain("sem o endereço do site da loja");
    expect(alert).toContain("suporte técnico");
    expect(alert).not.toContain("—");

    const close = wrapper.get(selector).find("button");
    expect(close.exists()).toBe(true);
    await close.trigger("click");
    await flushPromises();
    expect(wrapper.find(selector).exists()).toBe(false);

    await wrapper.setProps({ body: "Croissant saiu de novo" });
    await vi.advanceTimersByTimeAsync(400);
    await flushPromises();
    expect(wrapper.find(selector).exists()).toBe(true);
    wrapper.unmount();
  });

  it("não repete a mesma frase no detalhe do campo (ge:MKT-08)", async () => {
    const same = "O texto passou do limite.";
    vi.stubGlobal(
      "$fetch",
      vi.fn().mockRejectedValueOnce({
        data: { detail: same, field_errors: { body: [same] }, retryable: false },
      }),
    );
    const wrapper = mountPreview();
    await vi.advanceTimersByTimeAsync(400);
    await flushPromises();
    const text = wrapper.get("[data-testid='preview-error']").text();
    expect(text.split(same).length - 1).toBe(1);
    wrapper.unmount();
  });

  it("orienta a correção de erro determinístico sem oferecer repetição inútil", async () => {
    const fetch = vi.fn().mockRejectedValueOnce({
      data: {
        detail: "O conteúdo usa uma variável desconhecida.",
        field_errors: { body: ["Variável não reconhecida: precoo."] },
        retryable: false,
      },
    });
    vi.stubGlobal("$fetch", fetch);
    const wrapper = mountPreview();

    await vi.advanceTimersByTimeAsync(400);
    await flushPromises();

    expect(wrapper.get("[data-testid='preview-error']").text()).toContain(
      "Variável não reconhecida: precoo.",
    );
    expect(wrapper.text()).toContain("Revise os dados para gerar a prévia");
    expect(wrapper.find("[data-testid='preview-error'] button").exists()).toBe(
      false,
    );
    expect(fetch).toHaveBeenCalledTimes(1);
    wrapper.unmount();
  });

  it("leva um erro de imagem ao lugar onde ele pode ser corrigido", async () => {
    vi.stubGlobal(
      "$fetch",
      vi.fn().mockRejectedValue({
        data: {
          code: "marketing_media_host_not_allowed",
          detail: "Esta imagem não pode ser usada na publicação.",
          field_errors: {
            image_url: ["Este domínio ainda não foi aprovado pela loja."],
          },
          retryable: false,
        },
      }),
    );
    const wrapper = mountPreview();

    await vi.advanceTimersByTimeAsync(400);
    await flushPromises();

    const error = wrapper.get("[data-testid='preview-error']");
    expect(error.text()).toContain("Corrija a imagem para gerar a prévia");
    expect(error.text()).toContain("Corrigir imagem nos modelos");
    expect(error.get("button").attributes("to")).toBe("/settings/templates");
    wrapper.unmount();
  });

  // Decisão do dono em #2444 (a): na revisão, o erro de imagem troca a saída
  // "Corrigir imagem nos modelos" pelo gesto que resolve ali mesmo: tirar a foto.
  it("na revisão, o erro de imagem oferece Tirar foto no lugar de mandar aos modelos", async () => {
    vi.stubGlobal(
      "$fetch",
      vi.fn().mockRejectedValue({
        data: {
          code: "marketing_media_host_not_allowed",
          detail: "Esta imagem não pode ser usada na publicação.",
          field_errors: {
            image_url: ["Este domínio ainda não foi aprovado pela loja."],
          },
          retryable: false,
        },
      }),
    );
    const wrapper = mountPreview({ announcementId: 7, retakeable: true });

    await vi.advanceTimersByTimeAsync(400);
    await flushPromises();

    expect(wrapper.text()).toContain("Tirar foto");
    const error = wrapper.get("[data-testid='preview-error']");
    const button = error
      .findAll("button")
      .find((candidate) => candidate.text() === "Tirar foto");
    expect(button).toBeTruthy();
    await button!.trigger("click");
    expect(wrapper.emitted("retake")).toHaveLength(1);
    wrapper.unmount();
  });

  it("sem foto, mostra a marca da loja no lugar da imagem", async () => {
    vi.stubGlobal(
      "$fetch",
      vi.fn().mockResolvedValue(batch({ instagram: "Croissant saiu" })),
    );
    const wrapper = mountPreview({ brandName: "Nelson" });

    await vi.advanceTimersByTimeAsync(400);
    await flushPromises();

    expect(wrapper.text()).toContain("Nelson");
    const brand = wrapper.find("[data-preview-brand]");
    expect(brand.exists()).toBe(true);
    expect(brand.text()).toContain("Nelson");
    // A marca ocupa o lugar DENTRO do cartão da postagem, não uma faixa solta.
    const post = brand.element.parentElement as HTMLElement;
    expect(post.className).toContain("max-w-[18rem]");
    expect(post.textContent).toContain("Croissant saiu");
    wrapper.unmount();
  });

  it("erro de imagem temporário ainda oferece tirar foto na revisão", async () => {
    vi.stubGlobal(
      "$fetch",
      vi.fn().mockRejectedValue({
        data: {
          code: "google_media_unreachable",
          detail: "A imagem demorou para responder.",
          retryable: true,
        },
      }),
    );
    const wrapper = mountPreview({ announcementId: 7, retakeable: true });

    await vi.advanceTimersByTimeAsync(400);
    await flushPromises();

    const error = wrapper.get("[data-testid='preview-error']");
    const button = error
      .findAll("button")
      .find((candidate) => candidate.text() === "Tirar foto");
    expect(button).toBeTruthy();
    await button!.trigger("click");
    expect(wrapper.emitted("retake")).toHaveLength(1);
    wrapper.unmount();
  });

  it("mantém nova tentativa somente para falha temporária", async () => {
    const fetch = vi
      .fn()
      .mockRejectedValueOnce({
        data: {
          detail: "A plataforma demorou para responder.",
          retryable: true,
        },
      })
      .mockResolvedValueOnce(batch({ instagram: "Prévia atualizada" }));
    vi.stubGlobal("$fetch", fetch);
    const wrapper = mountPreview();

    await vi.advanceTimersByTimeAsync(400);
    await flushPromises();

    expect(wrapper.text()).toContain(
      "Não foi possível atualizar a prévia agora",
    );
    await wrapper.get("[data-testid='preview-error'] button").trigger("click");
    await flushPromises();

    expect(wrapper.text()).toContain("Prévia atualizada");
    expect(fetch).toHaveBeenCalledTimes(2);
    wrapper.unmount();
  });

  it("rotula explicitamente a amostra, o as-of e a versão verificável", async () => {
    vi.stubGlobal(
      "$fetch",
      vi.fn().mockResolvedValue(batch({ instagram: "Prévia final" })),
    );
    const wrapper = mountPreview();

    await vi.advanceTimersByTimeAsync(400);
    await flushPromises();

    // A procedência virou RODAPÉ: os mesmos fatos, agora rotulados e juntos depois do
    // conteúdo, em vez de espalhados por três cantos do cartão.
    expect(wrapper.text()).toContain("Exemplo com:");
    expect(wrapper.text()).toContain("Croissant");
    expect(wrapper.text()).toContain("Dados conferidos às:");
    // O hash sai da linha e continua no `title` de quem carrega a data.
    expect(wrapper.text()).not.toContain("Versão bbbbbbbb");
    expect(wrapper.html()).toContain("versão bbbbbbbb");
    wrapper.unmount();
  });

  it("mostra Story em 9:16 e não promete sobrepor o texto na imagem", async () => {
    const response = batch({ instagram: "Texto guardado no comprovante" });
    response.previews.instagram!.artifact.image_url =
      "https://cdn.example.test/story.jpg";
    response.previews.instagram!.artifact.provider_fields = {
      publication_format: "story",
    };
    vi.stubGlobal("$fetch", vi.fn().mockResolvedValue(response));
    const wrapper = mountPreview();

    await vi.advanceTimersByTimeAsync(400);
    await flushPromises();

    expect(wrapper.text()).toContain("Story do Instagram");
    expect(wrapper.text()).toContain("imagem vertical acima");
    expect(wrapper.text()).toContain("não é inserido automaticamente");
    expect(wrapper.find(".aspect-\\[9\\/16\\]").exists()).toBe(true);
    expect(wrapper.text()).not.toContain("Texto guardado no comprovante");
    wrapper.unmount();
  });
});

describe("AnnouncementPreview — post do Google", () => {
  function googleBatch(providerFields: Record<string, unknown>) {
    const value = batch({ google_business: "Pão quente saindo agora" });
    value.previews.google_business!.artifact.provider_fields = providerFields;
    value.previews.google_business!.artifact.image_url =
      "https://img.example.test/home/facade2.jpg";
    return value;
  }

  async function renderGoogle(providerFields: Record<string, unknown>) {
    vi.stubGlobal("$fetch", vi.fn(async () => googleBatch(providerFields)));
    const wrapper = mountPreview({
      platforms: ["google_business"],
      platformLabels: { google_business: "Google Meu Negócio" },
    });
    await vi.advanceTimersByTimeAsync(400);
    await flushPromises();
    return wrapper;
  }

  it("mostra o botão escolhido, e o link só existe atrás dele", async () => {
    const wrapper = await renderGoogle({
      publication_format: "standard",
      call_to_action: "learn_more",
    });
    const post = wrapper.get("[data-testid=google-post-preview]");

    expect(post.get("[data-testid=google-post-button]").text()).toBe("Saiba mais");
    expect(post.text()).not.toContain("/produto/croissant");
    expect(wrapper.text()).toContain("Google Meu Negócio · Atualização");
    expect(wrapper.text()).toContain("Não ponha texto dentro da imagem");
  });

  it("sem botão, avisa que o link não aparece no post", async () => {
    const wrapper = await renderGoogle({ publication_format: "standard" });

    expect(wrapper.find("[data-testid=google-post-button]").exists()).toBe(false);
    expect(wrapper.text()).toContain("Sem botão, o link não aparece no post.");
  });
});
