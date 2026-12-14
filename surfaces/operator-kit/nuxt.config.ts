import { fileURLToPath } from "node:url";

import { OPERATOR_APPS } from "./appIdentity";

// Nuxt layer compartilhado das superfícies de operador.
//
// Os apps (pos/orders/kds/production-nuxt + Central) fazem
// `extends: ['../operator-kit']` no seu nuxt.config. Este layer contribui:
//   - app/components  → auto-importados (ex.: OfflineBanner)
//   - app/composables → auto-importados (ex.: useConnectivity)
//   - app/utils       → auto-importados (ex.: retryWithBackoff, httpError, tw, translucent)
//   - app/plugins     → registrados (ex.: errorReporter.client)
//   - server/utils    → auto-importados pelo Nitro (djangoProxy, eventStream, apiVersion)
//
// Deliberadamente MÍNIMO: não impõe módulos, color-mode nem css ao app hospedeiro
// (cada app decide sua orientação — KDS dark-first, demais light-first — e importa o
// tailwind.css próprio). O que é genuinamente invariante e sem colisão de nome vive
// aqui; a família operator-lock canônica (types/presentation/composable/overlay) vive
// neste layer (o POS mantém a própria variante, usePosOperatorLock). O storefront fica
// de fora (superfície de cliente, branded, proxy e harness próprios).
export default defineNuxtConfig({
  devtools: { enabled: false },
  // Layer segue a convenção Nuxt 4 (srcDir `app/`) igual aos apps hospedeiros, para
  // que components/composables/utils/plugins em `app/` sejam auto-importados via extends.
  future: { compatibilityVersion: 4 },

  // Nuxt UI é a camada estrutural e visual de alto nível da suíte. O tema
  // canônico permanece ligado; operator-theme.css traduz os tokens semânticos
  // oficiais para a marca Shopman. Wrappers só ajustam o que o caso de uso
  // operacional comprovar necessário, sem reconstruir a anatomia do componente.
  modules: [
    [
      "@nuxt/ui",
      {
        prefix: "Nuxt",
        fonts: false,
        colorMode: false,
        theme: {
          // Só as cores do conjunto mínimo (dono, 08/10/2026, PR #1539): cor que não
          // é gerada não pode ser usada, e o tipo de `color` dos componentes encolhe
          // junto. O `neutral` o Nuxt UI sempre gera. `secondary` saiu: zero usos.
          colors: ["primary", "info", "success", "warning", "error"],
          unstyled: false,
          transitions: true,
        },
        experimental: {
          componentDetection: true,
        },
      },
    ],
    // O `Toaster` (e a folha do vue-sonner) é registrado pelos apps; o harness do
    // catálogo o registra sozinho para a bancada do aviso passageiro medir o
    // `OperatorSonner` de verdade (`catalog/OperatorKitToastPage.vue`).
    ...(process.env.OPERATOR_KIT_CATALOG === "1" ? ["vue-sonner/nuxt"] : []),
  ],

  // Imports usados pelos próprios componentes do layer. O toast continua sob
  // responsabilidade dos apps hospedeiros; o catálogo o declara somente no
  // harness para poder compilar o layer isoladamente sem mudar essa fronteira.
  imports: {
    imports: [
      { from: "tailwind-variants", name: "tv" },
      { from: "tailwind-variants", name: "VariantProps", type: true },
      { from: "@vueuse/core", name: "reactiveOmit" },
      { from: "@vueuse/core", name: "useEventListener" },
      ...(process.env.OPERATOR_KIT_CATALOG === "1"
        ? [{ from: "vue-sonner", name: "toast", as: "useSonner" }]
        : []),
    ],
  },

  hooks: {
    // Os oito apps já instalam @nuxtjs/color-mode e esse é o dono canônico do
    // composable. O Nuxt UI também exporta um fallback homônimo mesmo quando seu
    // módulo de color mode está desligado; removê-lo evita warning de import
    // duplicado e, sobretudo, duas fontes possíveis para o mesmo estado.
    "imports:extend": (imports) => {
      const duplicate = imports.findIndex(
        (entry) =>
          entry.name === "useColorMode" &&
          String(entry.from).includes("@nuxt/ui"),
      );
      if (duplicate >= 0) imports.splice(duplicate, 1);
    },
    // O trocador mostra o símbolo de cada app quando o PNG dele não carrega. O nome sai
    // de `app-identity.json` em tempo de execução, então a varredura não o acha: entra no
    // pacote do cliente aqui (fora dele, o ícone vinha vazio, medido em 02/11/2026).
    "icon:clientBundleIcons": (bundle: Set<string>) => {
      for (const app of Object.values(OPERATOR_APPS)) bundle.add(app.symbol);
      // Os ícones dos motivos de cancelar a corrida moram como DADO em
      // `presentation/courierCancel.ts` (Gestor e PDV, #2494): a varredura não os acha.
      for (const name of ["ban", "user-x", "timer-off", "phone-off"]) bundle.add(`lucide:${name}`);
    },
    // Catálogo vivo somente no harness explícito. Nenhum consumer publica esta
    // rota em produção, mesmo que estenda a layer inteira.
    ...(process.env.OPERATOR_KIT_CATALOG === "1"
      ? {
          "pages:extend": (pages) => {
            pages.push({
              name: "operator-kit-catalog",
              path: "/__operator_kit_catalog",
              file: fileURLToPath(new URL("./catalog/OperatorKitCatalogPage.vue", import.meta.url)),
            });
            // A bancada da regra do celular (barra do topo e toolbar), medida por
            // `tests/catalog/phone-header.spec.ts`.
            pages.push({
              name: "operator-kit-catalog-phone-header",
              path: "/__operator_kit_catalog/phone-header",
              file: fileURLToPath(new URL("./catalog/OperatorKitPhoneHeaderPage.vue", import.meta.url)),
            });
            // A bancada do aviso passageiro (a ação na cor do aviso), medida por
            // `tests/catalog/toast-action.spec.ts`.
            pages.push({
              name: "operator-kit-catalog-toast",
              path: "/__operator_kit_catalog/toast",
              file: fileURLToPath(new URL("./catalog/OperatorKitToastPage.vue", import.meta.url)),
            });
            // A bancada da caixa de Avisos (a lista rola até o último), medida por
            // `tests/catalog/inbox-scroll.spec.ts`.
            pages.push({
              name: "operator-kit-catalog-inbox",
              path: "/__operator_kit_catalog/inbox",
              file: fileURLToPath(new URL("./catalog/OperatorKitInboxPage.vue", import.meta.url)),
            });
          },
        }
      : {}),
  },

  // Uma instância de cada runtime com estado global no bundle do app. Sem isto, o
  // componente do kit resolve `operator-kit/node_modules` e o app resolve a própria
  // cópia: duas pilhas de DismissableLayer e dois stores de toast independentes.
  // Nesse segundo caso o comando é aceito por uma cópia de vue-sonner, enquanto o
  // OperatorSonner observa a outra, e a mensagem nunca aparece.
  //
  // O `@iconify/vue` guarda os ícones registrados: o plugin `iconStyles.client.ts` do kit
  // abre o pacote de ícones do cliente e o `@nuxt/icon` tem de ler o MESMO registro
  // (#5161). Com duas cópias o pacote ficaria aberto numa que o módulo não lê, e ele iria
  // buscar cada ícone na rede, que a CSP recusa.
  vite: {
    resolve: { dedupe: ["reka-ui", "vue-sonner", "@iconify/vue"] },
  },

  // O Drawer do Nuxt UI vem do `vaul-vue`, que só existe em `operator-kit/node_modules`
  // e o Nuxt UI não põe no `transpile` (põe só o `reka-ui`). No SSR do `nuxt dev` ele
  // era carregado pelo Node, fora do Vite, e puxava o `reka-ui` e o `vue` da cópia do
  // kit: duas instâncias de Vue, e o primeiro Drawer com gatilho no SSR (o "Mais" da
  // barra de seções) derrubava a página com "Cannot read properties of null (reading
  // 'ce')". Era o que fazia o e2e do Marketing esperar 120 s por um servidor que só
  // respondia 500. Transpilado, ele passa pelo `dedupe` acima como o resto.
  build: {
    transpile: ["vaul-vue"],
  },

  // O artefato Nitro precisa carregar as dependências usadas pelo layer. Se elas
  // ficam externas, o build aponta para o node_modules do operator-kit no runner
  // ou produz uma cópia incompleta dentro de .output/server/node_modules.
  nitro: {
    externals: {
      inline: ["@iconify/utils", "tailwind-variants"],
    },
  },

  runtimeConfig: {
    // Segredo que prova ao Django que a chamada veio deste BFF, para ele ler o IP
    // do operador um salto mais fundo no X-Forwarded-For (server/utils/djangoProxy.ts).
    // Só no servidor — NUNCA em `public`. Declarado aqui para todo app que estende
    // a layer poder recebê-lo por NUXT_DJANGO_PROXY_SECRET; cada componente liga
    // pela env, com o MESMO valor do SHOPMAN_BFF_PROXY_SECRET do Django. Vazio = desligado.
    djangoProxySecret: "",
    // Nome do SERVIÇO no aviso de capacidade (server/utils/capacityReport.ts). Com
    // vários apps no mesmo contêiner, o deploy declara NUXT_OPERATOR_SERVICE_NAME
    // (`operator-floor`, `operator-office`) e todos reportam como um serviço só.
    // Vazio = a identidade do app (`operatorPwa.app`), certo com um app por contêiner.
    operatorServiceName: "",
    public: {
      // Faixa de homologação do iFood (DEV-2026-044, `IFoodHomologationBand`): o
      // iFood exige data, hora e client_id do app de TESTE visíveis em todo vídeo
      // de evidência. Vazia em qualquer ambiente de verdade; só o runtime local de
      // teste a preenche (NUXT_PUBLIC_IFOOD_HOMOLOGATION_CLIENT_ID).
      ifoodHomologationClientId: "",
      // URL da Central (a home) — o ícone do app no topo do OperatorRail leva
      // pra cá (padrão Odoo). Dev: hub-nuxt em :3001; prod: central.<zona> via env.
      operatorHubUrl: process.env.NUXT_PUBLIC_OPERATOR_HUB_URL || "http://127.0.0.1:3001/",
      // Estado inicial do rail (só quando não há cookie ainda). Padrão compacto em todos,
      // a Central inclusive desde a camada da suíte (o rail dela tem "Início" e Avisos).
      railDefaultState: process.env.NUXT_PUBLIC_RAIL_DEFAULT_STATE || "compact",
      // URL do Gestor de Pedidos (orders-nuxt) — links cross-app "abrir no gestor"
      // apontam pra cá. Dev: orders-nuxt em :3004; prod: gestor.<zona> via env.
      ordersUrl: process.env.NUXT_PUBLIC_ORDERS_URL || "http://127.0.0.1:3004/",
      // URL do PDV — usada pela Central para o atalho instalável same-origin que
      // então redireciona ao app dedicado. O destino continua dado de deploy.
      posUrl: process.env.NUXT_PUBLIC_POS_URL || "http://127.0.0.1:3002/",
      // URL do Produção (production-nuxt) — links cross-app "resolver na produção"
      // (ex.: fechamento do dia com ordens abertas). Dev: :3005; prod: prod.<zona>.
      productionUrl: process.env.NUXT_PUBLIC_PRODUCTION_URL || "http://127.0.0.1:3005/",
      // A antessala deste app ("estou travado? quem está operando?"). O padrão é a
      // compartilhada, e ele serve a todo app de operador ATENDIDO.
      //
      // ⚠️ NÃO é env, e não é preferência: é o outro lado de uma trava de servidor.
      // Uma estação AUTÔNOMA (painel de parede da Produção, sem ninguém para digitar
      // PIN) só tem a conta dela resolvida sob `/api/v1/backstage/production/` — o
      // cookie de estação vale no domínio inteiro, e essa é a única barreira que
      // impede a conta do painel de virar operador no PDV da aba ao lado (ver
      // `shopman/backstage/station_trust.py`). Por isso a Produção aponta esta
      // chave para a antessala DELA; um app que não é a Produção não tem por que
      // mexer aqui, e mexer não lhe dá nada — quem decide é o servidor.
      operatorSessionPath: "/api/v1/backstage/operator/session/",
    },
  },
});
