# Cliente fantasma, fase 1 (spec §6; DEV-2026-165)

Uma tarefa agendada do app Claude, nesta máquina (macOS), sobe uma pilha **local e descartável**,
explora a loja como cliente e grava achados. Não há chave de IA na CI; por isso a volta roda aqui.

## Regras

- **Nunca o alpha, nunca produção.** A pilha só fala com `127.0.0.1`, e `pilha.sh` roda os
  processos com o ambiente limpo (`env -i`): sem `DATABASE_URL`, sem chave de serviço externo.
  Pagamento, WhatsApp e mapas são os falsos do harness E2E, os mesmos de `journeys-nightly.yml`.
- **Nunca dado real.** O seed é o `qa`; telefones e pedidos criados na volta morrem com a pilha.
- **Nunca corrigir nada.** O fantasma só olha e registra; o Chefe transforma achado em reparo.
- **Autônomo, sempre** (dono, 05/12/2026). Todo fantasma (cliente, operador, evento) roda sem
  ninguém aprovar nada: a rodada de 05/12 perdeu o Pix pago esperando aprovação. A tarefa agendada
  nasce com (1) a lista exata dos comandos que roda, liberados um a um em `permissions.allow` do
  `~/.claude/settings.json`, e as pastas dela em `additionalDirectories`; (2) o prompt mandando usar
  exatamente essas formas, caminho absoluto, um comando por chamada, Read e Write para arquivo; (3)
  comando que faltou vai ao resumo, nunca a um pedido; (4) modelo Opus explícito (sem modelo, a
  tarefa herda o padrão do app). Exemplo vivo: a tarefa `shopman-cliente-fantasma`.

## O que há aqui

| Arquivo | Para quê |
|---|---|
| `pilha.sh subir\|estado\|descer` | a pilha: cópia do `origin/main`, seed, Django, worker, loja compilada |
| `papeis.md` | os seis papéis e a ordem do explorador |
| `achados.schema.json`, `validar_achados.py` | o formato do que a volta grava e quem o confere |

## A pilha

- Cópia: `git worktree add --detach ~/.shopman-fantasma/wt origin/main`; `npm ci` na loja e
  `nuxt build` (mesmo build da madrugada); `.venv` do checkout principal
  (`/Users/pablovalentini/Dev/Claude/django-shopman/.venv`), com a cópia e `packages/*` no
  `PYTHONPATH`, como o Makefile.
- Banco: **SQLite** (o settings cai nele sem `DATABASE_URL`), em `~/.shopman-fantasma/wt/db.sqlite3`,
  portanto morre com a cópia. Não precisa de Postgres.
- Seed: `seed --flush --profile qa` com o **horário real da loja** (o `opening_hours` e os feriados
  do seed, sem o piloto automático de staging), para o fantasma ver loja fechada, "Disponível a
  partir das 15h", fornada e encomenda para amanhã como o cliente vê. A tarefa agendada roda às
  10h30 e às 15h30, de segunda a sábado. `FANTASMA_HORARIO=24h scripts/fantasma/pilha.sh subir`
  volta ao antigo (aberta 24 h, sem feriados). Serviços falsos, pagamento de teste e código de
  SMS em arquivo valem nos dois modos.
- Portas: Django `127.0.0.1:8765`, loja `127.0.0.1:3765`; fakes em 8766 (Stripe), 8767 (ManyChat),
  8768 (mapas). Os PIDs ficam em `~/.shopman-fantasma/pids`, logs em `~/.shopman-fantasma/logs`.
- O código de entrada por SMS cai em `~/.shopman-fantasma/otp/code` (6 dígitos, o último enviado).
  Na tela de entrada, tocar em "Prefere receber um código por SMS?". O botão "Simular pagamento"
  do acompanhamento confirma o Pix de teste.
