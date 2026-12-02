import table from "./app-identity.json";

/**
 * IDENTIDADE DOS APPS DE OPERADOR — fonte única.
 *
 * Rótulo, símbolo e cor de um app estavam escritos em seis lugares (nuxt.config,
 * package.json, tools/pwa-gate, app.vue duas vezes, PWA_ICONS.md) e o inevitável
 * aconteceu: a Central tinha ícone cinza-ardósia e barra de título vinho, o Gestor se
 * chamava "Gestor" na janela e "Gestor de Pedidos" no launcher, a Cozinha era "KDS" no
 * título e "Cozinha" no rail. Agora tudo sai daqui.
 *
 * A tabela mora em `app-identity.json` — dado puro, que o `.mjs` do gerador de ícones e
 * o gate de PWA leem sem compilar TypeScript. Este módulo é a leitura tipada dela, e é
 * onde mora a prosa.
 *
 * Três regras que a tabela carrega:
 *
 *   1. **O rótulo é só o app.** O nome instalado é `"<casa> · <rótulo>"`, e a casa vem
 *      do `Shop.short_name` do Django em runtime — nunca do código. Separador é sempre
 *      o ponto médio; hífen na barra de título é o que o dono não quer ver.
 *   2. **A cor do app é UMA.** O mesmo `color` pinta o fundo do ícone gerado, a barra
 *      de título da janela do app instalado (`theme_color`) e a barra do navegador no
 *      Android. Ícone e janela não podem divergir: é por essa cor que o operador sabe
 *      em qual app está antes de ler qualquer palavra.
 *   3. **A tela de abertura é a tela do app.** O `background_color` do manifesto é o
 *      `--background` do tema do operador (`operator-theme.css`), claro ou escuro
 *      conforme o app. Valor avulso faz o splash piscar uma cor que nenhuma tela usa.
 */
export interface OperatorAppIdentity {
  /** Rótulo do app ("PDV"), e só ele: a casa entra em runtime. */
  label: string;
  /**
   * Rótulo curto, onde o nome inteiro não cabe ao lado de outra coisa (a coluna do app na
   * fila "Precisa de você" da Central: "Gestor"). Ausente = o próprio `label`.
   */
  shortLabel?: string;
  /** Frase do manifesto. Sem o nome da casa — ela é dado do tenant. */
  description: string;
  /**
   * Símbolo Iconify do ícone gerado (`<coleção>:<nome>`) — ver PWA_ICONS.md. É também o
   * que a tela desenha quando o PNG não carrega: um nome só, para a reserva nunca
   * divergir da arte (a Produção mostrava um croissant onde a arte é a baguete).
   */
  symbol: string;
  /** Cor de fundo do ícone = cor da barra de título do app instalado. */
  color: string;
  /**
   * Artigo definido do rótulo ("o PDV", "a Central", "as Compras"). Existe para que o
   * verbo fique no componente e a gramática no app: "Instale {artigo} {rótulo}".
   */
  article: string;
  /** App escuro por padrão (só a Cozinha): muda a tela de abertura, não a cor do app. */
  dark?: boolean;
  /**
   * Arte aprovada da aba (SVG relativo ao `operator-kit`, DEV-2026-110). Presente, o
   * gerador publica o SVG como está e rasteriza o `.ico` dele, em vez da fórmula.
   */
  favicon?: string;
  /**
   * Pasta de arte pronta (relativa ao `operator-kit`): os PNGs PWA saem dela como estão.
   * Só o hub, a tela inicial do sistema, que veste o ✦ de Nelson · Shopman (01/12/2026).
   */
  art?: string;
}

export type OperatorAppRef = keyof typeof table.apps;

/** Desenho creme de todos os ícones da família. */
export const OPERATOR_ICON_FOREGROUND = table.foreground;

/** `?v=` dos PNGs. Sobe junto com a forma/desenho — ver PWA_ICONS.md. */
export const OPERATOR_ASSET_VERSION = table.assetVersion;

