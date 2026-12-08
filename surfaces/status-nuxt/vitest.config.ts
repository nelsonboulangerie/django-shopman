import { configDefaults, defineConfig } from "vitest/config";

// Aceite pendente (esquema §3.4): a suíte não coleta `pendente_*`;
// o revisor o roda pelo caminho explícito com SHOPMAN_PENDENTE=1.
const pendente = process.env.SHOPMAN_PENDENTE ? [] : ["**/pendente_*"];

// Sem `include`: segue o padrão do Vitest, como antes desta config.
export default defineConfig({
  test: {
    exclude: [...configDefaults.exclude, ...pendente],
  },
});
