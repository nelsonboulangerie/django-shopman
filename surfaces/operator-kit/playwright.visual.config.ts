import { defineOperatorVisualConfig } from "./visual/playwright";

// Aceite pendente (esquema §3.4): a suíte não coleta `pendente_*`;
// o revisor o roda pelo caminho explícito com SHOPMAN_PENDENTE=1.
const pendente = process.env.SHOPMAN_PENDENTE ? [] : ["**/pendente_*"];

// A porta aceita variável para quem roda em paralelo numa faixa própria.
const port = Number(process.env.OPERATOR_KIT_CATALOG_PORT || 23113);

export default defineOperatorVisualConfig({
  app: "operator-kit",
  testDir: "./tests/catalog",
  testIgnore: pendente,
  webServer: {
    command:
      `OPERATOR_KIT_CATALOG=1 npx nuxt build && ` +
      `HOST=127.0.0.1 PORT=${port} node .output/server/index.mjs`,
    url: `http://127.0.0.1:${port}/__operator_kit_catalog`,
    reuseExistingServer: false,
    timeout: 420_000,
  },
  use: { baseURL: `http://127.0.0.1:${port}` },
});
