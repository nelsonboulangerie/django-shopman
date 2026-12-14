# E2E da Central (Playwright)

Backend-independentes: mock backend leve (`mockBackend.mjs`) + o app (build de produção
em `baseURL '/'`). `npm run test:e2e`.

## Coberto

- **`hub.spec.ts`** — o mock devolve uma projection de hub com tiles; a Central renderiza
  a saudação + a grade de apps; cada tile linka pra sua superfície (Loja = config abre em
  nova aba).
- **`resilience.spec.ts`** — banner offline (kit) via `context.setOffline`.
- **`mobileTiles.spec.ts`**: a grade no celular (duas colunas, nome inteiro) e a hidratação
  sem divergência na carga direta (#2473).
- **`overlap.spec.ts`**: nada se sobrepõe de 390 a 1440 px, com e sem conexão.
- **`routes.spec.ts`**: endereço que não existe mostra a página de erro com a saída;
  `/support` e `/shortcuts/<app>` redirecionam pelo servidor.
- **`push.spec.ts`**: o clique do aviso abre a `action_url` que o servidor assinou.

Roda no gate das superfícies (`"browser": "test:e2e"` em `surfaces/contracts.json`).

## Fora daqui (Django real — reviewer local)

- **Login efetivo** + sessão cross-subdomínio `.boulangerie`.
- **Filtragem por permissão** — os tiles reais dependem das perms do operador
  (coberto no lado Django: `shopman/backstage/tests/test_api_hub_surface.py`).
- **Gate de login** — mesmo padrão da shell provado no `pos-nuxt` (kit compartilhado).
