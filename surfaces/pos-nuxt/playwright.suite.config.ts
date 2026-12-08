import { defineConfig, devices } from "@playwright/test";

// Aceite pendente (esquema §3.4): a suíte não coleta `pendente_*`;
// o revisor o roda pelo caminho explícito com SHOPMAN_PENDENTE=1.
const pendente = process.env.SHOPMAN_PENDENTE ? [] : ["**/pendente_*"];

// Protótipo da instalação única (ADR-052, DEV-2026-110): a tela inicial (hub) na raiz e o
// PDV em /pdv/ sob `sistema.localhost`, atrás do operator-router no modo por caminho
// (`surfaces/operator-router/prototype/suite.mjs`). Exige os dois builds com a base do
// caminho (ver o cabeçalho do suite.mjs). Rodar: `npx playwright test -c playwright.suite.config.ts`.
// Emulação; NÃO substitui o ensaio em Android e iPhone físicos (#3797).
const port = Number(process.env.SUITE_PORT || 3310);

export default defineConfig({
  testDir: "./tests/suite",
  testIgnore: pendente,
  testMatch: "**/*.spec.ts",
  outputDir: "./test-results/suite",
  timeout: 45_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL: `http://sistema.localhost:${port}`,
    trace: "retain-on-failure",
  },
  projects: [
    { name: "chromium-desktop", use: { ...devices["Desktop Chrome"] } },
    // Emulação de telefone (viewport, toque, user agent): o mais perto do dispositivo
    // físico que a bancada chega. O motor continua o Chromium desta máquina.
    { name: "chromium-pixel", use: { ...devices["Pixel 7"] } },
  ],
  webServer: {
    command: "node ../operator-router/prototype/suite.mjs",
    url: `http://127.0.0.1:${port}/health/live`,
    reuseExistingServer: false,
    timeout: 60_000,
    env: { SUITE_PORT: String(port) },
  },
});
