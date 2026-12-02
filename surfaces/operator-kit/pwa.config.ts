import { addPlugin, addServerHandler, createResolver, defineNuxtModule, installModule } from "@nuxt/kit";
import type { NuxtConfig } from "@nuxt/schema";
import VitePwaModule from "@vite-pwa/nuxt";
import type { ModuleOptions as VitePwaModuleOptions } from "@vite-pwa/nuxt";
import { OPERATOR_APP_NAME_ROUTE } from "./app/presentation/windowTitle";
import {
  OPERATOR_ASSET_VERSION,
  OPERATOR_CANVAS,
  operatorAppIconSrc,
  operatorAppIcons,
  operatorAppIdentity,
  operatorShortcutIconSrc,
  type OperatorAppRef,
} from "./appIdentity";

export interface OperatorPwaIcon {
  src: string;
  sizes: string;
  type?: string;
  purpose?: "any" | "maskable" | "monochrome";
}

export interface OperatorPwaShortcut {
  name: string;
  shortName?: string;
  url: string;
  /** Preenchido pela capability com o PNG da família; o app nunca escolhe. */
  icon?: string;
}

/**
 * O manifesto RESOLVIDO: o que a capability montou a partir de `app-identity.json`.
 * Nenhum app escreve isto — quem escreve é `resolveOperatorPwa`.
 */
export interface OperatorPwaManifestOptions {
  /**
   * Rótulo do app ("PDV"), e só ele. O nome instalado é `"<casa> · <rótulo>"`, com a
   * casa (`Shop.short_name`) lida do Django em runtime — ver
   * `server/utils/operatorTenant.ts`. Sem hífen e sem prefixo de marca aqui.
   */
  label: string;
  description: string;
  themeColor: string;
  backgroundColor: string;
  icons: OperatorPwaIcon[];
  shortcuts?: OperatorPwaShortcut[];
  orientation?: "any" | "natural" | "landscape" | "portrait";
}

/**
 * O que um app de operador DECLARA. Rótulo, descrição, cor e ícones NÃO entram aqui:
 * saem de `app-identity.json` pela chave `app`. O que sobra é o que de facto varia
 * entre um app e outro — como a janela abre, se a tela fica acesa, o que ele recebe
 * por push e quais atalhos o SO oferece no ícone.
 */
export interface OperatorPwaCapabilityOptions {
  app: OperatorAppRef;
  display: "standalone" | "fullscreen";
  orientation?: "any" | "natural" | "landscape" | "portrait";
  shortcuts?: OperatorPwaShortcut[];
  /**
   * Assets públicos que não pertencem ao casco offline do operador. Útil para
   * documentos e prévias navegáveis: HTML nunca deve congelar no precache.
   */
  precacheIgnores?: string[];
  wakeLock?: boolean;
  kiosk?: boolean;
  /**
   * Rotas em que o app pode RECARREGAR SOZINHO para entrar na versão nova, quando
   * ninguém toca nele e a tela não publicou nenhuma razão de espera
   * (`useOperatorReloadHold`). Lista vazia = só o aviso ao operador.
   *
   * `"*"` libera tudo (KDS: nenhuma tela dele tem rascunho); `"/board"` libera o
   * painel e o que está sob ele, e preserva os editores de receita; `"/"` libera
   * SÓ a raiz. Kiosk exige a lista: um painel de parede que ninguém fecha nunca
   * trocaria de versão sem ela.
   */
  idleReloadPaths?: string[];
  /**
   * Rotas que ABREM SEM CONEXÃO (opt-in; hoje só a venda do PDV, `["/"]`). A navegação
   * delas deixa de ser `NetworkOnly`: vai à rede primeiro e, com a rede caída, abre o
   * último HTML que a rede devolveu NESTE dispositivo, com a leitura que veio nele
   * (catálogo, preços, comandas). O resto do app segue no `offline.html`.
   *
   * Travas, porque HTML guardado é o que o WP-RELEASE-01 manda não deixar preso:
   * - só entra o HTML da MESMA build do service worker (o `buildId` do Nuxt está no
   *   HTML), e só sai dele também: depois de uma versão nova (ou de um rollback), o
   *   HTML da anterior não abre, e a tela cai no `offline.html` honesto;
   * - só a resposta 200, sem redirecionamento, da rota sem query (aceita a
   *   `?source=pwa` do ícone instalado), guardada sob o caminho limpo;
   * - fica em cache de runtime (`<app>-shell`), nunca no precache.
   */
  offlineShellPaths?: string[];
  push?: {
    surfaceRef: "hub" | "orders" | "pos" | "production" | "marketing" | "purchase" | "bi" | "kds";
    categories: Array<"campaign" | "production" | "order" | "purchase" | "report" | "kitchen" | "sign_in" | "system">;
  };
}

