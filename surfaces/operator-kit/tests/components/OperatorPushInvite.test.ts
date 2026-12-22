import { beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import { mountSuspended } from "@nuxt/test-utils/runtime";
import OperatorPushInvite from "../../app/components/OperatorPushInvite.vue";
import { operatorAppNamed } from "../../appIdentity";

const holder = vi.hoisted(() => ({ state: null as any }));
vi.mock("../../app/composables/useWebPush", async () => {
  const { ref } = await import("vue");
  holder.state = {
    supported: ref(true),
    active: ref(false),
    known: ref(false),
    permission: ref("default"),
    loading: ref(false),
    activate: vi.fn(),
    subscribeSilently: vi.fn(),
  };
  return { useWebPush: () => holder.state };
});

beforeEach(() => {
  localStorage.clear();
  holder.state.supported.value = true;
  holder.state.active.value = false;
  holder.state.known.value = false;
  holder.state.permission.value = "default";
  holder.state.loading.value = false;
  holder.state.activate.mockReset().mockResolvedValue(true);
  holder.state.subscribeSilently.mockReset().mockImplementation(async () => {
    holder.state.active.value = true;
    return true;
  });
});

const invite = (wrapper: { find(selector: string): { exists(): boolean } }) =>
  wrapper.find("[data-operator-push-invite]").exists();

describe("OperatorPushInvite", () => {

  it("não convida nem pede permissão quando o ambiente está sem VAPID", async () => {
    holder.state.supported.value = false;
    const wrapper = await mountSuspended(OperatorPushInvite);
    expect(wrapper.find("[data-operator-push-invite]").exists()).toBe(false);
    expect(holder.state.activate).not.toHaveBeenCalled();
  });

  it("ambiente apto só ativa depois do toque", async () => {
    const wrapper = await mountSuspended(OperatorPushInvite);
    expect(holder.state.activate).not.toHaveBeenCalled();
    const alert = wrapper.get("[data-operator-push-invite]");
    expect(alert.attributes("data-orientation")).toBe("vertical");
    expect(alert.classes()).toContain(
      "bg-[color-mix(in_srgb,var(--info)_10%,var(--card))]",
    );
    expect(alert.classes()).not.toContain("bg-info/10");
    await wrapper.findAll("button").find((button) => button.text() === "Ativar avisos")!.trigger("click");
    expect(holder.state.activate).toHaveBeenCalledOnce();
  });

  // ⚠️ O convite dizia "os avisos DESTA ÁREA" nos seis apps que o montam, e "esta
  // área" não está escrita em lugar nenhum da tela: quem toca não sabe se está
  // ligando os avisos da Cozinha, do PDV ou de todos. O nome sai da identidade
  // canônica, com o artigo contraído — "do PDV", "da Cozinha", "das Compras".
  it.each([
    [{ label: "PDV", article: "o" }, "do PDV"],
    [{ label: "Cozinha", article: "a" }, "da Cozinha"],
    [{ label: "Compras", article: "as" }, "das Compras"],
  ])(
    "nomeia o app no lugar de 'esta área' (%o)",
    async (identity, expected) => {
      const wrapper = await mountSuspended(OperatorPushInvite, {
        props: { identity },
      });
      expect(wrapper.text()).toContain(`só os avisos ${expected}.`);
      expect(wrapper.text()).not.toContain("esta área");
    },
  );
});


it("permite dispensar o convite sem pedir permissão", async () => {
  holder.state.activate.mockClear();
  const wrapper = await mountSuspended(OperatorPushInvite);
  await wrapper.findAll("button").find((button) => button.text() === "Agora não")!.trigger("click");
  expect(wrapper.find("[data-operator-push-invite]").exists()).toBe(false);
  expect(holder.state.activate).not.toHaveBeenCalled();
});

// DEV-2026-1553: "toda santa vez que abro o app, e cada app, ele pede de novo pra ativar
// as notificações". O "Agora não" morria com a tela, e a permissão que o navegador já
// tinha dado (a origem é uma só na suíte) não contava para o app sem assinatura própria.
describe("o convite pergunta uma vez só", () => {
  it("depois de 'Agora não', abrir de novo (ou outro app da suíte) não mostra o convite", async () => {
    const first = await mountSuspended(OperatorPushInvite);
    await first.findAll("button").find((button) => button.text() === "Agora não")!.trigger("click");
    expect(invite(first)).toBe(false);
    first.unmount();
    const second = await mountSuspended(OperatorPushInvite);
    expect(invite(second)).toBe(false);
    second.unmount();
  });

  it("'Agora não' vale 30 dias; depois disso o convite volta", async () => {
    const wrapper = await mountSuspended(OperatorPushInvite);
    await wrapper.findAll("button").find((button) => button.text() === "Agora não")!.trigger("click");
    wrapper.unmount();
    const until = Number(localStorage.getItem("shopman-operator-push-invite-dismissed-until"));
    const days = (until - Date.now()) / (24 * 60 * 60 * 1_000);
    expect(days).toBeGreaterThan(29.9);
    expect(days).toBeLessThanOrEqual(30);
    localStorage.setItem("shopman-operator-push-invite-dismissed-until", String(Date.now() - 1));
    const later = await mountSuspended(OperatorPushInvite);
    expect(invite(later)).toBe(true);
    later.unmount();
  });

  it("o convite diz onde ligar depois", async () => {
    const wrapper = await mountSuspended(OperatorPushInvite);
    // O nome da tela inicial vem da identidade ("no Shopman" hoje), não de um literal.
    expect(wrapper.text()).toContain(
      `Para ligar depois: ${operatorAppNamed("hub", "em")}, menu ⋮, Avisos neste dispositivo.`,
    );
    wrapper.unmount();
  });

  it("com a permissão já dada e sem assinatura neste app, assina sozinho e não convida", async () => {
    holder.state.permission.value = "granted";
    holder.state.known.value = true;
    const wrapper = await mountSuspended(OperatorPushInvite);
    await flushPromises();
    expect(holder.state.subscribeSilently).toHaveBeenCalledOnce();
    expect(holder.state.activate).not.toHaveBeenCalled();
    expect(invite(wrapper)).toBe(false);
    wrapper.unmount();
  });

  it("se a consulta dos avisos falhou, não convida nem assina", async () => {
    holder.state.permission.value = "granted";
    holder.state.known.value = false;
    const wrapper = await mountSuspended(OperatorPushInvite);
    await flushPromises();
    expect(invite(wrapper)).toBe(false);
    expect(holder.state.subscribeSilently).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it("bloqueado pelo navegador, nunca convida", async () => {
    holder.state.permission.value = "denied";
    holder.state.known.value = true;
    const wrapper = await mountSuspended(OperatorPushInvite);
    await flushPromises();
    expect(invite(wrapper)).toBe(false);
    expect(holder.state.subscribeSilently).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it("se assinar sozinho falhar, o convite volta para o toque", async () => {
    holder.state.permission.value = "granted";
    holder.state.known.value = true;
    holder.state.subscribeSilently.mockReset().mockResolvedValue(false);
    const wrapper = await mountSuspended(OperatorPushInvite);
    await flushPromises();
    expect(invite(wrapper)).toBe(true);
    wrapper.unmount();
  });
});
