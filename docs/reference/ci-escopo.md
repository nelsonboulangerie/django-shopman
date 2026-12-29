# Escopo da CI: leve no PR, pesado na fila

Decisão do dono, 17/11/2026 ("sim!"), proposta pela coordenação do go-live.

## Por quê

Cada PR rodava ~55 checks duas vezes: no `pull_request` e de novo no `merge_group`
da fila. Com muitas sessões abrindo PR ao mesmo tempo, o Surfaces Gate chegou a 72
min e a fila (`check_response_timeout_minutes: 60`) derrubou PRs por tempo. Um PR só
de documentação rodava as mesmas suítes de um PR do PDV.

Deixar a CI "para o final" não serve: push no `main` é deploy do alpha em 6 min, e o
que entra sem teste vai para o ar. A regra abaixo mantém o portão inteiro onde ele
importa, a fila, e tira do PR o que ele repetia.

## A regra

1. **No `pull_request` roda só o leve, e só o que o PR mexe.** O pesado roda no
   `merge_group`, que testa a árvore exata que pousa no `main`. Nada chega ao `main`
   sem a suíte inteira.
2. **Check obrigatório sempre reporta.** Os 34 contextos de
   [`.github/required-status-checks.json`](../../.github/required-status-checks.json)
   aparecem nos dois eventos. O que não roda no PR reporta verde ("pulado") com o
   **mesmo nome**; sem isso o PR espera para sempre um check que nunca vem. Nenhum
   workflow obrigatório usa `paths:` no gatilho, pelo mesmo motivo.
3. **Todo job barra, ou diz por escrito por que não barra** (01/12/2026). Job fora dos
   obrigatórios pode reprovar e o PR entra assim mesmo: os 10 `PWA — <app>` ficaram
   vermelhos em todo grupo da fila desde o #3801, sem barrar nada. Agora cada job que
   roda no PR ou na fila está no mesmo arquivo de um de três jeitos: `contexts`
   (obrigatório), `covered_by` (um agregador obrigatório reprova quando ele reprova:
   `PWA`, `Supply chain`, `Testes (test-*)`, `Security Gate`, `Operator Groups Contract`)
   ou `advisory` (consultivo, com o motivo). Job novo sem classe reprova no PR que o cria
   (`check_queue_jobs_gate`, no `Quality + deploy contract`). Consultivo vermelho em 3
   grupos seguidos, e ainda vermelho no grupo atual, reprova o grupo
   ([`queue-guard.yml`](../../.github/workflows/queue-guard.yml)): o PR que o conserta
   passa no próprio grupo.
4. **Na dúvida, roda.** Evento que não é `pull_request`, lista de arquivos vazia,
   arquivo de infraestrutura ou pasta que a tabela não conhece ligam todo o leve. Um
   job de escopo que falha também não pula nada: só um `false` explícito pula.

5. **Na fila, grupo só de `docs/` pula os portões pesados que não leem `docs/`** (decisão do
   dono, 04/12/2026, "Pode pular, ok"; medido: grupo de 14 min para ~2 min). O escopo calcula os
   arquivos do grupo inteiro (diff de `base_sha` a `head_sha`); só `docs/` (não qualquer `*.md`)
   conta, e lista vazia, erro ao calcular ou um arquivo fora de `docs/` roda tudo. Pulam, com o
   mesmo nome de contexto: Production Contract, CodeQL, PWA, Supply chain, os apps de
   `surfaces/` exceto o `operator-kit`, Browser QA, Admin CSP, Docker deploy image, PostgreSQL +
   Redis runtime stress, as suítes `test-cores` e `test-counter-agent` e o Coverage Gate (nenhum
   código mudou). Rodam só o que lê `docs/`: `test-storefront` e os shards de shop e backstage
   executam apenas os testes de `python3 scripts/local_ci.py readers <app>` (os que citam `docs/`
   ou percorrem o repositório), num shard por app. Não pulam: `operator-kit`, Admin/Unfold,
   Storefront E2E (o SSR read contract roda teste de `docs/reports/`) e os portões leves.

## Quem decide o escopo

