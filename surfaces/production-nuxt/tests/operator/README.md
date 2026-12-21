# Suíte de operador da Produção (Playwright, Django de verdade)

A Produção **compilada** contra o Django de uma pilha de pé, com as pessoas fazendo o que
fazem: a Gerente entra com senha e libera o dispositivo, quem opera o chão (a Produção) se
identifica na tela de bloqueio e digita o PIN no teclado da tela, e a cliente olha a loja
no celular. Nenhum estado nasce por API, Admin ou banco.

Regra da casa: `docs/coordination/ROUNDS/EXCELENCIA-base.md`, seção "Teste como um
operador de verdade". As jornadas a canonizar estão na seção 8 de
`docs/plans/EXCELENCIA-PRODUCAO-PLANO.md`. Os e2e de mock (`tests/e2e/`, `npm run
test:e2e`) seguem como estão: eles cobrem geometria e acessibilidade; esta suíte cobre o
gesto de verdade.

| Spec | Jornada | Papéis |
|---|---|---|
| `jp1-a-madrugada.spec.ts` | J-P1: às 13h de hoje (relógio de teste da pilha), a loja vende o Pain au Chocolat pela fornada planejada e diz "Disponível a partir das HH"; a Gerente libera o tablet; quem opera a Produção entra com PIN, confirma o previsto do lote de hoje do Pain au Chocolat e o finaliza com 2 de perda e o motivo ("Assou demais"); a Gerente, com o PIN dela, confirma a Qualidade (lote com perda é exceção: "Confirmar assim"); a loja mostra o Pain au Chocolat disponível agora (sem a linha "Disponível a partir das…"). Abre e finaliza o lote do dia, então roda **uma vez por seed**; pede `OPERATOR_CONTROL_DIR` e pula sem ela | Gerente e quem opera a Produção (tablet 1024 px com toque) · Gerente com PIN (Produção, celular 375 px) · cliente (loja, 375 px) |
| `jp3-zerar-nao-cancela.spec.ts` | J-P3: a Produção corrige um lote planejado para 0 e lê "Cancelar lote é com o gerente." no lugar do botão (nada vai ao servidor); a Gerente, com o PIN dela, abre "Cancelar lote…" no Croissant Manteiga de hoje e lê "N un. encomendadas: M pedidos" e os pedidos antes do botão (tablet e celular), escolhe o motivo e cancela; no celular, tira do plano de amanhã a Focaccia do dia com o motivo escrito. Audita enquadramento e contraste (4,5) do que decide o gesto. Cancela os dois lotes, então roda **uma vez por seed**. A loja não entra: a variável `OPERATOR_STORE_URL` é exigida pela configuração, mas a jornada não a abre | quem produz e Gerente com PIN (Produção, tablet 1024 px com toque) · Gerente com PIN (Produção, celular 375 px) |
| `jp9-receitas.spec.ts` | J-P9 (WP-F05): a Gerente cria uma receita à mão, anota a água ("A conferir: …"), procura um insumo que não existe e encontra "Abrir o Compras", publica com SKU novo (a tela pergunta), edita a água e publica a versão 2, e compara as duas lendo qual é a publicada e de quando; a Produção, com PIN, lê a receita e a nota e não tem "Editar" nem "Nova receita"; a Gerente confere a comparação e a nota no celular. A receita nasce com nome e SKU únicos por rodada, então a jornada roda quantas vezes quiser no mesmo seed. A loja não entra (`OPERATOR_STORE_URL` é exigida pela configuração, mas não é aberta) | Gerente e quem produz, com PIN (Produção, tablet 1024 px com toque) · Gerente com PIN (Produção, celular 375 px) |
| `jp-tempo-real.spec.ts` | WP-F15: dois tablets da Produção com PIN; o tablet B fica na Finalização com o selo ao vivo, a Produção confirma o previsto do primeiro lote de hoje no tablet A, e o cartão do lote nasce no tablet B, "em produção desde …", em menos de 3 s, sem recarregar. Com o canal cortado (Django de pé), o selo diz "a cada 30 s". Com `OPERATOR_DJANGO_STOP` e `OPERATOR_DJANGO_START` (comandos que param e sobem o Django da pilha), também para o Django: o dado velho vira o aviso do cabeçalho com "Tentar de novo", a Qualidade e a Finalização abertas pelo menu sem leitura mostram o erro com "Tentar de novo", e com o Django de volta o selo torna a "Ao vivo". Abre um lote planejado de hoje por rodada (três no seed) | quem produz, com PIN (Produção, dois tablets 1024 px com toque) |
| `jp6-a-virada-do-dia.spec.ts` | J-P6 (WP-F19): com o relógio de teste da pilha em hoje, 23h50, a Produção entra no tablet e no celular e confirma um lote de hoje; às 23h57 as duas telas dizem "Hoje" sem aviso; o relógio vai a 0h01 e, sem ninguém tocar, as duas passam a "Hoje" do dia novo e mostram "N lotes de ontem ainda em produção" com "Ver"; o "Ver" leva a "Ontem", e confirmar um lote de lá abre o painel com "Este lote é de DD/MM." (fecha sem confirmar). Pede `OPERATOR_CONTROL_DIR` (a mesma pasta do `TEST_STACK_CONTROL_DIR` do Django) e pula sem ela. Confirma um lote planejado de hoje, então roda uma vez por lote a confirmar no seed | quem produz, com PIN (Produção, tablet 1024 px com toque e celular 375 px) |
| `jp7-falta-de-insumo.spec.ts` | J-P7 (WP-F11): a Produção confirma a Focaccia do dia de hoje com 70 (o seed planeja 10 e a massa de ciabatta do estoque cobre cerca de 66) e lê "Falta 1240 g de massa Ciabatta"; é aviso, e ela abre assim mesmo. Na Finalização a falta trava; "Fechar com autorização" abre o diálogo de sempre ("Autorizar fechar com falta"), e a Gerente toca no próprio nome e digita o PIN. Sem campo de texto livre; a massa é feita na casa, então não há "Pedir no Compras". Abre e fecha o lote, então roda **uma vez por seed**. A loja não entra. A falta de insumo comprado, com a entrada pelo Compras, é a #3661 | quem produz, com PIN, e Gerente com PIN (Produção, tablet 1024 px com toque) |
| J-P4, na suíte do Gestor (`surfaces/orders-nuxt/tests/operator/jp4-rendeu-menos-que-o-encomendado.spec.ts`) | J-P4 (WP-F06): a cliente encomenda pela loja, o Caixa aceita no Gestor, a Produção finaliza rendendo menos que o encomendado e fecha com a verdade, e o Gestor mostra "Promessa em risco". Mora com a J6 porque usa os gestos da cliente e do Caixa de lá (importá-los daqui carrega duas cópias do Playwright). | Caixa com PIN (Gestor) · cliente (loja, 375 px) · quem produz, com PIN (Produção) |

