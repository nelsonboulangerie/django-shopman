// O rail da suíte em três estados (PR-K4; dono, 08/10/2026, PR #1539):
//
// - um botão só na barra do topo percorre aberto → compacto → oculto → aberto, e o
//   ícone e o nome dizem o PRÓXIMO estado; a tecla C faz o mesmo;
// - oculto = o sidebar não montado; ao voltar dele, o rail volta ABERTO, mesmo com o
//   cookie do DashboardGroup dizendo compacto;
// - sinais: ponto de estado ou número, com "Seção · estado" ou "Seção · N pendências"
//   no tooltip e no nome acessível; compacto, o chip vai no canto do ícone; aberto, o
//   mesmo chip vai na ponta direita da linha.
import { mockNuxtImport, mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { TooltipProvider } from "reka-ui";
import { defineComponent, h, nextTick, type VueWrapper } from "vue";

import DashboardSidebar from "@nuxt/ui/components/DashboardSidebar.vue";
import NavigationMenu from "@nuxt/ui/components/NavigationMenu.vue";
import Popover from "@nuxt/ui/components/Popover.vue";
import OperatorPageHeader from "../../app/components/OperatorPageHeader.vue";
import OperatorSuiteShell from "../../app/components/OperatorSuiteShell.vue";
import type { OperatorSection } from "../../app/presentation/appBar";

const SECTIONS: OperatorSection[] = [
  { key: "orders", label: "Pedidos", icon: "i-lucide-clipboard-list", to: "/", badge: "1" },
  { key: "exit", label: "Saída", icon: "i-lucide-package-check", to: "/exit", badge: "3", tone: "error" },
  { key: "history", label: "Histórico", icon: "i-lucide-history", to: "/history", badge: "120" },
  { key: "feeds", label: "Canais", icon: "i-lucide-monitor-play", to: "/feeds", attention: "1 desligado" },
  { key: "catalog", label: "Catálogo", icon: "i-lucide-book-open", to: "/catalog" },
  { key: "settings", label: "Ajustes", icon: "i-lucide-settings", to: "/settings", foot: true },
];

const { navigate } = await vi.hoisted(async () => ({ navigate: vi.fn() }));
mockNuxtImport("navigateTo", () => navigate);

const stubs = {
  Icon: true,
  ClientOnly: { template: "<div><slot /></div>" },
  OperatorInbox: { props: ["placement"], template: '<div data-inbox-stub :data-placement="placement" />' },
  OperatorUrgentAlert: true,
  OperatorSuiteSearch: true,
  OperatorSwitcher: {
    props: ["sections", "current"],
    emits: ["select", "lock"],
    template:
      '<div data-switcher-stub :data-current="current" :data-sections="sections.map((s) => s.key).join(\',\')"><button data-switcher-pick-board @click="$emit(\'select\', \'board\')" /></div>',
  },
};

const mounted: VueWrapper[] = [];
let storageCounter = 0;

beforeEach(() => {
  vi.stubGlobal("useColorMode", () => ({ value: "light", preference: "light" }));
  // O desktop (a partir de lg): os três estados só valem nele.
  vi.stubGlobal(
    "matchMedia",
    (query: string) => ({
      matches: /min-width:\s*1024px/.test(query) || /min-width:\s*768px/.test(query),
      media: query,
      onchange: null,
      addEventListener: () => {},
      removeEventListener: () => {},
      addListener: () => {},
      removeListener: () => {},
      dispatchEvent: () => false,
    }),
  );
  navigate.mockReset();
});
afterEach(() => {
  for (const wrapper of mounted.splice(0)) wrapper.unmount();
  vi.unstubAllGlobals();
});

async function mountShell(props: Record<string, unknown> = {}) {
  // Uma chave por teste: os cookies (oculto e `{ size, collapsed }`) não vazam.
  storageCounter += 1;
  const shellProps = {
    storageKey: `shell-test-${storageCounter}`,
    sections: SECTIONS,
    label: "Seções do Gestor",
    operatorName: "Ana Ferreira",
    ...props,
  };
  // O app monta o `NuxtApp` (TooltipProvider); aqui, só o provider do Reka.
  const Host = defineComponent({
    setup: () => () =>
      h(TooltipProvider, null, () =>
        h(OperatorSuiteShell, shellProps, {
          default: () => h(OperatorPageHeader, { title: "Pedidos" }),
        }),
      ),
  });
  const wrapper = await mountSuspended(Host, { global: { stubs } });
  mounted.push(wrapper as unknown as VueWrapper);
  return wrapper;
}

async function settle() {
  await nextTick();
  await nextTick();
  await nextTick();
}

function railState(wrapper: Awaited<ReturnType<typeof mountShell>>) {
  return wrapper.get("[data-operator-suite-shell]").attributes("data-rail-state");
}

function railLinks(wrapper: Awaited<ReturnType<typeof mountShell>>) {
  return wrapper.findAll("[data-suite-rail-navigation] [data-section]");
}

// A primeira montagem paga a compilação da árvore inteira do shell (rail, barra
// inferior, cabeçalho, menus do Nuxt UI): 0,3 s com a máquina livre, 1,3 s com a
// suíte toda em paralelo, e passava dos 5 s do teste com a máquina carregada. Ela sai
// do primeiro teste e vem para cá, uma vez, com prazo de gancho próprio (30 s); cada
// teste mede só o próprio comportamento.
beforeAll(async () => {
  vi.stubGlobal("useColorMode", () => ({ value: "light", preference: "light" }));
  const warm = await mountShell();
  warm.unmount();
  vi.unstubAllGlobals();
}, 30_000);

describe("OperatorSuiteShell: os três estados", () => {
  it("o botão da barra percorre aberto → compacto → oculto → aberto e diz o próximo", async () => {
    const wrapper = await mountShell();
    const cycle = () => wrapper.get("[data-rail-cycle]");

    expect(railState(wrapper)).toBe("open");
    expect(cycle().attributes("aria-label")).toBe("Compactar a barra lateral");
    expect(wrapper.get("[data-suite-rail]").attributes("data-collapsed")).toBe("false");

    await cycle().trigger("click");
    await settle();
    expect(railState(wrapper)).toBe("compact");
    expect(cycle().attributes("aria-label")).toBe("Ocultar a barra lateral");
    expect(wrapper.get("[data-suite-rail]").attributes("data-collapsed")).toBe("true");

    await cycle().trigger("click");
    await settle();
    expect(railState(wrapper)).toBe("hidden");
    expect(cycle().attributes("aria-label")).toBe("Mostrar a barra lateral");
    // Oculto é o sidebar não montado.
    expect(wrapper.find("[data-suite-rail]").exists()).toBe(false);
    // Sem o rail na tela, Avisos sobe para a barra do topo.
    expect(wrapper.get("[data-inbox-stub]").attributes("data-placement")).toBe("header");

    await cycle().trigger("click");
    await settle();
    expect(cycle().attributes("aria-label")).toBe("Compactar a barra lateral");
    expect(railState(wrapper)).toBe("open");
  });

  it("volta do oculto para ABERTO, mesmo com o cookie do sidebar dizendo compacto", async () => {
    const wrapper = await mountShell();
    await wrapper.get("[data-rail-cycle]").trigger("click"); // compacto (gravado no cookie)
    await settle();
    await wrapper.get("[data-rail-cycle]").trigger("click"); // oculto
    await settle();
    await wrapper.get("[data-rail-cycle]").trigger("click"); // aberto
    await settle();
    expect(wrapper.get("[data-suite-rail]").attributes("data-collapsed")).toBe("false");
    expect(railState(wrapper)).toBe("open");
    // E o rail aberto diz o nome das seções.
    expect(wrapper.get("[data-suite-rail-navigation]").text()).toContain("Pedidos");
  });

  it("com `defaultCollapsed`, nasce compacta para quem ainda não escolheu (a Central)", async () => {
    const wrapper = await mountShell({ defaultCollapsed: true });
    expect(railState(wrapper)).toBe("compact");
    expect(wrapper.get("[data-suite-rail]").attributes("data-collapsed")).toBe("true");
  });

  it("com `defaultCollapsed`, a escolha gravada de deixar aberta vence o padrão", async () => {
    const storageKey = "shell-test-escolha-aberta";
    document.cookie = `${storageKey}-sidebar-suite=${encodeURIComponent(JSON.stringify({ size: 14, collapsed: false }))}; path=/`;
    const wrapper = await mountShell({ defaultCollapsed: true, storageKey });
    expect(railState(wrapper)).toBe("open");
    expect(wrapper.get("[data-suite-rail]").attributes("data-collapsed")).toBe("false");
    document.cookie = `${storageKey}-sidebar-suite=; path=/; max-age=0`;
  });

  it("a tecla C faz o mesmo percurso", async () => {
    const wrapper = await mountShell();
    const press = async () => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "c", code: "KeyC", cancelable: true }));
      await settle();
    };
    await press();
    expect(railState(wrapper)).toBe("compact");
    await press();
    expect(railState(wrapper)).toBe("hidden");
    await press();
    expect(railState(wrapper)).toBe("open");
  });

  it("a ajuda de atalhos ensina a tecla C", async () => {
    const wrapper = await mountShell();
    expect(wrapper.findComponent({ name: "OperatorShortcutsHelp" }).props("rail")).toBe(true);
  });

  it("o rail é das peças oficiais, sem :ui por instância", async () => {
    const wrapper = await mountShell();
    const sidebar = wrapper.findComponent(DashboardSidebar);
    expect(sidebar.props()).toMatchObject({
      collapsible: true,
      resizable: true,
      collapsedSize: 4,
      minSize: 12,
      maxSize: 20,
    });
    expect(sidebar.props("ui")).toBeUndefined();
    const menu = wrapper.findComponent(NavigationMenu);
    expect(menu.props()).toMatchObject({ orientation: "vertical", tooltip: true, popover: true });
  });
});

