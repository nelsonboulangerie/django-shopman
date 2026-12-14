import { describe, expect, it } from "vitest";
import { Fragment, h, render, type VNode } from "vue";
import { NuxtLink } from "#components";

// O link interno da barra lateral ("Início", `to: "/"`) hidrata o que o servidor mandou
// (#2473). O `NuxtNavigationMenu` desenha cada item por um `NuxtLink custom`. No servidor,
// o Nuxt devolve o nó único do slot. No navegador quem desenha é o `RouterLink` do app: o
// do vue-router também devolve o nó único; o do roteador reduzido (o que o Nuxt usa num
// app sem `app/pages/`) devolve a lista do slot, que vira um fragmento a mais, e a
// hidratação acusa "Hydration node mismatch" (servidor `<a>`, cliente fragmento). Por isso
// a Central tem página, como os outros apps.
//
// Desenhado no contexto do app de verdade (`vueApp._context`): o `mountSuspended` troca o
// `RouterLink` por um dublê, e o que se mede aqui é o que o app registrou.

/** Os nós entre o `NuxtLink` e o primeiro elemento que ele desenha. */
function chainToElement(vnode: VNode): Array<VNode["type"]> {
  const chain: Array<VNode["type"]> = [];
  let current: VNode | undefined = vnode;
  while (current && typeof current.type !== "string") {
    chain.push(current.type);
    current = current.component
      ? current.component.subTree
      : Array.isArray(current.children)
        ? (current.children[0] as VNode | undefined)
        : undefined;
  }
  return chain;
}

describe("Central: link interno da barra lateral", () => {
  it("o NuxtLink custom desenha o nó único do slot, sem fragmento a mais", () => {
    const link = h(
      NuxtLink,
      { to: "/", custom: true },
      { default: ({ href }: { href: string }) => [h("a", { href, "data-probe": "" })] },
    );
    link.appContext = useNuxtApp().vueApp._context;
    const host = document.createElement("div");
    render(link, host);

    expect(host.querySelector("a[data-probe]")?.getAttribute("href")).toBe("/");
    expect(chainToElement(link).includes(Fragment)).toBe(false);
    render(null, host);
  });
});
