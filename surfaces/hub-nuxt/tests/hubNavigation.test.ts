import { readFileSync } from "node:fs";

import { describe, expect, it } from "vitest";

import {
  quickBarLayout,
  quickBarProblems,
  withSectionShortcuts,
} from "../../operator-kit/app/presentation/suiteChrome";
import { hubSections } from "../app/presentation/hub";

const HUB_SECTIONS = hubSections();
const WITH_SETTINGS = hubSections({ settingsUrl: "https://admin.example.test/admin/", needsCount: 3 });

// O modelo de navegação na Central (aprovado 31/10/2026, implementado app a app desde
// 02/11): o que se aplica a ela. A Central é a tela inicial e não tem trocador (o shell é
// `home`), tem uma seção só e, no celular, ganha a linha do chão.
const app = readFileSync(new URL("../app/app.vue", import.meta.url), "utf8");

describe("Central: seções", () => {
  it("Início e Precisa de você no topo, cada uma com o seu atalho", () => {
    expect(HUB_SECTIONS.map((section) => section.key)).toEqual(["home", "needs"]);
    expect(withSectionShortcuts(HUB_SECTIONS).map((section) => section.shortcut).every(Boolean)).toBe(true);
  });

  it("Precisa de você leva o número no canto do ícone, e em dia nenhum número", () => {
    expect(WITH_SETTINGS.find((section) => section.key === "needs")?.badge).toBe("3");
    expect(hubSections({ needsCount: 0 }).find((section) => section.key === "needs")?.badge).toBeUndefined();
    // Não é rota: abre a lista ao lado (a home continua limpa).
    expect(HUB_SECTIONS.find((section) => section.key === "needs")?.to).toBeUndefined();
    expect(app).toContain('@select="onSection"');
    expect(app).toMatch(/<NuxtSlideover v-model:open="needsOpen"/);
  });

  it("no celular, as duas seções vão para a barra de baixo, dentro da regra do kit", () => {
    expect(quickBarLayout(HUB_SECTIONS).shown).toBe(true);
    expect(quickBarProblems(HUB_SECTIONS)).toEqual([]);
  });

  it("Configurações no pé da barra lateral, só para quem entra no Admin (ADR-052 §7, #3798)", () => {
    const settings = WITH_SETTINGS.find((section) => section.key === "settings");
    expect(settings).toMatchObject({
      label: "Configurações",
      to: "https://admin.example.test/admin/",
      foot: true,
      where: "rail",
    });
    // Só na barra lateral (no celular, na gaveta): a barra de baixo não muda.
    expect(quickBarLayout(WITH_SETTINGS.filter((section) => section.where !== "rail")).items.map((s) => s.key)).toEqual([
      "home",
      "needs",
    ]);
    expect(hubSections({ settingsUrl: "  " }).map((section) => section.key)).toEqual(["home", "needs"]);
  });

  it("a barra lateral nasce compacta (a escolha de cada um vence)", () => {
    expect(app).toMatch(/<OperatorSuiteShell[^>]*\n\s*default-collapsed\b/);
  });

  it("nenhum nome de forma chega ao operador", () => {
    for (const section of WITH_SETTINGS) {
      expect(section.label).not.toMatch(/chão|escritório|parede|No posto|Na parede/i);
    }
  });

  it("o shell segue sem trocador (trocar de app não passa pela Central)", () => {
    expect(app).toMatch(/<OperatorSuiteShell[^>]*\n\s*home\b/);
    expect(app).not.toContain(":switcher-sections");
  });
});

describe("Central no celular: a linha do chão", () => {
  it("a página se declara compacta e põe a linha antes do cabeçalho", () => {
    expect(app).toContain("data-compact-page");
    const bar = app.indexOf("<OperatorCompactBar");
    const header = app.indexOf("<OperatorPageHeader");
    expect(bar).toBeGreaterThan(-1);
    expect(bar).toBeLessThan(header);
  });

  it("a leitura vira o ponto do selo, e o ⋮ é o mesmo da mesa", () => {
    const bar = app.slice(app.indexOf("<OperatorCompactBar"), app.indexOf("<OperatorPageHeader"));
    expect(bar).toContain(':tone="compactTone"');
    expect(bar).toContain(':time="readClock"');
    expect(bar).toContain(':conn-label="HUB_REFRESH_LABEL"');
    expect(bar).toContain(':options="headerActions"');
  });

  it("o selo diz só Central, e a saudação é o <h1> da página, só no celular (dono, 04/11)", () => {
    const bar = app.slice(app.indexOf("<OperatorCompactBar"), app.indexOf("<OperatorPageHeader"));
    expect(bar).toContain("seal-app-as-title");
    const greeting = app.indexOf("data-hub-phone-greeting");
    const apps = app.indexOf('id="hub-apps-title"');
    expect(greeting).toBeGreaterThan(-1);
    expect(greeting).toBeLessThan(apps);
    // O `md:hidden` mora no invólucro da saudação com a hora (01/12 e 02/12/2026).
    const head = app.indexOf("data-hub-phone-head");
    expect(head).toBeGreaterThan(-1);
    expect(head).toBeLessThan(greeting);
    expect(app.slice(app.lastIndexOf("<div", head), head)).toContain("md:hidden");
    expect(app.slice(head, greeting)).toContain("<h1");
  });

  it("aviso de tela só pela prop `alerts` do cabeçalho, nunca NuxtAlert solto", () => {
    expect(app).not.toContain("<NuxtAlert");
    expect(app).toContain(':alerts="alerts"');
  });
});
