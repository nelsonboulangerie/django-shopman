import { addIcon, getIcon } from "@iconify/vue";
import { init as initClientBundle } from "#build/nuxt-icon-client-bundle";

import { bundledIconStyleSheet, type BundledIconStyleOptions } from "../utils/bundledIconStyles";

// O CSS de todo ícone do pacote do cliente entra no `<head>` na carga, numa folha só
// (#5161, DEV-2026-1193). Sem isto, o primeiro ícone novo de cada menu, aviso ou estado
// vazio criava uma folha com `@layer` no meio do toque e o documento inteiro era
// recalculado (ver `utils/bundledIconStyles.ts`).
//
// Roda antes de a tela montar: o `@nuxt/icon` lê os seletores do documento no primeiro
// ícone que desenha e, achando o seletor, não cria folha. O pacote é o do próprio módulo
// (`#build/nuxt-icon-client-bundle`), aberto com o `addIcon` da MESMA cópia do
// `@iconify/vue` que ele usa: o `dedupe` do `nuxt.config.ts` do kit garante a cópia
// única, e sem ele o pacote ficaria registrado numa cópia que o módulo não lê.
// Ícone fora do pacote, ou com `customize` próprio, segue pelo caminho do módulo.
export default defineNuxtPlugin({
  name: "operator-kit:icon-styles",
  setup() {
    const options = useAppConfig().icon as BundledIconStyleOptions & { mode?: string };
    if (options?.mode !== "css") return;

    const names: string[] = [];
    initClientBundle((name, data) => {
      addIcon(name, data);
      names.push(name);
    });

    const icons = names.flatMap((name) => {
      const data = getIcon(name);
      return data ? [[name, data] as const] : [];
    });
    const css = bundledIconStyleSheet(icons, options);
    if (!css) return;

    const style = document.createElement("style");
    style.dataset.operatorKitIcons = String(icons.length);
    style.textContent = css;
    // Mesmo lugar em que o módulo põe as folhas dele (`style-order.js`): com camada, no
    // fim do `<head>`, para a ordem das camadas ser a que a folha do Tailwind já declarou;
    // sem camada, antes da primeira folha, para qualquer regra do app vencer a do ícone.
    const first = options.cssLayer ? null : document.head.querySelector('style, link[rel="stylesheet"]');
    if (first) document.head.insertBefore(style, first);
    else document.head.appendChild(style);
  },
});
