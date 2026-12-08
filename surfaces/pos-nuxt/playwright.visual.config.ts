import { defineOperatorVisualConfig } from "../operator-kit/visual/playwright";

// Aceite pendente (esquema §3.4): a suíte não coleta `pendente_*`;
// o revisor o roda pelo caminho explícito com SHOPMAN_PENDENTE=1.
const pendente = process.env.SHOPMAN_PENDENTE ? [] : ["**/pendente_*"];

const appPort = 33012;
const backendPort = 28792;

export default defineOperatorVisualConfig({
  app: "pos-nuxt",
  matrix: false,
  testDir: "./tests/visual",
  testIgnore: pendente,
  outputDir: "./test-results/visual",
  snapshotPathTemplate: "{testDir}/baselines/{arg}{ext}",
  webServer: [
    {
      command: "node tests/visual/mockBackend.mjs",
      port: backendPort,
      reuseExistingServer: false,
      timeout: 30_000,
      // O dia do mock e o relógio do navegador (`page.clock` nos specs) são o MESMO dia:
      // o retrato não muda com a semana em que roda.
      env: { MOCK_PORT: String(backendPort), MOCK_TODAY: "2026-09-29" },
    },
    {
      command:
        `POS_VISUAL_CLIENT_ONLY=1 NUXT_APP_BASE_URL=/ ` +
        `NUXT_DJANGO_BASE_URL=http://127.0.0.1:${backendPort} ` +
        `NUXT_PUBLIC_DJANGO_BASE_URL=http://127.0.0.1:${backendPort} ` +
        `npx nuxt build && HOST=127.0.0.1 PORT=${appPort} ` +
        `NUXT_DJANGO_BASE_URL=http://127.0.0.1:${backendPort} ` +
        `node .output/server/index.mjs`,
      url: `http://127.0.0.1:${appPort}/`,
      reuseExistingServer: false,
      timeout: 420_000,
    },
  ],
  use: {
    baseURL: `http://127.0.0.1:${appPort}`,
    bypassCSP: true,
  },
});
