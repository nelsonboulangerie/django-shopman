// O pacote de ícones do cliente que o `@nuxt/icon` gera em `.nuxt/` (template
// `nuxt-icon-client-bundle.mjs`). O módulo o importa sem tipo; o plugin
// `iconStyles.client.ts` do kit o abre para escrever a folha única dos ícones.
declare module "#build/nuxt-icon-client-bundle" {
  import type { IconifyIcon } from "@iconify/vue";

  export function init(addIcon: (name: string, data: IconifyIcon) => unknown): void;
}