Cada workflow com filtro tem um job **Escopo do PR**, que chama a action local
[`.github/actions/ci-scope`](../../.github/actions/ci-scope/action.yml): o
`dorny/paths-filter` (v4.0.3, fixado por SHA) lista os arquivos do PR e
[`scripts/ci_scope.py`](../../scripts/ci_scope.py) os classifica (testes em
`scripts/tests/test_ci_scope.py`).

| Arquivo do PR | Classe | Liga no PR |
|---|---|---|
| `docs/**`, `evidence/**`, `prototypes/**`, qualquer `*.md` | documentação | só as travas sempre ligadas |
| `packages/**`, `shopman/**`, `config/**`, `tools/**`, `locale/**`, `manage.py` | Python | Testes (cores, storefront, counter-agent), Admin/Unfold, Admin CSP, Production Contract, CodeQL |
| `surfaces/<app>/**` | superfície | os testes Python que leem `surfaces/` (só eles, em `Testes (test-storefront)`), unit, component, lint e typecheck daquele app **e** do `operator-kit` (os guardrails do kit leem os apps irmãos; e as travas dos apps que leem o kit rodam no job dele, projeto `operator-kit:siblings`), Production Contract, CodeQL |
| `.github/**`, `scripts/**`, `Makefile`, `Dockerfile`, `constraints.txt`, `.do/**`, raiz de `surfaces/`, pasta nova | infraestrutura | todo o leve, em todos os apps |

## O que roda onde

