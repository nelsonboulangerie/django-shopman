import vue from "@vitejs/plugin-vue";
import { fileURLToPath } from "node:url";
import { configDefaults, defineConfig } from "vitest/config";

const appAlias = {
  "~": fileURLToPath(new URL("./app", import.meta.url)),
  "@": fileURLToPath(new URL("./app", import.meta.url)),
  "#imports": fileURLToPath(new URL("./tests/support/nuxtImports.ts", import.meta.url)),
};

// Aceite pendente (esquema §3.4): a suíte não coleta `pendente_*`;
// o revisor o roda pelo caminho explícito com SHOPMAN_PENDENTE=1.
const pendente = process.env.SHOPMAN_PENDENTE ? [] : ["**/pendente_*"];

export default defineConfig({
  test: {
    projects: [
      {
        resolve: { alias: appAlias, dedupe: ["vue", "reka-ui"] },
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