describe("OperatorSuiteShell: os sinais", () => {
  it("tooltip e nome acessível: 'Seção · estado' ou 'Seção · N pendências'", async () => {
    const wrapper = await mountShell();
    expect(railLinks(wrapper).map((link) => link.attributes("aria-label"))).toEqual([
      "Pedidos · 1 pendência",
      "Saída · 3 pendências",
      "Histórico · 120 pendências",
      "Canais · 1 desligado",
      "Catálogo",
    ]);
  });

  it("aberto: o chip vai na ponta direita da linha, com '99+' acima de 99", async () => {
    const wrapper = await mountShell();
    const trailing = wrapper.findAll('[data-suite-rail-navigation] [data-slot="linkTrailing"] [data-slot="base"]');
    expect(trailing).toHaveLength(4);
    expect(trailing.map((chip) => chip.text())).toEqual(["1", "3", "99+", ""]);
    expect(wrapper.find('[data-suite-rail-navigation] [data-slot="linkLeadingChip"]').exists()).toBe(false);
  });

  it("compacto: o mesmo chip vai no canto do ícone, e nada no fim da linha", async () => {
    const wrapper = await mountShell();
    await wrapper.get("[data-rail-cycle]").trigger("click");
    await settle();
    expect(wrapper.find('[data-suite-rail-navigation] [data-slot="linkTrailing"] [data-slot="base"]').exists()).toBe(false);
    const corner = wrapper.findAll('[data-suite-rail-navigation] [data-slot="linkLeadingChip"]');
    expect(corner).toHaveLength(4);
    expect(corner.map((chip) => chip.text())).toEqual(["1", "3", "99+", ""]);
    // O nome acessível não muda com o estado.
    expect(railLinks(wrapper)[1]!.attributes("aria-label")).toBe("Saída · 3 pendências");
  });

  it("a seção ativa é marcada para leitor de tela", async () => {
    const wrapper = await mountShell({ current: "feeds" });
    const links = railLinks(wrapper);
    expect(links[3]!.attributes("aria-current")).toBe("page");
    expect(links[0]!.attributes("aria-current")).toBeUndefined();
  });
});