/** O que o runtime vê em `runtimeConfig.public.operatorPwa`: o declarado + o resolvido. */
export interface ResolvedOperatorPwa extends OperatorPwaCapabilityOptions {
  manifest: OperatorPwaManifestOptions;
  /**
   * A identidade que a TELA usa (rail, gate de login): o PNG do app e o nome Lucide de
   * recurso. Vem pelo `runtimeConfig` para que nenhum componente reescreva o caminho
   * `/pwa/pwa-64x64.png?v=N` — era assim que a versão do asset envelhecia num app só.
   */
  identity: { label: string; article: string; icon: string; iconSrc: string; color: string };
}

/**
 * Monta o manifesto do app a partir da identidade canônica.
 *
 * `theme_color` é a cor do ÍCONE: é ela que pinta a barra de título do app instalado,
 * e ícone e janela divergir é o que o dono viu no Mac (oito apps, oito barras sem
 * relação com o ícone). `background_color` é o `--background` do tema do operador, o
 * mesmo que a primeira tela vai pintar.
 */
export function resolveOperatorPwa(options: OperatorPwaCapabilityOptions, baseURL = "/"): ResolvedOperatorPwa {
  const identity = operatorAppIdentity(options.app);
  const shortcutIcon = withOperatorBase(operatorShortcutIconSrc(), baseURL);
  return {
    ...options,
    identity: {
      label: identity.label,
      article: identity.article,
      icon: identity.symbol,
      iconSrc: withOperatorBase(operatorAppIconSrc(), baseURL),
      color: identity.color,
    },
    manifest: {
      label: identity.label,
      description: identity.description,
      themeColor: identity.color,
      backgroundColor: identity.dark ? OPERATOR_CANVAS.dark : OPERATOR_CANVAS.light,
      orientation: options.orientation || "any",
      icons: operatorAppIcons().map((icon) => ({ ...icon, src: withOperatorBase(icon.src, baseURL) })),
      shortcuts: (options.shortcuts || []).map((shortcut) => ({ ...shortcut, icon: shortcut.icon || shortcutIcon })),
    },
  };
}

/** Suba junto com a forma/desenho do favicon: a aba guarda o ícone pela URL. */
export const FAVICON_VERSION = "?v=2";

/**
 * Links de `<head>` que a capability PWA assume em todo app de operador. Os ícones
 * saem de `pwa:assets` (PWA_ICONS.md). O favicon `.ico` (16/32/48) declara tamanho em
 * vez de `sizes="any"`: com `any` o Chrome prefere o `.ico` ao SVG.
 */
export function operatorHeadLinks(baseURL = "/") {
  const at = (path: string) => withOperatorBase(path, baseURL);
  // Montado na suíte, o iPhone instala pelo `apple-touch-icon` (não lê o ícone do
  // manifesto): o ✦ da instalação única, não o ícone deste app.
  const touchIcon = baseURL && baseURL !== "/"
    ? at("/suite/apple-touch-icon-180x180.png?v=1")
    : at(`/pwa/apple-touch-icon-180x180.png?v=${OPERATOR_ASSET_VERSION}`);
  return [
    { rel: "manifest", href: at("/manifest.webmanifest") },
    { rel: "apple-touch-icon", href: touchIcon },
    { rel: "icon", type: "image/svg+xml", href: at(`/favicon.svg${FAVICON_VERSION}`) },
    { rel: "icon", sizes: "48x48", href: at(`/favicon.ico${FAVICON_VERSION}`) },
  ] as const;
}

/** Os links do app servido na raiz do próprio subdomínio (o caso de hoje). */
export const OPERATOR_HEAD_LINKS = operatorHeadLinks("/");