| Check | `pull_request` | `merge_group` |
|---|---|---|
| Ficou de fora declarado, Quality + deploy contract, Gate da meia-correção, Versões das superfícies, Contrato canônico das superfícies | sempre | sempre |
| Operator Groups Contract | escopo próprio (já existia) | sempre |
| Testes (test-cores / test-storefront / test-counter-agent), Admin/Unfold gate, Admin CSP | se mexeu Python; se mexeu só em tela, `test-storefront` roda os testes Python que leem `surfaces/` | sempre |
| Production Contract, Security Gate (CodeQL) | se mexeu código | sempre |
| `operator-kit`, `<app>-nuxt` (Surfaces Gate) | leve, só nos apps tocados; os outros reportam verde | inteiro: navegador, visual, geometria, a11y, segurança, catálogo |
| Retratos macOS — `pos-nuxt` / `marketing-nuxt` (**não obrigatório**) | se tocou o app, a layer ou o contrato | não roda; noturno no `main` |
| Jornadas do PDV ao vivo, em duas metades (**não obrigatório**) | se tocou o PDV, a Cozinha, a Produção, a layer, o harness ou os arquivos `pos*`/`kds*`/`production*` de `shopman/` | não roda; noturno no `main` |
| Jornadas do Gestor ao vivo (**não obrigatório**) | se tocou o Gestor, a layer, o harness, a suíte de operador da Produção ou os arquivos `order*` de `shopman/` | não roda; noturno no `main` |
| Shop heavy/rest, Backstage seed-1/seed-2/heavy/rest-1/rest-2 (partidos por peso, `scripts/test_shards.py`), Coverage Gate | pulado (agregadores `Testes (test-shop)`/`(test-backstage)` verdes) | sempre |
| Testes de `shopman/` que o PR muda, no Quality + deploy contract: rodam, e o pulado no SQLite tem de estar no gate PostgreSQL (`scripts/reconcile_skips.py --run`, DEV-2026-1800) | sempre | passo pulado (as suítes rodam inteiras) |
| Docker deploy image | pulado | sempre |
| PostgreSQL + Redis runtime stress gate (1) e (2), partidos por peso (`scripts/runtime-shard-weights.json`, #5811) | pulado (agregador de mesmo nome sem o número, verde) | sempre |
| Browser QA, Storefront E2E | pulado | sempre |
| Supply chain, PWA | pulado | sempre |

## macOS fora do caminho obrigatório

Nenhum check obrigatório roda em macOS. Medido em 17/11/2026 em 36 grupos da fila:
`pos-nuxt` e `marketing-nuxt`, então em `macos-15`, esperavam 19 a 20 min por
máquina (mediana), até 88 e 126 min, e a fila derrubou PRs por tempo (#2589, #2531,
#2602, #2605) com todo o resto verde. O único motivo do macOS nesses dois apps é o
**retrato de pixel**, gravado no Chromium do `macos-15`. WebKit não entra: o único
app que o usa (`production-nuxt`) já roda em Linux com `--with-deps`, e a geometria
do PDV mede posição, não pixel.

- O app declara `visualRunner` em `surfaces/contracts.json`; `runner` próprio no
  check obrigatório é recusado pelo `surface_contract.mjs validate`.
- O check do app (`pos-nuxt`, `marketing-nuxt`) roda em Linux tudo menos o retrato:
  unit, component, lint, tipos, e2e, geometria, a11y e segurança.
- O retrato roda em **Retratos macOS — `<app>`** (`surfaces-visual-pinned.yml`), que
  **não é obrigatório**: no PR que toca o app, a layer ou o contrato (`paths:`), toda
  noite no `main` e à mão. Falha noturna abre ou comenta a issue "Retratos presos ao
  macOS reprovaram no main".
- O custo: uma regressão só de pixel nesses dois apps pode chegar ao `main` se o
  autor ignorar o vermelho do PR; a rodada noturna a acusa no dia seguinte. Gravar as
  baselines deles em Linux, como os outros apps, devolve o retrato ao caminho
  obrigatório, mas isso pede regerar e revisar o antes/depois com o dono.

## Jornadas ao vivo fora da fila

As jornadas de operador do PDV (`surfaces/pos-nuxt/tests/e2e-live`: a fumaça J0 e cada
`jN-*.live.spec.ts`, com a J-P5 `jp5-*`) pedem a pilha de verdade: Django semeado, worker,
PDV, Cozinha e Produção compilados. Até 17/12/2026 nenhuma CI as rodava (DEV-2026-1410).

- Roda em **Jornadas do PDV ao vivo** ([`pdv-journeys.yml`](../../.github/workflows/pdv-journeys.yml)),
  pelo mesmo harness da máquina (`scripts/run_pos_e2e_live.sh`, sem filtro: o filtro padrão
  dele é a lista das jornadas). **Não é obrigatório**: no PR que toca o PDV, a Cozinha, a
  Produção, a layer, o harness ou os arquivos `pos*`/`kds*`/`production*` de `shopman/` (`paths:`), toda madrugada no `main` e à mão. Falha
  da madrugada abre ou comenta a issue de label `jornadas-do-pdv`.
- Fora da fila pelo mesmo motivo das jornadas da loja (`journeys-nightly.yml`): a rodada
  passa do teto de um job da fila (`scripts/ci-time-budget.json`: 13 min; a primeira rodada levou
  16,5 min, no PR #5480). Pôr na fila é afrouxar o
  teto, decisão escrita num PR.
- A suíte de operador do Gestor (`surfaces/orders-nuxt/tests/operator`, toda jornada da pasta)
  segue o mesmo molde desde DEV-2026-1415: **Jornadas do Gestor ao vivo**
  ([`gestor-journeys.yml`](../../.github/workflows/gestor-journeys.yml)), pelo harness
  `scripts/run_gestor_operator_live.sh` (Django semeado, worker, relógio de teste, nota e impressora
  simuladas; loja, Cozinha, Produção, PDV e Gestor compilados), com os mesmos gatilhos da tabela; a
  L1 roda num segundo passo, na casa que fecha (`seed --closing-in-minutes`), e a J-P1 da Produção num
  terceiro (`GESTOR_LIVE_SUITE=production-nuxt`, pilha nova, os mesmos builds; DEV-2026-1463, trava
  [`test_jornada_da_producao_na_ci.py`](../../scripts/tests/test_jornada_da_producao_na_ci.py)). Falha da madrugada abre
  ou comenta a issue de label `jornadas-do-gestor`. Trava irmã, na fila:
  [`test_jornadas_do_gestor_na_ci.py`](../../scripts/tests/test_jornadas_do_gestor_na_ci.py).
- As jornadas do ensaio (`surfaces/orders-nuxt/tests/operator/ensaio`: o caminho do balcão, do PDV ao
  fim do dia) rodam em **Jornadas do ensaio** ([`ensaio-journeys.yml`](../../.github/workflows/ensaio-journeys.yml)),
  uma pilha por jornada em paralelo (uns 12 min cada), toda madrugada no `main` e no PR que muda uma delas.
  Não é obrigatório e não mexe no teto da fila. Falha da madrugada abre a issue `jornadas-do-ensaio`. Trava, na
  fila: [`test_jornadas_do_ensaio_na_ci.py`](../../scripts/tests/test_jornadas_do_ensaio_na_ci.py).
- A trava [`test_jornadas_do_pdv_na_ci.py`](../../scripts/tests/test_jornadas_do_pdv_na_ci.py),
  na fila, reprova a jornada que nenhum workflow roda no PR que a muda e todo dia no `main`.
  A dívida declarada nela (jornada que ainda pede peça que o harness não sobe) só encolhe.
  Ela reprova também a jornada que a CI roda e que pula (#5483): pulo guardado por variável
  passa só se o passo dá a variável, e a rodada (as duas de Pix da J6) só se algum passo dá o
  valor dela. Por isso o workflow roda todas as jornadas com a rodada `nao-chega` e, noutra
  pilha, o Pix da J6 com a rodada `pago`.
- São **dois trabalhos em paralelo**, cada um com banco, build e pilha próprios (DEV-2026-1796):
  **Jornadas do PDV ao vivo** (todas as jornadas) e **Jornadas do PDV ao vivo (Pix pago e texto
  cortado)** (a rodada `pago` e a sonda). Num trabalho só, a rodada levava de 43 a 54 min. O custo é
  uma máquina a mais por rodada e uns 5 min de preparo repetido. O disparo à mão com filtro roda só
  no primeiro. De madrugada um terceiro trabalho lê os dois e avisa numa issue só, inclusive quando um
  deles é cortado por tempo; só os dois verdes a fecham.
- O custo: uma regressão do balcão pode entrar se o autor ignorar o vermelho do PR, ou se mexer
  em `shopman/` fora dos `pos*`/`kds*` (rodar em todo PR Python disputaria runner com a fila); a
  rodada da madrugada a acusa no dia seguinte.

## Relógio deslocado de madrugada

Teste que lê o relógio real só quebra numa hora, e essa hora costumava ser a de um PR alheio na
fila: de 14 a 23/12/2026 foram 7 saídas por `failed_checks` (#5120, causa 3).

- **Relógio deslocado (madrugada)** ([`clock-shift-nightly.yml`](../../.github/workflows/clock-shift-nightly.yml))
  roda os mesmos shards do Runtime Gate (shop, backstage e storefront) três vezes, com o relógio do
  processo do pytest deslocado pelo libfaketime para 10h00, 23h55 e 00h05 de Brasília. Às 23h55 a
  rodada cruza a meia-noite. Os shards usam SQLite no próprio processo, então o "agora" do banco
  desloca junto. Um passo confere o relógio do Python e o do SQLite antes da suíte: libfaketime que
  não carregou reprova, nunca roda na hora real.
- O libfaketime não desloca o mtime dos arquivos (vem do kernel, na hora real). Os testes do
  relógio de teste por arquivo (`config/test_clock.py`), que medem o "agora" pelo mtime, saem por
  nome (`FORA_DO_RELOGIO`, no script); eles rodam na fila, onde há um relógio só. A lista só encolhe.
- **Não é obrigatório.** Roda toda madrugada no `main` (02h37), à mão (`gh workflow run
  clock-shift-nightly.yml --ref main`) e no push de um branch `ci-relogio/**`, que usa o arquivo do
  próprio branch. Fora do `main` é ensaio: o resumo do run diz o que faria com a issue.
- Falha no `main` abre a issue "Teste de relógio reprovou com a hora deslocada no main" (label
  `alerta`), ou comenta na aberta, com o teste, a hora simulada e o link do run. Run cortado
  (cancelado ou tempo esgotado) também avisa, como "cortado": o aviso roda em `always()`, e job que
  não deixou resultado conta como falha. Só a rodada inteira verde fecha a issue.
- O plano (horas e shards) mora em [`scripts/relogio_deslocado.py`](../../scripts/relogio_deslocado.py).
  A trava [`test_relogio_deslocado_na_ci.py`](../../scripts/tests/test_relogio_deslocado_na_ci.py), na
  fila, reprova shard do gate que a madrugada não roda.
- O custo: 30 jobs no runner grátis (o repositório é público), cada um com o mesmo teto dos shards
  do gate.

## O custo que aceitamos

- **Defeito pesado aparece na fila, não no PR.** Baseline visual, browser QA ou shard
  do shop que quebra tira o PR da fila e ele volta. É mais lento que ver no PR, e
  continua impossível de chegar ao `main`.
- **Teste que lê documentação.** Algumas suítes Python e guardrails das superfícies
  leem `docs/` (vocabulário, runbooks, governança). Num PR só de docs eles rodam só
  na fila.
- Para ver o pesado antes da fila: `make preflight` (abaixo). Ele roda o visual dos apps sem retrato de pixel
  (`operator-kit`, `kds-nuxt`, `orders-nuxt`, `bi-nuxt`, `purchase-nuxt`, `kitchensink-nuxt`): ali o contrato visual
  mede geometria e contraste, que não dependem da máquina. O de `pos-nuxt` e `marketing-nuxt` é retrato e fica
  listado como remoto (`visualRunner`, seção do macOS acima).

## Antes do PR: o mesmo escopo, na máquina (DEV-2026-098)

O escopo acima decide o que a CI roda; [`scripts/local_ci.py`](../../scripts/local_ci.py)
usa a **mesma** `classify()` e executa os **mesmos** passos, lidos do YAML dos workflows
(sem lista copiada: mudou o workflow, mudou o local).

| Alvo | Quando | O que roda |
|---|---|---|
| `make check-fast` | a cada iteração | pinos da `.venv`, origem dos imports, colisão de migração, ruff e testes dos arquivos tocados, unit do app Nuxt tocado |
| `make check-impact` | antes do push | o que o `pull_request` roda para este diff |
| `make preflight` | antes de promover | `check-impact` + o pesado da fila que o diff alcança (shop/backstage por domínio, fases de navegador dos apps tocados, testes que leem o repositório ou `docs/`) |
| `make ci-local` | infraestrutura, dúvida | tudo o que esta máquina executa |
| `make varredura` | o `ready` roda sozinho | os testes marcados `varredura` (leem o repositório, sem banco; teste marcado que pede banco reprova e diz qual) |
| `make ready pr=<N>` | promover | exige árvore limpa, push, corpo e teto do PR aprovados (com `PR_BASE_SHA`, como a CI) e preflight verde **da árvore do HEAD**; roda sozinho, na árvore do HEAD, o `make ruff` (o alvo do job `Quality + deploy contract`), o `make varredura` e os `tests/*guardrail*` do `operator-kit` e das superfícies que o diff toca; falhou um, não enfileira e diz o comando que reproduz; liga o auto com `--match-head-commit` |

**Preflight na nuvem (01/12/2026, dono: "Nuvem grátis sim").** O preflight pesado roda no
runner grátis do GitHub, não na máquina: `git push origin HEAD:refs/heads/ci-preflight/<nome>`
ou `gh workflow run preflight-nuvem.yml --ref <branch>` (este depois que o workflow estiver
no `main`). Sem preflight local, o `make ready` procura sozinho o run verde do HEAD exato
(artefato `preflight-<sha>`); a evidência local, se existir, continua valendo. Detalhe e
medição: [preflight-nuvem.md](preflight-nuvem.md).

O que só a CI executa sai nomeado como remoto: retrato de pixel (navegador da CI),
PostgreSQL + Redis reais, imagem Docker, Browser QA/E2E, cobertura agregada, PWA,
supply chain, CodeQL. A fila continua sendo o portão: evidência local nunca pula check.

## Como mexer sem travar o repositório

- Job **matriz** que gera check obrigatório (`Testes (test-*)`, os apps de
  `surfaces/`) **não** pode ser pulado no `if:` do job: matriz pulada no nível do job
  reporta um check só, com o nome sem a matriz (`imagem ${{ matrix.group }}` é o
  exemplo vivo), e os obrigatórios nunca chegam. Pule nos **passos**.
- Job **sem matriz** pode ser pulado no `if:` do job: reporta "skipped" com o nome,
  e a proteção do branch lê como verde.
- Agregador (`Testes (test-shop)`, `Testes (test-backstage)`, `Security Gate`) aceita
  `skipped` **só** no `pull_request`; em qualquer outro evento continua reprovando.
- `python scripts/check_canonical_docs.py` confere que os 34 obrigatórios seguem
  produzidos em `pull_request` + `merge_group`.

## Cache dos navegadores mora no `main`

O cache do Actions é escopado por ref: um grupo da fila (`gh-readonly-queue/main/pr-N-<sha>`)
só lê cache do próprio ref e do `main`, e o Surfaces Gate não roda no `main`. Sem isso, todo
grupo baixava do zero os 140 MB de pacotes apt do WebKit do `production-nuxt` e, com o
espelho lento, estourava o teto (#2679, #2756, #2757, 19/11/2026). O
[`playwright-cache-main.yml`](../../.github/workflows/playwright-cache-main.yml) grava no
`main` as mesmas chaves que o Surfaces Gate restaura (no push que muda lock, script ou
contrato, de 6 em 6 horas e à mão), uma por combinação de `surface_contract.mjs matrix
browsers`. O Surfaces Gate só restaura; gravar no ref da fila enchia a cota sem servir a
ninguém.

**A cota é de todos, e o que a fila grava despeja o `main`.** Medido em 19/11/2026, 15h40,
uma hora depois do cache do `main` ser aquecido: 14,6 GB em uso, acima da cota, 11 GB em
branches da fila (71 entradas do `cache: npm` do setup-node, ~170 MB por app por grupo). O
Actions despeja pelo uso mais antigo, e o cache de navegadores do `main` saiu em menos de 25
min; o grupo seguinte voltou a baixar o apt do zero (run 44552779149). Por isso:

- o npm do app-quality e do PWA **só restaura** no PR e na fila (`actions/cache/restore`,
  chave `npm-<os>-<arch>-<hash dos locks do app e do kit>`); quem grava é o job `npm` do
  `playwright-cache-main.yml`, no `main`. Medido em 14/12/2026: o PR #5117 sozinho tinha
  73 caches (8,6 GB) em `refs/pull/5117/merge`; o cache npm do PR saiu (#4791);
- [`cache-cleanup.yml`](../../.github/workflows/cache-cleanup.yml) apaga o cache de branch da
  fila que já não existe e de PR fechado, e, quando o total passa de 9 GB, apaga os caches de
  PR mais antigos até caber em 8 GB. Nunca toca em fila viva, e avisa no log quando o total
  passa do limite;
- o `main` tem teto próprio (#5132). Medido em 14/12/2026, 11h50: o `main` sozinho tinha
  9.272 MB de 10.148 MB, 5.464 MB em blobs do buildkit que cada deploy (`deploy-images.yml`,
  `mode=max`) deixa. A limpeza poda do `main` só o que nenhuma leitura usa mais: blob do
  buildkit com último uso anterior ao índice mais novo do escopo mais atrasado (menos 15 min)
  e chave de conteúdo (npm, pip, codeql) substituída por uma mais nova e sem leitura há 24 h.
  A base do overlay do CodeQL (`codeql-overlay-base-database-…`) sai assim que outra mais nova
  do mesmo prefixo nasce e ninguém a lê há 15 min: a ação grava uma por push no `main` (~380 MB
  por linguagem) e restaura pelo prefixo, que devolve só a mais nova. Medido em 16/12/2026,
  22h35 (#5226): 11 bases somavam 4.002 MB e levavam o `main` a 9.474 MB.
  Duas sobras não esperam essas regras (#5807, 9.605 MB em 24/12/2026). A chave npm de lock que
  o `main` já não tem: a limpeza calcula a chave de hoje de cada app e, com todas gravadas, tira
  as outras `npm-Linux-X64-` sem leitura há 15 min (branch com lock antigo cai no `restore-keys`);
  se o `playwright-cache-main.yml` mudar a fórmula e a limpeza não, nada sai. E o blob do buildkit
  nunca relido que nasceu fora da janela do índice mais novo de todos os escopos: cada deploy só
  do `web` deixava ~80 MB assim até os outros escopos reexportarem.
  A base do CodeQL substituída e lida há menos de 15 min fica, mas não conta para o alvo: ela
  já vai sair, e contá-la abria o alerta a cada push no `main` (#5826).
  Chave do Playwright e índice do buildkit nunca saem. O ensaio com os dados de 14/12 levou o
  `main` a 6.652 MB. Se o `main` podado ainda passa do alvo de 8 GB, a limpeza abre a issue
  "Cache do main passou do alvo da limpeza", com o tamanho por família, e fecha quando volta.