- `descer` mata só os PIDs gravados (nunca por nome), remove a cópia (`git worktree remove --force`),
  o banco e os logs. É idempotente. `subir` falha com a pilha antiga ainda de pé: rode `descer`.
  Se a subida falhar, ela imprime o fim dos logs e desmonta sozinha.

## Como a tarefa agendada usa isto

1. `scripts/fantasma/pilha.sh subir` (sai com 0 só com as duas portas respondendo).
2. Escolher UM papel de `papeis.md` e explorar com o Playwright já instalado no repo
   (`surfaces/storefront-nuxt/node_modules/playwright`, depois do `npm ci` da subida; os navegadores
   ficam em `~/Library/Caches/ms-playwright`), em script descartável FORA do repositório, em
   Chromium headless, `baseURL` `http://127.0.0.1:3765`, 375 px (celular, `isMobile`) ou 1366 px.
3. Gravar `~/.shopman-fantasma/achados/AAAA-MM-DD.json` (lista de achados, vazia se nada errado)
   e as capturas `.png` ao lado dele, com o caminho relativo em `captura`.
4. `python3 scripts/fantasma/validar_achados.py ~/.shopman-fantasma/achados/AAAA-MM-DD.json --capturas`
5. `scripts/fantasma/pilha.sh descer`, sempre, mesmo com erro no meio.
6. Cada achado leva a **hora local** em que foi visto, no primeiro item de `passos`
   (ex.: "10:42, segunda: abro o cardápio"); o esquema não muda.
7. Achado vira `make intake tipo=achado` com o passo a passo e a captura (a cargo do Chefe).

## Tempos medidos (03/12/2026, um Mac, caches quentes)

| Etapa | Tempo |
|---|---|
| `subir` inteiro (cópia, `npm ci` ~14 s, `nuxt build` ~31 s, migrate, seed, processos) | 179 s |
| `descer` | 12 s |
| Uma volta de um papel | até 10 min |

## Fase 2: a sonda dentro do alpha (DEV-2026-280)

A fase 2 não é uma tarefa desta máquina: é o comando `fantasma_alpha`
(`shopman/backstage/services/fantasma_alpha.py`), que o `maintenance_worker` do alpha chama uma vez por
dia, de segunda a sábado, a partir das 10h30. Só roda com `SHOPMAN_ENVIRONMENT=staging` e nunca com o
go-live armado. Não pede credencial nem contexto `doctl`.

- **O que faz:** o papel 7 de `papeis.md` (operador no balcão) e o papel 8 (evento do Watchman), numa
  transação que termina desfeita. Nada da volta fica no banco, exceto o resultado: cada volta vira uma
  linha de `FantasmaAlphaRun` (abaixo). As portas que saem do processo (o e-mail crítico síncrono, HTTP, o
  e-mail do Django) são
  trocadas por gravadores durante a volta.
- **Onde ler o resultado:** o resultado de cada volta fica no banco do alpha, na tabela
  `FantasmaAlphaRun`, que o deploy não troca. `python manage.py fantasma_alpha --resultado` imprime o
  último em JSON, com o dia, a hora, o
  `ok` e cada conferência; `--resultado --dia AAAA-MM-DD` lê um dia. O log do componente
  `maintenance-worker` continua: uma linha `INFO` que começa por `fantasma_alpha: volta simulada`, diz
  `desfeita sem sobra` (ou `o desfazer FALHOU` quando algo ficou gravado) e lista cada conferência com `ok`
  ou `falhou`, e uma linha `WARNING` `fantasma_alpha: falhou <nome>: <motivo>` por conferência que falhou.
  O `flow.stopped` do `maintenance_worker` que aparece logo antes é o da parada simulada.
- **Achado:** cada linha `falhou` vira `make intake tipo=achado` (a cargo do Chefe), com a linha do log como
  prova. Não há captura: a sonda usa os serviços das telas, não as telas.
- **Agora, sem esperar o dia:** `python manage.py fantasma_alpha --force` no alpha (os portões de ambiente
  e de go-live valem também com `--force`).

