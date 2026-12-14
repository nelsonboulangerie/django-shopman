import { getIconCSS } from "@iconify/utils/lib/css/icon";

// A folha única dos ícones do pacote do cliente (#5161, DEV-2026-1193).
//
// O `@nuxt/icon` em modo CSS cria um `<style>` com `@layer` para cada ícone que a tela
// mostra pela primeira vez, e folha nova com `@layer` faz o navegador recalcular o
// documento inteiro: 94 ms de estilo e 40 ms de layout no toque em "Mais ações do
// produto" (medido em 14/12/2026). O módulo não tem opção que registre esse CSS de
// antemão, mas não cria folha para o seletor que já acha no documento. Aqui sai, de uma
// vez, a mesma regra que ele escreveria para cada ícone (mesma função, mesmo seletor,
// mesma camada); o plugin `iconStyles.client.ts` a põe no `<head>` na carga.

type IconData = Parameters<typeof getIconCSS>[0];
type Customise = NonNullable<Parameters<typeof getIconCSS>[1]>["customise"];

export type BundledIconStyleOptions = {
  cssSelectorPrefix?: string;
  cssWherePseudo?: boolean;
  cssLayer?: string;
  customize?: Customise | null;
};

// Igual ao `escapeCssSelector` do módulo: o seletor tem de sair idêntico ao dele.
export function iconCssSelector(name: string, prefix = "i-"): string {
  return "." + (prefix + name).replace(/([^\w-])/g, "\\$1");
}

export function bundledIconStyleSheet(
  icons: ReadonlyArray<readonly [name: string, data: IconData]>,
  options: BundledIconStyleOptions = {},
): string {
  const rules = icons.map(([name, data]) => {
    const selector = iconCssSelector(name, options.cssSelectorPrefix ?? "i-");
    return getIconCSS(data, {
      iconSelector: options.cssWherePseudo === false ? selector : `:where(${selector})`,
      format: "compressed",
      customise: options.customize ?? undefined,
    });
  });
  if (!rules.length) return "";
  const css = rules.join("");
  return options.cssLayer ? `@layer ${options.cssLayer} { ${css} }` : css;
}