/**
 * Caminho absoluto do app sob o `baseURL` com que ele foi construído. Na raiz (`/`) é o
 * próprio caminho; montado na suíte (`/pdv/`, ADR-052) ganha o prefixo. Todo recurso que
 * o kit publica passa por aqui: numa origem compartilhada, `/favicon.svg` seria o da
 * Central, não o do PDV.
 */
export function withOperatorBase(path: string, baseURL = "/"): string {
  const base = !baseURL || baseURL === "/" ? "" : baseURL.replace(/\/$/, "");
  return `${base}${path.startsWith("/") ? path : `/${path}`}`;
}

/** Query que não muda a tela: a do ícone instalado (`start_url`). */
const OFFLINE_SHELL_ALLOWED_QUERY = ["source"];

type ShellPluginFn = (...args: never[]) => Promise<unknown>;
/** Uma entrada de `workbox.runtimeCaching`, pelo tipo que o @vite-pwa/nuxt aceita. */
type OperatorRuntimeCaching = NonNullable<NonNullable<VitePwaModuleOptions["workbox"]>["runtimeCaching"]>[number];
type OperatorWorkboxPlugin = NonNullable<NonNullable<OperatorRuntimeCaching["options"]>["plugins"]>[number];
 
const AsyncFunction = Object.getPrototypeOf(async () => {}).constructor as new (...source: string[]) => ShellPluginFn;

/**
 * Rota de cache de runtime presa a UM prefixo do app (`/img/products/`, `/fonts/`, ou
 * `/pdv/img/products/` montado na suíte). Vira TEXTO no `sw.js` (workbox-build serializa
 * por `toString()`), então o prefixo entra como literal, pelo `new Function`, igual ao
 * casco sem conexão. `startsWith`, nunca `includes`: o gate de PWA reprova cache que
 * pegue qualquer caminho que só CONTENHA o trecho.
 */
export function operatorRuntimeCachePattern(prefix: string): (context: { url: URL }) => boolean {
  if (!prefix.startsWith("/") || !prefix.endsWith("/")) {
    throw new TypeError("cache de runtime exige prefixo absoluto terminado em /");
  }
  return new Function("context", `
    return context.url.origin === self.location.origin && context.url.pathname.startsWith(${JSON.stringify(prefix)});
  `) as (context: { url: URL }) => boolean;
}

/**
 * A rota de runtime do casco sem conexão. As funções viram TEXTO dentro do `sw.js`
 * (o workbox-build serializa por `toString()`), então não podem fechar sobre
 * variável deste módulo: rotas, query aceita e `buildId` entram como literais no
 * corpo, por isso o `new Function`.
 */
export function operatorOfflineShellCaching(app: string, paths: string[], buildId: string): OperatorRuntimeCaching {
  if (!buildId.trim()) throw new TypeError("casco sem conexão exige o buildId do Nuxt");
  if (!paths.length || paths.some((path) => !path.startsWith("/"))) {
    throw new TypeError("casco sem conexão exige caminhos absolutos");
  }
  const pathsLiteral = JSON.stringify(paths);
  const queryLiteral = JSON.stringify(OFFLINE_SHELL_ALLOWED_QUERY);
  const buildLiteral = JSON.stringify(buildId);
   
  const urlPattern = new Function("context", `
    return context.request.mode === "navigate" && ${pathsLiteral}.includes(context.url.pathname);
  `) as (context: { request: Request; url: URL }) => boolean;
  const plugin = {
    cacheKeyWillBeUsed: new AsyncFunction("context", `
      const url = new URL(context.request.url);
      return url.origin + url.pathname;
    `),
    cacheWillUpdate: new AsyncFunction("context", `
      const response = context.response;
      if (!response || response.status !== 200 || response.redirected) return null;
      const url = new URL(context.request.url);
      for (const key of url.searchParams.keys()) {
        if (!${queryLiteral}.includes(key)) return null;
      }
      const html = await response.clone().text();
      return html.includes(${buildLiteral}) ? response : null;
    `),
    cachedResponseWillBeUsed: new AsyncFunction("context", `
      const cached = context.cachedResponse;
      if (!cached) return null;
      const html = await cached.clone().text();
      return html.includes(${buildLiteral}) ? cached : null;
    `),
  };
  return {
    urlPattern: urlPattern as unknown as OperatorRuntimeCaching["urlPattern"],
    handler: "NetworkFirst",
    options: {
      cacheName: `${app}-shell`,
      // O workbox chama os três ganchos com o contexto dele; o tipo do plugin não
      // conhece funções montadas por texto, daí a conversão.
      plugins: [plugin as unknown as OperatorWorkboxPlugin],
      precacheFallback: { fallbackURL: "/offline.html" },
    },
  };
}