/** `--background` do `operator-theme.css`, nos dois temas. */
export const OPERATOR_CANVAS = table.canvas;

export const OPERATOR_APPS = table.apps as Record<OperatorAppRef, OperatorAppIdentity>;

export function operatorAppIdentity(app: string): OperatorAppIdentity {
  const identity = OPERATOR_APPS[app as OperatorAppRef];
  if (!identity) throw new TypeError(`app de operador desconhecido: ${app}`);
  return identity;
}

/** O `ref` do tile da Central chama o Gestor de pedidos de `gestor`; os outros batem com a chave. */
const TILE_REF_TO_APP: Record<string, OperatorAppRef> = { gestor: "orders" };

/** O app de um tile da Central, ou `undefined` para o que não é app de operador (a Loja). */
export function operatorAppForTile(ref: string): OperatorAppIdentity | undefined {
  return OPERATOR_APPS[TILE_REF_TO_APP[ref] ?? (ref as OperatorAppRef)];
}

/** Os três PNGs que todo app de operador publica, iguais em todos — só o desenho muda. */
export function operatorAppIcons(version = OPERATOR_ASSET_VERSION) {
  return [
    { src: `/pwa/pwa-192x192.png?v=${version}`, sizes: "192x192", type: "image/png", purpose: "any" as const },
    { src: `/pwa/pwa-512x512.png?v=${version}`, sizes: "512x512", type: "image/png", purpose: "any" as const },
    { src: `/pwa/maskable-512x512.png?v=${version}`, sizes: "512x512", type: "image/png", purpose: "maskable" as const },
  ];
}

/** O ícone que o rail e o gate de login mostram como identidade do app. */
export function operatorAppIconSrc(version = OPERATOR_ASSET_VERSION): string {
  return `/pwa/pwa-64x64.png?v=${version}`;
}

/**
 * A raiz do app que um link aponta, para achar os ícones que ELE publica: o caminho do
 * app na suíte (`https://sistema.…/pdv/` → `https://sistema.…/pdv/`, ADR-052) ou, fora
 * dela (dev, uma porta por app), a origem. O caminho de um segmento só conta como
 * montado, com ou sem a barra final: o servidor manda a base sem ela (`…/pdv`, o
 * `rstrip("/")` dos settings). Caminho mais fundo é rota dentro do app.
 */
export function operatorAppRootUrl(url: string): string {
  const parsed = new URL(url);
  const segment = /^\/([a-z][a-z0-9-]*)\/?$/.exec(parsed.pathname)?.[1];
  return `${parsed.origin}/${segment ? `${segment}/` : ""}`;
}

/** Ícone de 192 px dos atalhos do manifesto — a mesma arte, no tamanho que o SO pede. */
export function operatorShortcutIconSrc(version = OPERATOR_ASSET_VERSION): string {
  return `/pwa/pwa-192x192.png?v=${version}`;
}

export type OperatorAppPreposition = "de" | "a" | "em";

/** "o" vira "do"/"ao"/"no"; "a" vira "da"/"à"/"na"; idem no plural. */
const CONTRACTIONS: Record<string, Record<OperatorAppPreposition, string>> = {
  o: { de: "do", a: "ao", em: "no" },
  a: { de: "da", a: "à", em: "na" },
  os: { de: "dos", a: "aos", em: "nos" },
  as: { de: "das", a: "às", em: "nas" },
};

/**
 * O nome do app com o artigo dele, já contraído com a preposição: "o PDV", "ao PDV",
 * "à Central", "da Central". A gramática mora com a identidade para a frase não
 * congelar o gênero do rótulo num literal ("Voltar ao" + um rótulo feminino).
 */
export function operatorAppNamed(app: OperatorAppRef, preposition?: OperatorAppPreposition): string {
  const { article, label } = OPERATOR_APPS[app];
  if (!preposition) return `${article} ${label}`;
  const contraction = CONTRACTIONS[article.toLowerCase()]?.[preposition];
  return contraction ? `${contraction} ${label}` : `${preposition} ${article} ${label}`;
}