describe("OperatorSuiteShell: o que o shell já fazia", () => {
  it("o pé: seção do pé, Atalhos só com ponteiro fino, Bloquear, Avisos e o operador", async () => {
    const wrapper = await mountShell();
    const footer = wrapper.get("[data-suite-rail-footer]");
    expect(footer.find('[data-section="settings"]').exists()).toBe(true);
    expect(footer.get("[data-rail-shortcuts]").classes()).toContain("pointer-fine:flex");
    expect(footer.find("[data-inbox-stub]").attributes("data-placement")).toBe("rail");
    await footer.get("[data-rail-lock]").trigger("click");
    expect(wrapper.findComponent(OperatorSuiteShell).emitted("lock")).toHaveLength(1);
    expect(footer.find("[data-suite-rail-menu]").exists()).toBe(true);
  });

  it("o menu do operador cabe na tela do celular (beta 05/11, CEN-08)", async () => {
    // Na mesa: ao lado do rail.
    const desk = await mountShell();
    const deskMenu = desk
      .findAllComponents(Popover)
      .find((popover) => popover.find("[data-suite-rail-menu]").exists())!;
    expect(deskMenu.props("content")).toMatchObject({ side: "right", collisionPadding: 16 });

    // No celular (gaveta): para cima, dentro da tela, nunca mais largo que ela.
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: /max-width/.test(query),
      media: query,
      onchange: null,
      addEventListener: () => {},
      removeEventListener: () => {},
      addListener: () => {},
      removeListener: () => {},
      dispatchEvent: () => false,
    }));
    const phone = await mountShell();
    await settle();
    const phoneMenu = phone
      .findAllComponents(Popover)
      .find((popover) => popover.find("[data-suite-rail-menu]").exists())!;
    expect(phoneMenu.props("content")).toMatchObject({ side: "top", collisionPadding: 16 });
    await phone.get("[data-suite-rail-menu]").trigger("click");
    await settle();
    const content = document.querySelector<HTMLElement>("[data-suite-rail-menu-content]");
    expect(content, "o menu do operador abriu").not.toBeNull();
    expect(content!.className).toContain("max-w-[calc(100vw-2rem)]");
  });

  it("sem operador, sem Bloquear e sem menu do operador", async () => {
    const wrapper = await mountShell({ operatorName: undefined });
    expect(wrapper.find("[data-rail-lock]").exists()).toBe(false);
    expect(wrapper.find("[data-suite-rail-menu]").exists()).toBe(false);
  });

  it("Alt+N leva à seção N; '?' abre a ajuda de atalhos", async () => {
    await mountShell();
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "2", code: "Digit2", altKey: true, cancelable: true }));
    expect(navigate).toHaveBeenCalledWith("/exit");
    useOperatorShortcuts().open.value = false;
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "?", code: "Slash", shiftKey: true, cancelable: true }));
    expect(useOperatorShortcuts().open.value).toBe(true);
    useOperatorShortcuts().open.value = false;
  });

  it("seção com endereço de fora (a Saída da Cozinha, no Gestor) vai como link de fora", async () => {
    const outside = { key: "exit", label: "Saída", icon: "lucide:package-check", to: "https://gestor.example/?columns=expedition" };
    await mountShell({ sections: [SECTIONS[0], outside] });
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "2", code: "Digit2", altKey: true, cancelable: true }));
    expect(navigate).toHaveBeenCalledWith(outside.to, { external: true });
  });

});

