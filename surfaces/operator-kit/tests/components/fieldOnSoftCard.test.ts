import { readFileSync } from "node:fs";
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, describe, expect, it } from "vitest";
import Card from "@nuxt/ui/components/Card.vue";
import Input from "@nuxt/ui/components/Input.vue";
import InputMenu from "@nuxt/ui/components/InputMenu.vue";
import InputNumber from "@nuxt/ui/components/InputNumber.vue";
import InputTags from "@nuxt/ui/components/InputTags.vue";
import Select from "@nuxt/ui/components/Select.vue";
import SelectMenu from "@nuxt/ui/components/SelectMenu.vue";
import Textarea from "@nuxt/ui/components/Textarea.vue";
import { defineComponent, h } from "vue";

import UiInput from "../../app/components/Ui/Input.vue";

// Campo dentro do cartão `soft` (cartão dentro de cartão, D1) é branco no claro (dono,
// 19/12/2026); no escuro destaca do soft pelo menos tanto quanto; fora do soft não muda. O
// fundo de cada campo montado com o tema do kit se resolve pelas classes renderizadas, pelas
// variáveis dos ancestrais (`[--x:...]`) e pelos tokens de `operator-theme.css`. O CSS de
// verdade é medido no PDV: `pos-nuxt/tests/geometry/customerFieldOnSoft.spec.ts`.
const read = (path: string) => readFileSync(new URL(path, import.meta.url), "utf8");
const THEME = read("../../app/assets/css/operator-theme.css");
type Theme = "claro" | "escuro";

function tokens(selector: string): Record<string, string> {
  const blocks = THEME.matchAll(new RegExp(`(?:^|\\n)${selector.replace(".", "\\.")}\\s*\\{([\\s\\S]*?)\\n\\}`, "g"));
  return Object.fromEntries([...blocks].flatMap((b) => [...b[1]!.matchAll(/--([\w-]+):\s*(#[0-9a-fA-F]{6}|var\(--[\w-]+\))\s*;/g)].map((m) => [m[1]!, m[2]!])));
}
const ROOT: Record<Theme, Record<string, string>> = { claro: tokens(":root"), escuro: { ...tokens(":root"), ...tokens(".dark") } };
// Utilidade de fundo → variável: as do Nuxt UI e as `--color-*` do `@theme inline` do kit.
const UTILITY: Record<string, string> = { default: "ui-bg", elevated: "ui-bg-elevated" };
for (const m of read("../../app/assets/css/operator-base.css").matchAll(/--color-([\w-]+):\s*var\(--([\w-]+)\)/g)) UTILITY[m[1]!] ??= m[2]!;

function resolve(value: string, at: Element | null, theme: Theme): string {
  const name = value.match(/^var\(--([\w-]+)\)$/)?.[1];
  if (!name) return value.toLowerCase();
  for (let el = at; el; el = el.parentElement) {
    const own = [...el.classList].map((c) => c.match(/^\[--([\w-]+):(.+)\]$/)).find((m) => m?.[1] === name);
    if (own) return resolve(own[2]!, el, theme);
  }
  expect(ROOT[theme][name], `token --${name} no tema ${theme}`).toBeDefined();
  return resolve(ROOT[theme][name]!, null, theme);
}

/** O fundo que o elemento pinta: `[cor, opacidade]` da utilidade `bg-*` sem modificador. */
function background(el: Element, theme: Theme): [string, number] {
  const cls = [...el.classList].find((c) => /^bg-[\w-]+(\/\d+)?$/.test(c) && UTILITY[c.slice(3).split("/")[0]!]);
  expect(cls, `fundo de ${el.outerHTML.slice(0, 120)}`).toBeDefined();
  const [utility, alpha] = cls!.slice(3).split("/");
  return [resolve(`var(--${UTILITY[utility!]})`, el, theme), alpha ? Number(alpha) / 100 : 1];
}

const rgb = (hex: string) => [1, 3, 5].map((i) => Number.parseInt(hex.slice(i, i + 2), 16));
const over = (top: string, alpha: number, bottom: string) =>
  `#${rgb(top).map((c, i) => Math.round(alpha * c + (1 - alpha) * rgb(bottom)[i]!).toString(16).padStart(2, "0")).join("")}`;
const lum = (hex: string) => {
  const [r, g, b] = rgb(hex).map((c) => (c / 255 <= 0.03928 ? c / 255 / 12.92 : ((c / 255 + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!;
};
const contrast = (a: string, b: string) => (Math.max(lum(a), lum(b)) + 0.05) / (Math.min(lum(a), lum(b)) + 0.05);

const items = ["Retirada", "Entrega"];
const fields = () => [
  h(Input, { placeholder: "Nome" }), h(Textarea, { placeholder: "Observações" }), h(Select, { items, placeholder: "Modo" }),
  h(SelectMenu, { items, placeholder: "Lista" }), h(InputMenu, { items, placeholder: "Busca" }), h(InputNumber, { modelValue: 1 }),
  h(InputTags, { placeholder: "Etiquetas" }), h(UiInput, { placeholder: "Documento" }),
];
const Host = defineComponent(() => () =>
  h("div", [
    h("div", { "data-place": "pagina" }, fields()),
    h(Card, null, () => [h("div", { "data-place": "cartao" }, fields()), h(Card, { variant: "soft" }, () => h("div", { "data-place": "soft" }, fields()))]),
  ]),
);

/** A superfície de cada campo: o elemento que leva o anel do `outline` (ou o `UiInput`). */
function surfaces(place: string): Element[] {
  const found = [...document.body.querySelector(`[data-place='${place}']`)!.querySelectorAll(".ring-accented, input.border-input")];
  expect(found.length, `campos montados em ${place}`).toBeGreaterThanOrEqual(8);
  return found;
}

let mounted: Awaited<ReturnType<typeof mountSuspended>> | null = null;
afterEach(() => {
  mounted?.unmount();
  mounted = null;
  document.body.innerHTML = "";
});

describe("campo de formulário dentro do cartão soft (cartão dentro de cartão)", () => {
  it("no claro cada campo dentro do soft é branco (o cartão de fora); no escuro destaca do soft tanto quanto", async () => {
    mounted = await mountSuspended(Host, { attachTo: document.body });
    const soft = document.body.querySelector("[data-place='soft']")!.closest("[data-slot='root']")!;
    const outer = soft.parentElement!.closest("[data-slot='root']")!;
    const lift: Record<Theme, number> = { claro: Infinity, escuro: Infinity };
    for (const theme of ["claro", "escuro"] as Theme[]) {
      const softOnCard = over(...background(soft, theme), background(outer, theme)[0]);
      for (const field of surfaces("soft")) {
        const [tone] = background(field, theme);
        const name = field.getAttribute("placeholder") ?? field.tagName;
        if (theme === "claro") expect(tone, `${name}: campo dentro de soft aninhado não é branco`).toBe("#ffffff");
        lift[theme] = Math.min(lift[theme], contrast(tone, softOnCard));
      }
    }
    expect(lift.escuro, "escuro: o campo destaca do soft pelo menos tanto quanto o branco no claro").toBeGreaterThanOrEqual(lift.claro);
  });

  it("fora do soft o campo não muda: tom da página, no cartão de fora e na página", async () => {
    mounted = await mountSuspended(Host, { attachTo: document.body });
    for (const field of [...surfaces("cartao"), ...surfaces("pagina")]) {
      for (const theme of ["claro", "escuro"] as Theme[]) {
        expect(background(field, theme)[0], theme).toBe(resolve("var(--background)", null, theme));
      }
    }
  });
});