function namesImport(entry: unknown, name: string): boolean {
  if (typeof entry === "string") return entry === name;
  if (Array.isArray(entry)) return entry[0] === name || entry[1] === name;
  if (!entry || typeof entry !== "object") return false;
  const candidate = entry as { name?: unknown; as?: unknown };
  return candidate.name === name || candidate.as === name;
}

const pwaCapabilityModule = defineNuxtModule<OperatorPwaCapabilityOptions>({
  meta: {
    name: "@shopman/operator-pwa",
    configKey: "operatorPwa",
  },
  defaults: {
    app: "" as OperatorAppRef,
    display: "standalone",
    wakeLock: false,
    kiosk: false,
    idleReloadPaths: [],
    offlineShellPaths: [],
    precacheIgnores: [],
    push: undefined,
  },
  async setup(options, nuxt) {
    if (!String(options.app).trim()) throw new TypeError("operator PWA exige app");
    // `operatorAppIdentity` recusa app fora de `app-identity.json`: um erro de digitação
    // na chave para o build em vez de publicar um manifesto sem nome nem cor.
    // `baseURL` do build: `/` no subdomínio do app; `/pdv/` montado na suíte (ADR-052).
    const baseURL = nuxt.options.app.baseURL || "/";
    const at = (path: string) => withOperatorBase(path, baseURL);
    const resolved = resolveOperatorPwa(options, baseURL);
    if (options.kiosk && !options.idleReloadPaths?.length) {
      throw new TypeError("operator PWA kiosk exige rotas explícitas para recarga ociosa");
    }
    if (options.push && (!options.push.categories.length || new Set(options.push.categories).size !== options.push.categories.length)) {
      throw new TypeError("operator PWA push exige categorias explícitas e sem repetição");
    }

    const resolver = createResolver(import.meta.url);
    nuxt.hook("modules:done", () => {
      nuxt.hook("imports:sources", (sources) => {
        // @vueuse/nuxt também exporta um useWakeLock, mas o contrato Shopman
        // inclui reaquisição e falha silenciosa próprias. Remover só esse símbolo
        // da fonte depois de todos os módulos evita ambiguidade sem desligar VueUse.
        for (const source of sources) {
          if (!("from" in source) || source.from !== "@vueuse/core" || !Array.isArray(source.imports)) continue;
          source.imports = source.imports.filter((entry) => !namesImport(entry, "useWakeLock"));
        }
      });
    });
    const publicConfig = nuxt.options.runtimeConfig.public as Record<string, unknown>;
    publicConfig.operatorPwa = JSON.parse(JSON.stringify(resolved));
    publicConfig.vapidPublicKey = process.env.NUXT_PUBLIC_VAPID_PUBLIC_KEY || "";
    publicConfig.appVersion = process.env.NUXT_PUBLIC_APP_VERSION || process.env.SOURCE_VERSION || "local";

    // O `sw.js` é o ÚNICO arquivo que não pode ser servido de cache: ele é a porta
    // pela qual toda versão nova entra. `no-cache` obriga revalidação a cada sonda
    // de `registration.update()` — sem isso, a sonda periódica perguntaria ao disco
    // do navegador e responderia "nada novo" para sempre.
    const routeRules = nuxt.options.routeRules ||= {};
    routeRules["/sw.js"] = {
      ...routeRules["/sw.js"],
      headers: {
        ...routeRules["/sw.js"]?.headers,
        "cache-control": "no-cache, no-store, must-revalidate",
      },
    };

    const head = nuxt.options.app.head;
    // Título estático da página = o rótulo do app, e nada mais. É o que aparece antes de
    // o `titleTemplate` entrar (primeiro byte do HTML) e o que o `windowTitle` reconhece
    // como "home", para a raiz não virar "Nelson · PDV · PDV".
    head.title = resolved.manifest.label;
    const managedMeta = new Set([
      "theme-color",
      "apple-mobile-web-app-capable",
      "apple-mobile-web-app-status-bar-style",
      "apple-mobile-web-app-title",
    ]);
    const headLinks = operatorHeadLinks(baseURL);
    const managedLinks = new Set<string>(headLinks.map((link) => link.rel));
    head.meta = [
      ...(head.meta || []).filter((entry) => !managedMeta.has(String(entry.name || ""))),
      { name: "theme-color", content: resolved.manifest.themeColor },
      { name: "apple-mobile-web-app-capable", content: "yes" },
      { name: "apple-mobile-web-app-status-bar-style", content: "default" },
      // Valor inicial; o plugin `operatorAppName` troca pelo nome com a casa em runtime.
      { name: "apple-mobile-web-app-title", content: resolved.manifest.label },
    ];
    head.link = [
      ...(head.link || []).filter((entry) => !managedLinks.has(String(entry.rel || ""))),
      ...headLinks.map((link) => ({ ...link })),
    ];

    addServerHandler({
      route: "/manifest.webmanifest",
      handler: resolver.resolve("./runtime/server/manifest"),
    });
    addServerHandler({
      route: OPERATOR_APP_NAME_ROUTE,
      handler: resolver.resolve("./runtime/server/appName"),
    });
    if (options.push) {
      addServerHandler({
        route: "/operator-push-sw.js",
        handler: resolver.resolve("./runtime/server/push-worker"),
      });
    }
    addPlugin({
      src: resolver.resolve("./runtime/plugins/operatorAppName"),
    });
    addPlugin({
      src: resolver.resolve("./runtime/plugins/pwaRegistration.client"),
      mode: "client",
    });

    const vitePwaOptions: VitePwaModuleOptions = {
      manifest: false,
      strategies: "generateSW",
      registerType: "prompt",
      injectRegister: false,
      client: {
        registerPlugin: false,
        installPrompt: false,
        periodicSyncForUpdates: 0,
      },
      workbox: {
        navigateFallback: null,
        navigationPreload: false,
        // A limpeza do workbox apaga todo precache cujo nome CONTÉM o escopo do SW. Na
        // raiz (a tela inicial, escopo `https://sistema.<zona>/`) isso pega o precache de
        // todo app do sistema (`…/pdv/`): cada atualização dela apagaria a tela sem
        // conexão do PDV. Na raiz, então, não limpa: o nome do precache dela é estável
        // entre versões, e a revisão de cada arquivo já se renova dentro dele.
        cleanupOutdatedCaches: baseURL !== "/",
        clientsClaim: false,
        skipWaiting: false,
        globPatterns: ["**/*.{js,css,html,ico,png,svg,woff2}"],
        globIgnores: options.precacheIgnores,
        // Preserve the real public filenames. Nuxt's default transform turns
        // `offline.html` into `offline`, while the navigation fallback must
        // address the committed static shell by its exact URL.
        manifestTransforms: [async entries => ({ manifest: entries, warnings: [] })],
        importScripts: options.push ? [at("/operator-push-sw.js")] : undefined,
        runtimeCaching: [
          // Antes da regra geral de navegação: o workbox usa a primeira rota que casa.
          ...(options.offlineShellPaths?.length
            ? [operatorOfflineShellCaching(String(options.app), options.offlineShellPaths.map(at), String(nuxt.options.buildId || ""))]
            : []),
          {
            urlPattern: ({ request }: { request: Request }) => request.mode === "navigate",
            handler: "NetworkOnly",
            options: { precacheFallback: { fallbackURL: at("/offline.html") } },
          },
          {
            urlPattern: operatorRuntimeCachePattern(at("/img/products/")),
            handler: "CacheFirst",
            options: { cacheName: `${options.app}-product-images` },
          },
          {
            urlPattern: operatorRuntimeCachePattern(at("/fonts/")),
            handler: "CacheFirst",
            options: { cacheName: `${options.app}-fonts` },
          },
        ],
      },
      devOptions: { enabled: false },
    };
    await installModule(VitePwaModule, vitePwaOptions);
  },
});

/** Capability explícita: somente apps que a colocam em `modules` ganham PWA. */
export function definePwaCapability(
  options: OperatorPwaCapabilityOptions,
): NonNullable<NuxtConfig["modules"]>[number] {
  return [pwaCapabilityModule, options] as unknown as NonNullable<NuxtConfig["modules"]>[number];
}