describe("OperatorSuiteShell: a variante início (a Central)", () => {
  it("fora da Central, o selo do topo da barra lateral leva de volta a ela", async () => {
    const wrapper = await mountShell();
    const seal = wrapper.get("[data-suite-rail] [data-page-header-app]");
    expect(seal.attributes("aria-label")).toMatch(/voltar/);
    expect(seal.find("[data-page-header-app-back]").exists()).toBe(true);
  });

  it("na Central (`home`), o selo é só identidade: sem voltar, sem link para si mesma", async () => {
    const wrapper = await mountShell({ home: true });
    const seal = wrapper.get("[data-suite-rail] [data-page-header-app]");
    expect(seal.attributes("aria-label") ?? "").not.toMatch(/voltar/);
    expect(seal.attributes("href")).toBeUndefined();
    expect(seal.find("[data-page-header-app-back]").exists()).toBe(false);
  });
});

describe("OperatorSuiteShell: a barra inferior (o menu rápido)", () => {
  function quickLinks(wrapper: Awaited<ReturnType<typeof mountShell>>) {
    return wrapper.findAll("[data-operator-quick-bar] [data-section]");
  }

  it("embaixo, abaixo de lg, com a área segura do iPhone", async () => {
    const wrapper = await mountShell();
    const tabs = wrapper.get("[data-operator-suite-tabs]");
    expect(tabs.classes()).toEqual(expect.arrayContaining(["lg:hidden", "pb-[env(safe-area-inset-bottom)]"]));
  });

  it("o desenho do exemplo oficial 'With bottom tab bar', num componente do kit", async () => {
    const wrapper = await mountShell();
    const menus = wrapper.findAllComponents(NavigationMenu);
    // A barra lateral usa o menu vertical; o horizontal é o da barra inferior.
    const bar = menus.find((menu) => menu.props("orientation") === "horizontal")!;
    expect(wrapper.find("[data-operator-quick-bar]").exists()).toBe(true);
    expect(bar.props("ui").root).toContain("justify-around border-t border-default py-2");
    expect(bar.props("ui").linkLeadingIcon).toBe("size-5");
    expect(bar.props("ui").linkLabel).toContain("text-[10px]/3 font-normal");
    // O rótulo quebra em vez de cortar (cópia da casa não se corta): sem o `truncate`
    // do oficial, e com a margem lateral mínima para caber a 320 px.
    expect(bar.props("ui").linkLabel).toContain("text-clip whitespace-normal");
    expect(bar.props("ui").link).toContain("flex-col gap-1 px-1");
    // Itens espalhados por igual na largura (decisão do dono, 08/10).
    expect(bar.props("ui").list).toContain("w-full");
    expect(bar.props("ui").item).toContain("flex-1");
    expect(bar.props("ui").root).toContain("[&>div]:flex-1");
  });

  it("sem declaração: as primeiras 4 seções e 'Mais', que abre a gaveta", async () => {
    const wrapper = await mountShell();
    expect(quickLinks(wrapper).map((link) => link.attributes("data-section"))).toEqual(["orders", "exit", "history", "feeds"]);
    const more = wrapper.get("[data-operator-quick-bar] [data-quick-bar-more]");
    expect(more.text()).toBe("Mais");
    expect(wrapper.findComponent(DashboardSidebar).props("open")).toBe(false);
    await more.trigger("click");
    await settle();
    expect(wrapper.findComponent(DashboardSidebar).props("open")).toBe(true);
  });

  it("a mesma descrição e o mesmo chip da barra lateral", async () => {
    const wrapper = await mountShell();
    expect(quickLinks(wrapper).map((link) => link.attributes("aria-label"))).toEqual([
      "Pedidos · 1 pendência",
      "Saída · 3 pendências",
      "Histórico · 120 pendências",
      "Canais · 1 desligado",
    ]);
    const chips = wrapper.findAll('[data-operator-quick-bar] [data-slot="linkLeadingChip"]');
    expect(chips.map((chip) => chip.text())).toEqual(["1", "3", "99+", ""]);
  });

  it("uma seção só: a barra inferior não aparece (o ☰ já dá o menu completo)", async () => {
    const wrapper = await mountShell({ sections: SECTIONS.slice(0, 1) });
    expect(wrapper.find("[data-operator-suite-tabs]").exists()).toBe(false);
    expect(wrapper.find("[data-operator-quick-bar]").exists()).toBe(false);
    const two = await mountShell({ sections: SECTIONS.slice(0, 2) });
    expect(two.findAll("[data-operator-quick-bar] [data-section]")).toHaveLength(2);
  });

  it("5 declaradas: as cinco, sem 'Mais'", async () => {
    const sections = SECTIONS.map((section) => ({ ...section, quick: section.key !== "catalog" }));
    const wrapper = await mountShell({ sections });
    expect(quickLinks(wrapper).map((link) => link.attributes("data-section"))).toEqual(["orders", "exit", "history", "feeds", "settings"]);
    expect(wrapper.find("[data-quick-bar-more]").exists()).toBe(false);
  });
});

