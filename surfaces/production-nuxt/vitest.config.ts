import vue from "@vitejs/plugin-vue";
import { fileURLToPath } from "node:url";
import { configDefaults, defineConfig } from "vitest/config";

const appAlias = {
  "~": fileURLToPath(new URL("./app", import.meta.url)),
  "@": fileURLToPath(new URL("./app", import.meta.url)),
};

// ⚠️ production-nuxt tem pages/ (router) e o env `nuxt` do @nuxt/test-utils 4.0.3 quebra no
// SETUP para apps com router (`nuxtApp._route` undefined). Mesma correção provada em
// orders-nuxt (B-ORD.1). Por isso, dois projetos SEM env nuxt:
//   - unit (node): presentation, composables (auto-imports do Nuxt injetados como globais
//     no harness) e BFF. Harness compartilhado: operator-kit/tests/support/composableEnv.ts.
//   - component (happy-dom + @vitejs/plugin-vue): monta SFCs reais com @vue/test-utils,
//     SEM o runtime Nuxt — Icon/NuxtLink viram stubs; auto-imports viram globais.
// Aceite pendente (esquema §3.4): a suíte não coleta `pendente_*`;
// o revisor o roda pelo caminho explícito com SHOPMAN_PENDENTE=1.
const pendente = process.env.SHOPMAN_PENDENTE ? [] : ["**/pendente_*"];

export default defineConfig({
  test: {
    projects: [
      {
        // dedupe("vue"): o harness compartilhado vive na operator-kit e importa "vue" de lá;
        // sem dedupe seriam DUAS instâncias do Vue no mesmo processo (refs criadas pelo
        // teste não rastreariam em watch/computed do harness).
        resolve: { alias: appAlias, dedupe: ["vue"] },
        test: {
          name: "unit",
          environment: "node",
          globals: true,
          include: ["tests/**/*.test.ts"],
          exclude: ["tests/components/**", "tests/e2e/**", "node_modules/**", ...pendente],
        },
      },
      {
        plugins: [vue()],
        resolve: { alias: appAlias, dedupe: ["vue", "reka-ui"] },
        test: {
          name: "component",
          environment: "happy-dom",
          globals: true,
          include: ["tests/components/**/*.test.ts"],
          exclude: [...configDefaults.exclude, ...pendente],
          setupFiles: ["./tests/support/uiPrimitives.ts"],
        },
      },
    ],
  },
});
