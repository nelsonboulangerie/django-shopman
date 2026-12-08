import { defineConfig, devices } from '@playwright/test'

// Aceite pendente (esquema §3.4): a suíte não coleta `pendente_*`;
// o revisor o roda pelo caminho explícito com SHOPMAN_PENDENTE=1.
const pendente = process.env.SHOPMAN_PENDENTE ? [] : ['**/pendente_*']

// A régua da loja medida sem a loja: cada teste monta a página que mede com `page.setContent`
// e roda a auditoria das jornadas (tests/journeys/support) num navegador de verdade, sem pilha,
// sem servidor e sem rede. As jornadas medem a loja de pé; aqui se prova que a régua acerta.
export default defineConfig({
  testDir: './tests/medida',
  testIgnore: pendente,
  testMatch: '**/*.spec.ts',
  timeout: 30_000,
  expect: { timeout: 5_000 },
  fullyParallel: true,
  retries: 0,
  reporter: [['list']],
  outputDir: './test-results/medida',
  use: { trace: 'retain-on-failure' },
  projects: [
    { name: 'chromium', use: { ...devices['Desktop Chrome'] } }
  ]
})
