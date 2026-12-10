# operator-router

Launcher + roteador por **caminho** dos contêineres de grupo de apps de operador
([ADR-030](../../docs/decisions/adr-030-operator-nuxt-dois-servicos.md),
[ADR-052](../../docs/decisions/adr-052-suite-numa-instalacao-caminhos-por-app.md)): todos os apps moram em `sistema.<zona>/<caminho>/`, e o
`Host` não decide nada. Node puro, zero dependências de runtime; o ESLint é devDependency, como nas outras
superfícies.

| Grupo (`OPERATOR_GROUP`) | Apps (id → caminho) | Raiz `/` |
|---|---|---|
| `operator-floor` | `hub` → `/` (a tela inicial do sistema), `pos` → `/pdv`, `kds` → `/cozinha`, `orders` → `/gestor`, `production` → `/prod` | o hub, sem redirecionamento |
| `operator-office` | `marketing` → `/mkt`, `bi` → `/bi`, `purchase` → `/compras` | 404 |

A lista vive em [`groups.json`](groups.json) (com o `path` de cada app; `/` é a raiz, de um app só) e é
a mesma que o `deploy-images.yml` lê. O caminho é também a base do build
(`NUXT_APP_BASE_URL` no `Dockerfile.operator-group`) e o `path` do `surfaces/registry.json`;
`make test-surface-registry` confere que os três batem.

## Variáveis

| Chave | De quem | O que faz |
|---|---|---|
| `OPERATOR_GROUP` | roteador | grupo do contêiner (a imagem já traz) |
| `<APP>__<CHAVE>` | só o app `<APP>` | chega a ele como `<CHAVE>` (ex.: `POS__NUXT_PUBLIC_ORDERS_URL`) |
| qualquer outra | todos os apps do grupo | inclui as envs do nível do app na DO |
| `SHOPMAN_CONTAINER_MEMORY_LIMIT_BYTES` / `_CPU_CORES` | todos os apps do grupo | tamanho do contêiner para o medidor de capacidade quando o cgroup não é legível; igual ao `instance_size_slug` (o teste de spec trava) |
| `PORT`, `HOST` | roteador | onde o roteador escuta; os filhos recebem porta própria em 127.0.0.1 |
| `OPERATOR_CHILD_PORT_BASE` | roteador | filhos em base+1…base+N (default 3100) |
| `OPERATOR_HEALTH_CACHE_MS` / `_TIMEOUT_MS` | roteador | cache (2 s) e timeout (2 s) da sonda agregada |
| `OPERATOR_SHUTDOWN_DRAIN_DELAY_MS` / `_GRACE_MS` / `_CHILD_KILL_MS` | roteador | 3 s / 15 s / 5 s |
| `OPERATOR_RESTART_BASE_MS` / `_MAX_MS` / `_STABLE_MS` | roteador | backoff 0,5 s → 30 s; zera após 60 s de pé |

`<APP>` é o id em maiúsculas. Prefixo de app de outro grupo, prefixo desconhecido em
chave `NUXT_`/`NITRO_`/`NODE_` e `<APP>__PORT`/`HOST` saem com código 78 e o motivo no log.

## Roteamento

- `/pdv/...` → o PDV, com o caminho inteiro (o Nitro foi construído com a base `/pdv/` e o
  roteador lhe entrega `NUXT_APP_BASE_URL=/pdv/`);
- `/pdv` sem barra → 308 para `/pdv/`;
- `/health/live` e `/health/ready` → a sonda agregada do grupo;
- o resto → o app de raiz (`path: "/"`), se o grupo tem um: a tela inicial atende o que é
  dela (`/`, `/config`, `/_nuxt/…`) e dá o próprio 404 ao que não é; sem raiz, 404.
  `/central` não existe mais e não redireciona (pré-go-live, sem legado).

`OPERATOR_HOSTS`, `OPERATOR_PATHS` e `OPERATOR_SUITE_*` saíram na virada (01/12/2026, sem
legado): spec que ainda as traz derruba o boot (código 78), e a plataforma mantém o deploy
anterior no ar. Bancada local: `prototype/suite.mjs`.

## Saúde

Pedido na raiz do grupo (a sonda da plataforma):

- `GET /health/live` → 200 só se todos os filhos estão de pé e o `/health/live` de cada um
  responde 200 **em JSON**;
- `GET /health/ready` → o mesmo, com o `readyPath` do app (Marketing: `/health/ready`).
  Serve diagnóstico; os probes da plataforma usam só `/health/live` (P1).

O corpo diz qual app falhou. Sob o caminho de um app (`/pdv/health/live`), a sonda é do app.

## Rodar

```bash
npm ci                                     # só as devDependencies de lint
npm run lint                               # ESLint, o mesmo padrão das outras superfícies
npm test                                   # node --test, sem instalar nada
OPERATOR_GROUP=operator-office \
OPERATOR_APPS_DIR=../ \
PORT=3000 node src/main.mjs                # com os .output/ construídos com a base de cada app
```

Log: uma linha JSON por evento (`boot`, `child_up`, `child_exit`, `group_unhealthy`,
`shutdown_*`); a saída dos Nitro sai prefixada com `[app]`.