Os papéis vêm de `shopman/shop/management/commands/setup_operators.py` (o `seed` roda o
comando): Gerente `joyce` (senha `admin`, PIN 1234), quem produz, `diofer` (PIN 1234). Nunca o
superusuário. Os gestos (entrar, travar, PIN) são os do operator-kit
(`surfaces/operator-kit/tests/support/operatorGestures.ts`); `support/operator.ts` guarda
só o que é da Produção.

## Subir a pilha

Exemplo com as portas do WP-F00 (Django `:8095`, Produção `:3196`, loja `:3197`, banco
`shopman_exc_f00`). Use as suas se outra pilha estiver rodando: confira com
`lsof -nP -iTCP:<porta> -sTCP:LISTEN`. Builds e a suíte seguram a trava de prévia da
máquina (`lockf /tmp/shopman-previa.lock …`).

1. **Ambiente do Django** (na raiz do repositório ou da worktree):

   ```bash
   export DATABASE_URL=postgres://localhost:5432/shopman_exc_f00
   export DJANGO_DEBUG=true DJANGO_ALLOWED_HOSTS='*' DJANGO_SECRET_KEY=dev-local-operador-1234567890
   export SHOPMAN_OTP_DELIVERY_CHAIN=console   # nenhum SMS
   export SHOPMAN_STOREFRONT_BASE_URL=http://127.0.0.1:3197 SHOPMAN_PRODUCTION_BASE_URL=http://127.0.0.1:3196
   export CSRF_TRUSTED_ORIGINS=http://127.0.0.1:3196,http://127.0.0.1:3197
   unset REDIS_URL
   ```

   Numa worktree, o `PYTHONPATH` precisa da worktree e de cada `packages/*` (o `.venv` da
   raiz aponta para a árvore principal). Se o Postgres local quebrar com
   `wait_c() got an unexpected keyword argument 'timeout'`, o `.venv` está com
   `psycopg-binary` atrás do `psycopg`: instale `psycopg-binary` na mesma versão com
   `pip install --no-deps --target <pasta>` e ponha a pasta na frente do `PYTHONPATH`, sem
   mexer no `.venv` compartilhado.