// O modelo de navegação (dono, 31/10/2026) entra por app: só o shell que recebe
// `switcherSections` troca o ☰ e a barra de baixo pelo trocador. Os outros apps ficam
// exatamente como estavam (a barra inferior acima prova isso sem a prop).
describe("OperatorSuiteShell: o trocador (opt-in por app)", () => {
  const FORMS: OperatorSection[] = SECTIONS.map((section) => ({
    ...section,
    form: section.key === "orders" || section.key === "exit" ? "floor" : "office",
  }));

  function switcherOpen() {
    return useState<boolean>("suite-switcher-open").value;
  }

  it("sem switcherSections: nem trocador, e o selo da barra lateral volta à Central", async () => {
    const wrapper = await mountShell();
    expect(wrapper.find("[data-switcher-stub]").exists()).toBe(false);
    const seal = wrapper.get("[data-suite-rail] [data-page-header-app]");
    expect(seal.attributes("aria-label")).toMatch(/voltar/);
    expect(seal.attributes("aria-haspopup")).toBeUndefined();
  });

  it("tela do chão: sem barra de seções embaixo; o selo abre o trocador", async () => {
    useState("suite-switcher-open").value = false;
    const wrapper = await mountShell({ switcherSections: FORMS, current: "orders" });
    expect(wrapper.find("[data-operator-quick-bar]").exists()).toBe(false);
    expect(wrapper.get("[data-switcher-stub]").attributes("data-sections")).toBe(
      "orders,exit,history,feeds,catalog,settings",
    );
    const seal = wrapper.get("[data-suite-rail] [data-page-header-app]");
    expect(seal.attributes("aria-label")).toMatch(/trocar de seção ou de app/);
    expect(seal.attributes("aria-haspopup")).toBe("dialog");
    expect(seal.attributes("href")).toBeUndefined();
    await seal.trigger("click");
    expect(switcherOpen()).toBe(true);
  });

  it("tela do escritório: a barra de baixo tem só o escritório", async () => {
    const wrapper = await mountShell({ switcherSections: FORMS, current: "history" });
    expect(
      wrapper.findAll("[data-operator-quick-bar] [data-section]").map((link) => link.attributes("data-section")),
    ).toEqual(["history", "feeds", "catalog", "settings"]);
  });

  it("com floorBar, a tela do chão leva a barra de baixo só com o chão", async () => {
    const wrapper = await mountShell({ switcherSections: FORMS, current: "orders", floorBar: true });
    const links = wrapper.findAll("[data-operator-quick-bar] [data-section]");
    expect(links.map((link) => link.attributes("data-section"))).toEqual(["orders", "exit"]);
    expect(links[0]!.attributes("aria-current")).toBe("page");
  });

  it("tela do escritório com floorBar, sem officeUsesFloorBar: segue a do escritório", async () => {
    const wrapper = await mountShell({ switcherSections: FORMS, current: "history", floorBar: true });
    expect(
      wrapper.findAll("[data-operator-quick-bar] [data-section]").map((link) => link.attributes("data-section")),
    ).toEqual(["history", "feeds", "catalog", "settings"]);
  });

  // O Compras (dono, 04/11/2026): a Base é o escritório inteiro, uma seção só. Com a
  // opção, ela leva a barra do chão, sem nenhuma acesa.
  it("com officeUsesFloorBar, a tela do escritório leva a barra do chão, nenhuma acesa", async () => {
    const wrapper = await mountShell({
      switcherSections: FORMS,
      current: "history",
      floorBar: true,
      officeUsesFloorBar: true,
    });
    const links = wrapper.findAll("[data-operator-quick-bar] [data-section]");
    expect(links.map((link) => link.attributes("data-section"))).toEqual(["orders", "exit"]);
    expect(links.some((link) => link.attributes("aria-current") === "page")).toBe(false);
  });

  it("escritório com mais seções do que cabem: 'Mais' abre o trocador, não a gaveta", async () => {
    useState("suite-switcher-open").value = false;
    const extra: OperatorSection[] = [
      ...FORMS,
      { key: "customers", label: "Clientes", icon: "i-lucide-users", to: "/customers", form: "office" },
      { key: "channels", label: "Postos", icon: "i-lucide-monitor", to: "/stations", form: "office" },
    ];
    const wrapper = await mountShell({ sections: extra, switcherSections: extra, current: "history" });
    await wrapper.get("[data-operator-quick-bar] [data-quick-bar-more]").trigger("click");
    await settle();
    expect(switcherOpen()).toBe(true);
    expect(wrapper.findComponent(DashboardSidebar).props("open")).toBe(false);
  });

  it("seção sem rota escolhida no trocador chega ao app como select (gesto do app)", async () => {
    const wrapper = await mountShell({ switcherSections: FORMS, current: "orders" });
    await wrapper.get("[data-switcher-pick-board]").trigger("click");
    expect(wrapper.findComponent(OperatorSuiteShell).emitted("select")?.at(-1)).toEqual(["board"]);
  });

  it("tela fora das seções (o item aberto) usa a forma declarada pelo app", async () => {
    const wrapper = await mountShell({ switcherSections: FORMS, current: "unknown", defaultForm: "floor" });
    expect(wrapper.find("[data-operator-quick-bar]").exists()).toBe(false);
  });
});
