import { mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h, nextTick } from "vue";

import MoreBelow from "../../app/components/MoreBelow.vue";
import * as regua from "../../app/presentation/moreBelow";

// A seta senta sobre chão liso (#3589, DEV-2026-278). A lavagem é sólida na faixa da
// pílula (folga de 12 + chevron de 48 = 60 de 80px, 75%) e só dissolve acima dela; com
// o degradê inteiro, o texto atrás do chevron seguia legível. É a régua que a loja já
// aprovou (OC-33 B1, #3582), e em px como a dela (#3608): em rem a pílula dobrava com a
// fonte a 200% e saía da faixa sólida. Vale nos dois modos (na janela e contida numa
// coluna) e nas duas cores (página e cartão).
//
// O IntersectionObserver é a fronteira com o browser: controlado à mão, para o teste
// dirigir "ainda há conteúdo abaixo" em vez de torcer pelo layout do happy-dom.

type Entrada = { isIntersecting: boolean; boundingClientRect: { top: number }; rootBounds: { bottom: number } | null };
let entregar: ((entries: Entrada[]) => void) | null = null;
let mounted: Awaited<ReturnType<typeof mountSuspended>> | null = null;

beforeEach(() => {
  entregar = null;
  vi.stubGlobal("IntersectionObserver", class {
    constructor(cb: (entries: Entrada[]) => void) {
      entregar = cb;
    }
    observe() {}
    disconnect() {}
  });
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: false, media: query, addEventListener: () => {}, removeEventListener: () => {},
  }));
});

afterEach(() => {
  mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
});

/** Monta a dica numa página que rola e diz que o fim do conteúdo está bem abaixo. */
async function mostrarDica(props: { contained?: boolean; surface?: "background" | "card" }) {
  const Pagina = defineComponent({
    setup: () => () => h("main", { style: "overflow-y: auto; height: 400px" }, [h(MoreBelow, props)]),
  });
  mounted = await mountSuspended(Pagina, { attachTo: document.body });
  await nextTick();
  const limite = window.innerHeight;
  entregar?.([{ isIntersecting: false, boundingClientRect: { top: limite + 400 }, rootBounds: { bottom: limite } }]);
  await nextTick();
  await nextTick();
}

const classes = (el: Element | null | undefined) => (el?.getAttribute("class") || "").split(/\s+/).filter(Boolean);

const casos = [
  { nome: "na janela, sobre a página", props: {}, cor: "background" },
  { nome: "na janela, sobre o cartão", props: { surface: "card" as const }, cor: "card" },
  { nome: "contida, sobre a página", props: { contained: true }, cor: "background" },
  { nome: "contida, sobre o cartão", props: { contained: true, surface: "card" as const }, cor: "card" },
];

describe("MoreBelow do kit: a seta senta sobre chão liso", () => {
  it("a régua: a faixa da pílula cabe na parte sólida da lavagem, e o alcance é a altura da dica", () => {
    const { HINT_GAP, HINT_PILL, HINT_REACH, HINT_WASH } = regua as Record<string, number | undefined>;
    expect(HINT_PILL).toBe(48);
    expect(HINT_WASH).toBe(80);
    expect((HINT_GAP! + HINT_PILL!) / HINT_WASH!).toBeLessThanOrEqual(0.75);
    expect(HINT_REACH).toBe(HINT_WASH);
  });

  for (const caso of casos) {
    it(`a lavagem é sólida na faixa da pílula, em px (${caso.nome})`, async () => {
      await mostrarDica(caso.props);

      const dicas = document.querySelectorAll<HTMLElement>("[data-more-below]");
      expect(dicas).toHaveLength(1);
      const dica = dicas[0]!;

      const lavagens = dica.querySelectorAll<HTMLElement>("[data-more-below-wash]");
      expect(lavagens).toHaveLength(1);
      const lavagem = lavagens[0]!;
      // A geometria do PDV lê a lavagem como o primeiro filho da dica.
      expect(dica.firstElementChild).toBe(lavagem);
      const daLavagem = classes(lavagem);
      for (const esperada of ["h-[80px]", "bg-gradient-to-t", "from-75%", "to-transparent", `from-${caso.cor}`]) {
        expect(daLavagem).toContain(esperada);
      }

      const pilula = dica.querySelector<HTMLElement>("[data-more-below-jump]");
      expect(pilula).not.toBeNull();
      const icone = pilula!.querySelector("svg, span, i");
      expect(classes(pilula)).toContain("size-[48px]");
      expect(classes(pilula)).toContain(`bg-${caso.cor}/33`);
      expect(classes(icone)).toContain("size-[24px]");
      // A folga do chevron segue de 12px, em px.
      expect(pilula!.parentElement!.style.paddingBottom).toBe(`${regua.HINT_GAP}px`);

      const todas = [lavagem, pilula, icone].flatMap(classes);
      for (const emRem of ["size-12", "size-6", "h-16", "h-20"]) {
        expect(todas).not.toContain(emRem);
      }
    });
  }
});