2. **Banco, seed, Django e worker**:

   ```bash
   createdb shopman_exc_f00
   .venv/bin/python manage.py migrate --noinput
   SHOPMAN_STAGING_AUTOPILOT=true .venv/bin/python manage.py seed --flush   # loja aberta 24h
   .venv/bin/python manage.py runserver 127.0.0.1:8095 --noreload > /tmp/producao-django.log 2>&1 &
   .venv/bin/python manage.py process_directives --watch > /tmp/producao-worker.log 2>&1 &
   ```

   O `runserver` e o worker sobem SEM `SHOPMAN_STAGING_AUTOPILOT`: o piloto automático
   daria os gestos que a jornada quer ver a pessoa dar.

   O seed planeja para hoje os lotes do Croissant, da Focaccia do dia e do Pain au
   Chocolat; a J-P1 usa o do Pain au Chocolat, que as jornadas do Gestor não tocam (a J6
   cancela o de amanhã). Para rodar a J-P1 de novo, rode o seed de novo.

3. **A loja e a Produção compiladas** (`nuxt dev` recarrega sozinho e derruba jornada
   longa). A loja sobe à parte; a Produção só se compila, quem a sobe é a suíte, na porta
   `OPERATOR_PRODUCTION_PORT` (padrão 3196), com a exceção declarada de teste do envelope
   estrito (`NUXT_SHOPMAN_ENVIRONMENT=test` e `SHOPMAN_ALLOW_INSECURE_TEST_UPSTREAM=1`, as
   mesmas dos e2e de mock):

   ```bash
   (cd surfaces/storefront-nuxt && npx nuxt build && NUXT_DJANGO_BASE_URL=http://127.0.0.1:8095 HOST=127.0.0.1 PORT=3197 node .output/server/index.mjs &)
   (cd surfaces/production-nuxt && NUXT_DJANGO_BASE_URL=http://127.0.0.1:8095 NUXT_SHOPMAN_ENVIRONMENT=local npx nuxt build)
   ```

## Rodar

```bash
cd surfaces/production-nuxt
OPERATOR_DJANGO_URL=http://127.0.0.1:8095 \
OPERATOR_STORE_URL=http://127.0.0.1:3197 \
npm run test:operator
```

Sem essas variáveis, ou sem a Produção compilada, a suíte recusa rodar e diz o que falta.
A J-P6 viaja no tempo: suba o Django e o worker com `TEST_STACK_CONTROL_DIR=<pasta>` e rode
a suíte com `OPERATOR_CONTROL_DIR=<a mesma pasta>` (`config/test_clock.py`); sem ela, a
J-P6 pula.
As capturas de cada gesto (`01-tablet-liberado.png`, …) vão para
`test-results/operator/` (fora do git).

## Armadilhas medidas

- **Cookies em `127.0.0.1` valem para todas as portas.** Loja e Produção dividem o pote;
  por isso cada papel e cada dispositivo têm o próprio contexto de navegador.
- **Na Produção o PIN entra no quarto dígito.** O gesto do kit espera o "4 de no mínimo" e
  o Confirmar do PDV; aqui a tela de bloqueio sai sozinha. `support/operator.ts` faz o
  gesto da Produção e confirma só se a tela pedir.
- **O tablet deitado tem toque.** Com toque e 1024 px ou mais, "Confirmar" abre o painel
  encaixado "Quanto está previsto?" à direita; sem toque, um modal. A J-P1 usa o tablet de
  verdade (`support/stack.ts`, `device("tablet")`).
- **O seed não põe Pain au Chocolat na vitrine** (nem sobra de ontem): o que a vitrine tem
  dele é o que o lote de hoje rende na Finalização (#3404). Antes do Confirmar, a loja o
  oferece pela fornada planejada do dia.
- **A frase da loja depende da hora** (#5074). O Pain au Chocolat tem `ready_from` 09:00
  no seed, e desde a DEV-2026-1363 (17/12/2026) a frase segue o lote: com o lote do dia
  planejado ou em produção e a vitrine vazia, a página diz "Disponível a partir das HH", o
  mais tarde entre 9h e a previsão do lote pelo ritmo medido, com o Adicionar aceso. Depois
  do FINALIZAR, com vitrine, a página não diz nada depois das 9h e diz "Disponível a partir
  das 9h" antes delas (a hora declarada é piso). Por isso a J-P1 fixa a loja às 13h de hoje
  pelo relógio de teste da pilha antes de conferir o ANTES e o DEPOIS.
- **A CI roda a J-P1** nas Jornadas do Gestor ao vivo (`.github/workflows/gestor-journeys.yml`,
  passo "Jornada da madrugada da Produção (J-P1)"): o mesmo harness
  (`scripts/run_gestor_operator_live.sh` com `GESTOR_LIVE_SUITE=production-nuxt`), numa pilha
  nova e com os builds do passo das jornadas do Gestor, no PR que muda esta suíte e toda
  madrugada no `main`. As outras jornadas desta pasta ainda não rodam em CI.
- **As encomendas do seed reservam.** Os pedidos em andamento que o seed vincula aos lotes
  de hoje reservam pelo caminho do commit (`Order.data["hold_ids"]`), e a Produção lê o
  encomendado do Croissant de hoje pela régua das reservas (#3665).
