# Deploy DigitalOcean

Este guia é o caminho canônico para subir o Shopman na DigitalOcean sem o
operador chamar Docker manualmente. O alvo atual é `shopman-nelson` na App
Platform, com web ASGI, worker de diretivas, job de release, PostgreSQL e cache
Valkey compatível com Redis.

## Decisão

Use DigitalOcean App Platform para aplicação/worker/job e DigitalOcean Managed
Databases para PostgreSQL e Valkey. Valkey não deve ser tratado como banco
`dev` implícito no App Platform; o blueprint referencia clusters gerenciados
nomeados para manter staging alinhado ao contrato de produção.

Fontes oficiais usadas para este contrato:

- App spec YAML, Dockerfile, workers, jobs e bindable variables:
  <https://docs.digitalocean.com/products/app-platform/reference/app-spec/>
- Variáveis de ambiente e secrets:
  <https://docs.digitalocean.com/products/app-platform/how-to/use-environment-variables/>
- Bancos no App Platform:
  <https://docs.digitalocean.com/products/app-platform/how-to/manage-databases/>
- Valkey como substituto Redis-compatible do Managed Caching:
  <https://docs.digitalocean.com/products/databases/valkey/>

## Blueprint

O arquivo `.do/app.alpha-subdomains.yaml` registra o perfil tecnico de pre-go-live
derivado do spec vivo (ingress host-based: `www.nelsonboulangerie.com.br` → loja
Nuxt, API/Admin/backstage em `*.boulangerie.com.br`). Produção usa
`.do/app.subdomains.yaml` (trocar `STORE_DOMAIN`). Ambos definem:

- `web-operator` e `web-storefront`: o MESMO Django (imagem `web`, Daphne ASGI em
  `config.asgi:application`) em dois services, divididos só pelo ingress do `api.`:
  `/api/v1/backstage/` e o resto do host (Admin, SSE `/events/`, webhooks, menuboard)
  vão ao `web-operator`, em CPU compartilhada com 2 GB (`apps-s-1vcpu-2gb`, desde 26/12/2026); `/api/v1/` (a API
  da loja) vai ao `web-storefront`, compartilhado (`apps-s-1vcpu-1gb`). Cada um tem
  a própria instância. Sessão, CSRF, `ALLOWED_HOSTS` e o fanout do SSE são do app,
  iguais nos dois; os BFFs seguem em `https://api.<domínio>`. Trava:
  `shopman/shop/tests/test_do_spec_django_split.py`;
- `directive-worker`: `python manage.py process_directives --watch`;
- `release`: job `PRE_DEPLOY` com `check --deploy`, `migration_safety` e
  migrations. O `migration_safety` roda ANTES do `migrate` e, pós-`go-live-v1`,
  RECUSA o deploy quando ha migracao destrutiva pendente sem ponto de
  restauracao declarado em `SHOPMAN_MIGRATION_BACKUP_REF`
  ([backup-e-restore](../runbooks/backup-e-restore.md)). Antes e depois do
  go-live, recusa também o codigo que nao conhece migracao ja aplicada no banco
  (rollback por cima de migracao), salvo confirmacao em `SHOPMAN_DB_AHEAD_ACK`
  ([rollback-de-deploy](../runbooks/rollback-de-deploy.md));
- `postgres`: PostgreSQL 16 gerenciado (`shopman-staging-postgres`);
- `cache`: Valkey 8 gerenciado (`shopman-staging-cache`), exposto ao Django via `REDIS_URL`;
- pagamentos em staging técnico via `payment_mock` para Pix e cartão, com
  `SHOPMAN_ALLOW_MOCK_PAYMENT_ADAPTERS=true` e auto-confirmação de Pix, até
  existirem credenciais sandbox reais de EFI/Stripe;
- OTP de staging exige um canal de entrega funcional; o contrato HTTP nunca
  devolve o código;
- instância Nelson ativa via `SHOPMAN_INSTANCE_APPS`, `SHOPMAN_CUSTOMER_STRATEGY_MODULES`
  e `SHOPMAN_INSTANCE_MODIFIERS`;
- health check da plataforma sempre barato: Django em `/health/live/` (sem banco) e
  os nove Nuxt em `/health/live` (sem chamar o Django). `/ready/` e `/health/ready`
  ficam para smoke e diagnóstico.

O deploy é por **imagens**, e o deployment é **um por run**: o workflow
`.github/workflows/deploy-images.yml` builda no GitHub Actions só os componentes
alterados e publica no DOCR (`registry.digitalocean.com/nelsonboulangerie/shopman`,
tag por componente). Publicar a tag **não** dispara nada: `deploy_on_push` está
desligado em todos os componentes de imagem do app vivo. Depois que o manifesto prova
que tudo foi publicado, o job `manifest` cria **um** deployment
(`POST /v2/apps/{id}/deployments`, causa `manual`, segredo
`DIGITALOCEAN_APP_DEPLOY_TOKEN`), espera `ACTIVE` e grava no manifesto
`deploy_mode: single_deployment` com o id; o **Pre-go-live Smoke** confere esse
deployment. Merge em `main` continua sendo deploy no alpha (~6 min);
`concurrency` sem cancel serializa merges seguidos. O modo é lido do spec vivo a
cada run: ligado em todos volta ao modo antigo (um deployment por tag); ligado
só em parte dos componentes, o run falha.

O `.do/app.alpha-subdomains.yaml` é o **spec de registro/espelho de referência**, NÃO a fonte aplicada. ⛔ **Nunca** aplique esse arquivo com `apps update`: o update troca o spec inteiro, e todo `SECRET` do arquivo está sem `value`, então sobe **vazio** (incidente de 17/12/2026, abaixo). Mudança de env/spec no App Platform sai só por `make deploy-spec-apply context=shopman-do-app-admin app=<APP_ID>`, que parte do spec vivo e mantém o `EV[...]` de todo segredo. Atenção: envs `RUN_AND_BUILD_TIME` (ex.: `NUXT_PUBLIC_*`) são assadas no bundle client — mudá-las exige REBUILD da imagem do componente (redeploy), não basta env runtime.

O `Dockerfile` já compila CSS e agora roda `collectstatic` no build. O runtime
serve `/static/` por WhiteNoise, então App Platform não precisa de volume
compartilhado entre release job e web para CSS/admin/assets.

## Segredos Obrigatórios

Use também o runbook de fechamento em
[`docs/runbooks/release-secrets-runbook.md`](../runbooks/release-secrets-runbook.md),
que lista os nomes exatos de variáveis, a configuração do WhatsApp público da
loja e os comandos de validação.

Antes do primeiro deploy com `DJANGO_DEBUG=false`, crie estas variáveis como
encrypted runtime variables no nível do app:

```env
DJANGO_SECRET_KEY=<segredo forte>
DOORMAN_ACCESS_LINK_API_KEY=<segredo forte>
EFI_WEBHOOK_TOKEN=<token webhook sandbox/produção>
MANYCHAT_WEBHOOK_SECRET=<segredo HMAC webhook>
```

O blueprint **não** define `DOORMAN_MESSAGE_SENDER_CLASS`, e isso é deliberado.
Ele declarava `shopman.doorman.senders.LogSender` para permitir staging técnico
sem envio real de OTP — só que esse sender entra em cena sempre que
`SHOPMAN_OTP_DELIVERY_CHAIN` fica vazia, e esvaziar a cadeia é a primeira coisa
que alguém tenta durante uma queda da Comtele. O resultado seria o código de
login de todo cliente no log de produção. Sem a env, o default é o
`ConsoleSender`, que a trava de boot recusa fora de DEBUG: a mesma edição agora
derruba o processo em vez de vazar em silêncio. Quem quiser staging sem envio
declara a cadeia (`SHOPMAN_OTP_DELIVERY_CHAIN=console`) com `DJANGO_DEBUG=true`.
O código nunca é exposto na UI. Senders `ConsoleSender` e `LogSender` são
somente de desenvolvimento e a trava de boot os recusa fora de DEBUG.
Para piloto público, `MANYCHAT_API_TOKEN` é obrigatório: o token ManyChat é diferente de `MANYCHAT_WEBHOOK_SECRET` e de
`DOORMAN_ACCESS_LINK_API_KEY`. O primeiro autentica chamadas outbound Shopman ->
ManyChat; o segundo valida webhooks HMAC inbound; o terceiro autentica a criação
servidor-servidor de AccessLinks.

Em planos PostgreSQL pequenos, use pool antes de manter conexões Django
persistentes. O alpha usa o pool legado de nao-producao `shopman-staging-pool`:

```env
DATABASE_URL=${postgres.shopman-staging-pool.DATABASE_URL}
DATABASE_CONN_MAX_AGE=0
DATABASE_DISABLE_SERVER_SIDE_CURSORS=true
```

`DATABASE_CONN_MAX_AGE` é `0`, com ou sem pool. Sob ASGI/Daphne cada request roda
numa thread nova, então `60` não reaproveita conexão nenhuma: só deixa o backend
ocioso até o GC (bancada de 01/10: 15 ociosas depois de 100 requests; com `0`,
zero). No Postgres pequeno sem pool isso vira `remaining connection slots are
reserved`. Aplicado no spec vivo em 01/10/2026 (decisão D21). Com pool em modo
transaction, mantenha `DATABASE_DISABLE_SERVER_SIDE_CURSORS=true`.

**Reuso de conexão: pool do psycopg, um por processo.** Com `DATABASE_CONN_MAX_AGE=0`
o `config/settings.py` liga o pool do psycopg (`OPTIONS["pool"]`): as conexões são do
processo, não da thread, e voltam ao pool no fim de cada request. Antes dele, cada
request abria conexão nova (no ar, 30 a 160 ms de TLS até o PgBouncer). Bancada local
de 10/10 (Daphne, Postgres sem TLS, 200 requests): `/health/ready/` 9,0 → 2,6 ms e
`/api/v1/storefront/menu/` 56 → 35 ms de média, 1 → 0 sessão nova por request.

| Env | Default | Para quê |
|---|---|---|
| `DATABASE_POOL_MAX_SIZE` | `8` | teto de conexões por processo; `0` desliga o pool sem deploy de código |
| `DATABASE_POOL_MIN_SIZE` | `1` | conexões mantidas abertas |
| `DATABASE_POOL_TIMEOUT` | `10` | segundos esperando conexão livre antes do `PoolTimeout` |
| `DATABASE_POOL_MAX_IDLE` | `300` | segundos até fechar conexão parada |

Funciona com o PgBouncer em modo transaction porque o Django já desliga prepared
statements (`prepare_threshold=None`) e usa binding no cliente. O pool não cria sessão
SET nenhuma, então não muda o risco do `search_path` abaixo. As conexões de servidor
continuam limitadas pelo PgBouncer; daqui saem só conexões de cliente. Quantas o pool
PgBouncer tem de ter está logo abaixo.

### Quantas conexões o balcão pede (medido em 21/12/2026, L152)

Cada processo Django tem o pool psycopg acima, mas quem conta conexão de **servidor** é o
pool PgBouncer `shopman-staging-pool` (modo transaction), dividido por todos: cinco
processos fixos (`web-operator` com o PDV, `web-storefront`, `directive-worker`,
`maintenance-worker`, `ifood-poll-worker`; um Daphne ou um comando por contêiner, um
contêiner cada) e o `release` no deploy. Em modo transaction a conexão de servidor só fica
presa enquanto dura a transação; conexão de cliente parada não ocupa nada
(`max_client_conn` 5000).

| O quê | Medido | Onde |
|---|---|---|
| Plano do banco | `db-s-1vcpu-1gb`: `max_connections` 25, 3 reservadas ao superusuário; 22 para pools e porta direta | `pg_settings`, porta 25060 |
| Transação média no PgBouncer | 4,9 ms (consulta 1,5 ms); espera média por servidor 0,08 ms | `SHOW STATS`, acumulado do processo |
| Uma venda de 10 linhas | 95 consultas (salvar e revisar) + 164 (fechar); ≤ 500 com leituras do terminal e diretivas | bancada, `CaptureQueriesContext` |
| Movimento real (Yooga, 81.255 vendas, 644 dias) | média 126 por dia; pior hora 90 (1,5 por minuto); pior minuto 17 | `backstage_historicalsale` |

**A conta.** Teto por venda: 500 consultas × 4,9 ms = 2,5 s de conexão de servidor. No
pior minuto já visto, 17 vendas × 2,5 s = 42 s em 60 s: 0,7 conexão ocupada em média.
Com 5 conexões, a chance de uma transação esperar é 0,09% (Erlang C) e a espera é de
milissegundos. Para encher as 5 seria preciso perto de 100 vendas por minuto, seis vezes o
pior minuto da história da loja. **Na vazão, 5 bastam.**

**O que 5 não dão é folga contra transação presa.** Quando as 5 estão ocupadas por
transação que não termina (lock de migração no deploy, `select_for_update` esperando,
transação esquecida aberta), toda consulta dos cinco processos entra na fila do
PgBouncer, e a fila espera até `query_wait_timeout` (120 s), não os 10 s do psycopg: o
`DATABASE_POOL_TIMEOUT` só conta a espera por uma vaga do pool local, e a checagem da
conexão (`CONN_HEALTH_CHECKS`) também vai para a fila do PgBouncer. O processo trava com
as 8 vagas presas, e quem chega depois cai em `PoolTimeout`.

**Decisão: o pool PgBouncer vai a 10 no corte**, modo transaction. Dobra a folga contra
transação presa, custa nada, volta com um comando, e deixa 12 das 22 conexões para a porta
direta do dia D (purga, carga, `pg_dump`). O passo e a volta estão no
[pré-flight §2](../runbooks/go-live-preflight.md#2-runtime-e-migrations); o
`make production-readiness target=1` lê o pool pelo `doctl` e reprova o corte enquanto
ele não estiver em 10, com o comando exato.

O SSE devolve a conexão depois de cada leitura (`shopman/shop/eventstream.py`). Sem
isso, cada `EventSource` aberto segurava uma conexão a vida inteira, e com pool isso
esgota o pool: na bancada, 8 streams levaram as 8 conexões e o 9º cliente caiu.

Request cancelado no meio (cliente fechou a aba, o BFF abortou o upstream) deixa a
conexão que a thread do request abriu DEPOIS do `request_finished` fora do alcance do
Django. Com pool, cada uma dessas é uma conexão a menos para sempre; foi o que derrubou
o `web-operator` em 14/10/2026 (`PoolTimeout` em todo request até o restart). O
`shopman/shop/orphan_connections.py` devolve ao pool, no começo de cada request, a
conexão cuja thread dona já morreu, e loga `db_connection_orphan_reclaimed count=N`.
Algumas por hora é o normal de clientes desistindo; centenas por minuto, ou
`PoolTimeout` voltando, é sinal de outro vazamento (thread viva segurando conexão).

O pool é só para a aplicação. **Cópia do banco (`pg_dump`/`pg_restore`) vai pela
conexão direta** (porta `25060`, banco `shopman`), nunca pelo pool (`25061`): em modo
transaction o `pg_dump` deixa `search_path=''` numa conexão de servidor que o próximo
cliente herda, e o `directive-worker` passa a não achar `orderman_directive`.

Para exercitar gateways sandbox reais, adicione também:

```env
EFI_CLIENT_ID=<sandbox>
EFI_CLIENT_SECRET=<sandbox>
EFI_CERTIFICATE_PATH=<path no container ou estratégia de secret file>
EFI_PIX_KEY=<sandbox>
STRIPE_PUBLISHABLE_KEY=<sandbox>
STRIPE_SECRET_KEY=<sandbox>
STRIPE_WEBHOOK_SECRET=<sandbox>
MANYCHAT_API_TOKEN=<sandbox/staging>
MANYCHAT_SUBSCRIBER_RESOLVER=shopman.guestman.contrib.manychat.resolver.ManychatSubscriberResolver.resolve
MANYCHAT_WHATSAPP_ID_FIELD_ID=<id do campo espelho WhatsApp ID no ManyChat>
IFOOD_MERCHANT_ID=<sandbox/staging>
```

Enquanto EFI/Stripe sandbox nao estiverem configurados, staging deve permanecer
explicitamente em mock:

```env
SHOPMAN_PIX_ADAPTER=shopman.shop.adapters.payment_mock
SHOPMAN_CARD_ADAPTER=shopman.shop.adapters.payment_mock
SHOPMAN_ALLOW_MOCK_PAYMENT_ADAPTERS=true
SHOPMAN_EXPOSE_MOCK_CAPTURE=true
SHOPMAN_MOCK_PIX_AUTO_CONFIRM=false
```

O caminho de conclusao do Pix mock no alpha e o MANUAL: o botao "Simular
pagamento" (`SHOPMAN_EXPOSE_MOCK_CAPTURE`). `SHOPMAN_MOCK_PIX_AUTO_CONFIRM` e a
alternativa automatica para ambientes sem gente clicando; com o botao exposto o
auto-confirm nao e injetado (as duas envs juntas emitem `SHOPMAN_W018`).

Isso permite testar checkout, criacao de pedido, tela de pagamento, fila de
diretivas e transicao para pedido pago sem bloquear por credenciais externas.
O `manage.py check --deploy` emite `SHOPMAN_W006` nesse modo. Para habilitar
gateway real, troque os adapters para `payment_efi`/`payment_stripe` somente
depois de preencher as credenciais listadas acima; se faltar certificado EFI,
segredo Stripe ou webhook secret, o release falha com `SHOPMAN_E009`.

Staging técnico precisa configurar WhatsApp, SMS ou e-mail para exercitar o
login. O código raw só pode aparecer no sender explícito de desenvolvimento,
nunca na resposta HTTP.

### ManyChat inbound e AccessLink

O fluxo ManyChat -> Shopman que cria link de acesso usa:

- URL: `POST https://<app>/api/auth/access/create/`
- Header recomendado: `X-Api-Key: <DOORMAN_ACCESS_LINK_API_KEY>`
- Alternativa equivalente: `Authorization: Bearer <DOORMAN_ACCESS_LINK_API_KEY>`
- Header de corpo: `Content-Type: application/json`

`MANYCHAT_API_TOKEN` nunca deve ser usado nesse header: ele serve para o
Shopman chamar a API ManyChat, nao para o ManyChat chamar o Shopman.

Payload minimo para WhatsApp:

```json
{
  "source": "manychat",
  "manychat_id": "{{contact.id}}",
  "whatsapp_id": "{{contact.whatsapp_id}}",
  "first_name": "{{contact.first_name}}",
  "last_name": "{{contact.last_name}}",
  "next": "/checkout/"
}
```

`whatsapp_id` e obrigatorio para AccessLink originado de WhatsApp. Alias como
`phone` nao sao aceitos nesse contrato para evitar autenticar o cliente errado.
Para notificacoes outbound, espelhe esse mesmo `whatsapp_id` em um Custom User
Field pesquisavel e configure `MANYCHAT_WHATSAPP_ID_FIELD_ID`; o lookup de
subscriber usa esse campo antes do `phone` generico do ManyChat.

### Login web via WhatsApp

Para cliente que chega pela web, existem duas rotas canonicas:

1. **Cliente inicia a conversa**: o storefront abre o mesmo WhatsApp com uma
   mensagem pronta de login/checkout. A automacao ManyChat recebe a mensagem,
   chama `POST /api/auth/access/create/`, e devolve o AccessLink.
2. **Mensagem outbound sem conversa aberta**: exige template WhatsApp aprovado
   pela Meta e suporte operacional do ManyChat para resolver/criar o contato.

`/fb/sending/sendContent` nao e um OTP universal por telefone. Ele envia
conteudo para um `subscriber_id` ManyChat ja resolvido; nao substitui template
aprovado nem permissao de importacao/resolucao de contatos.

Sem os segredos obrigatórios, o release job falha fechado. Sem as credenciais
dos gateways, o `make smoke-gateways-sandbox` permanece bloqueado por
credenciais, como esperado.

## Primeiro Deploy

Para criar um ambiente novo do zero, a execução operacional seria:

```bash
doctl auth init --context shopman-alpha
doctl auth switch --context shopman-alpha
doctl projects create --name "Shopman Alpha" --purpose "Web Application" --environment Staging
doctl databases create shopman-staging-postgres --engine pg --version 16 --region nyc3 --size db-s-1vcpu-1gb --num-nodes 1 --wait
doctl databases create shopman-staging-cache --engine valkey --version 8 --region nyc3 --size db-s-1vcpu-1gb --num-nodes 1 --wait
doctl databases db create <postgres-id> shopman
doctl databases user create <postgres-id> shopman
doctl apps spec validate .do/app.alpha-subdomains.yaml
doctl apps create --spec .do/app.alpha-subdomains.yaml --project-id <project-id> --wait
```

`doctl apps spec validate` vale para o template versionado do repo, sem payloads
`EV[...]`. Nao use esse comando para validar um spec vivo capturado por
`apps spec get`: ele valida como se fosse app novo e rejeita secrets encrypted.
Para spec vivo de app existente, valide contra o app alvo:

```bash
doctl apps propose --spec /tmp/spec-vivo.yaml --app <app-id>
```

`apps propose --app` preserva a semantica de app existente, aceita `EV[...]` e
mostra diff/custo antes de qualquer update.

O usuário `shopman` precisa ter permissão de criação no schema `public` do banco
`shopman`; sem isso o release job passa em `check --deploy`, mas falha em
`migrate` com `permission denied for schema public`.

Para subir código novo, **não use doctl**: o merge em `main` dispara o workflow
`deploy-images.yml` (build → DOCR → tag → um deployment criado pelo próprio
workflow, `deploy_mode: single_deployment`). O `doctl` aqui serve apenas para mudança de env/spec/topologia
(ver abaixo), nunca para subir código.

Aplicar o spec do repo por cima do app vivo é proibido. O caminho é o
`make deploy-spec-apply`, que lê o vivo e leva só as mudanças comuns que o
drift declara (criar, apagar, trocar valor). Topologia (componente novo) ele não
leva: aí se edita uma cópia do spec vivo, nunca o arquivo do repo.

> ⛔ **Incidente de 17/12/2026:** o arquivo do alpha aplicado direto subiu os segredos
> vazios e o deploy `618fd31b` morreu no `release`. Ver
> [conferir-spec-digitalocean.md](../runbooks/conferir-spec-digitalocean.md).

> ⛔ **Pré-condição de QUALQUER `apps update`:** rode
> `make deploy-spec-drift context=shopman-do-app-admin` imediatamente antes.
> (O contexto se chamava `shopman-spec-update` até 30/09/2026; foi renomeado para nomear o papel, não o comando perigoso (`apps update`). Em 01/10/2026 o token foi rotacionado (D-022 em `docs/coordination/DECISIONS.md`), mesmo nome de contexto.)
> Ele tem que sair **[OK]**, e **exit 2 ("leitura cega") não é OK**.
>
> O contexto importa tanto quanto o comando. O token de deploy
> (antigo contexto `shopman-alpha-deploy`, removido do doctl local em 30/09/2026;
> o mesmo escopo vive no segredo do GitHub) não tem escopo de database, e com ele o `apps spec get`
> devolve o `databases` só com `name`, sem dar erro. Foi essa leitura, mandada de
> volta num `apps update` (deployment `ded45b84`, 29/09/2026 21:47 UTC), que fez todo
> deploy novo morrer em `Creating database` com InternalError, por 21 horas.
> O `make deploy-spec-apply` lê o vivo **com o mesmo contexto** e recusa a
> leitura cega. Ver
> [conferir-spec-digitalocean.md](../runbooks/conferir-spec-digitalocean.md).

```bash
make deploy-spec-drift context=shopman-do-app-admin                    # tem que sair [OK]
make deploy-spec-apply context=shopman-do-app-admin app=<app-id>       # resumo chave a chave e propose; não aplica
make deploy-spec-apply context=shopman-do-app-admin app=<app-id> yes=1 # aplica e acompanha o deployment
```

O script recusa drift sujo e leitura cega, grava o spec vivo e o novo em
arquivos 0600 fora do repo (`~/.shopman-spec-apply/`), guarda o id do
deployment ACTIVE, roda `apps propose` e só aplica com `yes=1`. Se o deployment
não ficar ACTIVE, imprime o comando que devolve o spec de antes.

Depois do deploy:

```bash
make release-readiness-strict json=1
make smoke-gateways-sandbox json=1
```

O primeiro comando ainda só fica verde para release real depois de anexarmos
evidência manual/física de QA Omotenashi e pré-produção. O segundo só fica verde
quando Focus NFe homologação, Efí sandbox, Stripe test, iFood e ManyChat
estiverem com sandbox/staging reais; Focus/Efí/Stripe em modo produção são
bloqueio explícito fora de produção.

## Bootstrap de Dados e Admin

Para staging técnico inicial, rode o seed Nelson uma única vez antes de qualquer
dado real existir. O seed cria um superuser técnico `admin`, mas fora de DEBUG
ele exige `ADMIN_PASSWORD` forte e falha fechado se a senha estiver ausente ou
óbvia.

Fluxo canônico:

```bash
ADMIN_PASSWORD=<senha-forte-temporaria> python manage.py seed --flush
SHOPMAN_ADMIN_PASSWORD=<senha-forte-do-dono> python manage.py bootstrap_admin \
  --username pablo \
  --deactivate-seed-admin
```

Depois que staging tiver dados de piloto, não use `seed --flush`; recriar o
dataset passa a ser uma operação destrutiva deliberada. Para DigitalOcean App
Platform, execute o bootstrap via console/job temporário e remova as senhas do
ambiente do app depois da execução.

Execução real de 2026-05-06:

- `bootstrap-staging` rodou como job `POST_DEPLOY`, executando `seed --flush`
  e `bootstrap_admin`;
- usuário `pablo` ficou como superuser nominal e `admin` técnico foi desativado;
- a senha de `pablo` foi guardada fora do repo em
  `~/.shopman/shopman-staging-admin-2026-05-06.txt`;
- a API recusou a remoção do componente temporário com `403`, então ele foi
  neutralizado para `python manage.py check --deploy`, sem envs secretas.
  Remova o componente no painel ou com um token que permita apagar componentes
  da App Platform.

## Domínio

Comece pela URL `.ondigitalocean.app`. Quando o staging estiver saudável,
adicione o domínio definitivo, por exemplo:

```text
staging.seudominio.com.br
```

Ao adicionar domínio próprio, confirme que:

- `DJANGO_ALLOWED_HOSTS` inclui o domínio;
- `CSRF_TRUSTED_ORIGINS` inclui `https://...`;
- `SHOPMAN_DOMAIN` e `WHATSAPP_STOREFRONT_URL` apontam para a URL pública;
- o domínio está como `PRIMARY` na App Platform.

## Fase 1 — cutover por subdomínios (headless: loja no apex `/`)

Depois do headless (Django não serve mais páginas de cliente), a topologia final
desacopla **por domínio**. Blueprints prontos (schema validado com `doctl apps spec
validate --schema-only`):

- **Alpha primeiro**: [`.do/app.alpha-subdomains.yaml`](../../.do/app.alpha-subdomains.yaml)
  — referencia o app vivo em `alpha.nelsonboulangerie.com.br`, pagamentos MOCK,
  reusa o Postgres/Valkey nao-producao. Nao aplicar este arquivo diretamente no
  app vivo porque secrets foram omitidos.
- **Produção** (depois de validar): [`.do/app.subdomains.yaml`](../../.do/app.subdomains.yaml)
  — template no apex real (trocar `STORE_DOMAIN`), pagamentos reais + secrets.

Topologia (apex = loja):

| Host | Componente | O quê |
|---|---|---|
| `seudominio.com` (apex) | `storefront-nuxt` | loja Nuxt em `/` |
| `api.seudominio.com` | `web` (Django) | API REST + webhooks |
| `admin.seudominio.com` | `web` (Django) | admin/operador (Unfold, KDS, produção) |
| `pos.seudominio.com` | `pos-nuxt` | PDV Nuxt em `/` |
| `cozinha.seudominio.com` | `kds-nuxt` | KDS em `/` |
| `gestor.seudominio.com` | `orders-nuxt` | gestor de pedidos em `/` |
| `prod.seudominio.com` | `production-nuxt` | produção em `/` |
| `compras.seudominio.com` | `purchase-nuxt` | compras em `/` |
| `central.seudominio.com` | `hub-nuxt` | Central de Apps em `/` |
| `mkt.seudominio.com` | `marketing-nuxt` | cockpit de Marketing em `/` |
| `bi.seudominio.com` | `bi-nuxt` | B.I. em `/` |

**Por que subdomínios e não path único:** o BFF das superfícies Nuxt serve `/api/v1`
e `/api/auth`; o Django também tem `/api/*`. Na raiz isso colide. Em subdomínios cada
superfície só tem o próprio `/api` — a colisão evapora.

**Como o cross-domain funciona (já implementado, sem CORS):** o navegador só fala com o
próprio host (apex ou subdomínio da superfície). O servidor Nuxt (BFF,
`server/utils/djangoProxy.ts`) proxia
para `api.` por baixo: seta `origin`/`referer` = host do Django (CSRF passa) e repassa o
`Set-Cookie` do Django **host-only** para o host da loja — a sessão nasce no domínio do
cliente. Exige (já é o caso no código): `SESSION_COOKIE_DOMAIN`/`CSRF_COOKIE_DOMAIN`
**não setados** (host-only); `CSRF_TRUSTED_ORIGINS` inclui `https://api.` e `https://admin.`.

**DNS — automático quando a zona está na DigitalOcean.** Se os nameservers do domínio
forem `ns1/ns2/ns3.digitalocean.com` e a zona estiver na MESMA conta do app, basta o
campo `zone:` em cada `domains:` do spec — a App Platform cria os registros + certs TLS
no deploy (não crie CNAME manual, causaria conflito). É exatamente o caso de
`nelsonboulangerie.com.br` (zona na DO, conta `NB//IT`): o cutover de staging é só o
`doctl apps update`. Se a zona estivesse num DNS externo, aí sim seriam CNAMEs manuais.

**Passos do cutover (zona externa; na DO pule o passo 1):**

1. **DNS (só se externo):** aponte o apex e os hosts da tabela para o alvo
   `*.ondigitalocean.app` do app (o painel mostra o alvo ao adicionar cada domínio).
2. **Spec/template:** troque `STORE_DOMAIN` pelo domínio real em uma cópia de
   `.do/app.subdomains.yaml` e valide o template com `doctl apps spec validate`.
   Para app vivo existente, não aplique esse template direto: rode
   `make deploy-spec-drift context=shopman-do-app-admin`, capture o spec
   vivo com `apps spec get` no mesmo contexto (token que lê databases), porte apenas os deltas, preserve `SECRET/EV[...]`,
   valide com `doctl apps propose --spec /tmp/spec-vivo.yaml --app <APP_ID>` e
   só então faça `apps update` sobre o spec vivo editado.
3. **Knob único:** `SHOPMAN_STOREFRONT_BASE_URL=https://seudominio.com` (apex) vira **todos**
   os links de cliente (notificações, magic link, "ver site"). `NUXT_DJANGO_BASE_URL` das
   superfícies → `https://api.seudominio.com`; `NUXT_APP_BASE_URL=/` em cada host.
4. **Produção:** trocar os adapters de pagamento mock pelos reais + secrets e usar
   `SHOPMAN_ENVIRONMENT=production`.

**Verificação end-to-end (gate do plano):**
- Loja: `https://seudominio.com/menu` carrega, add→carrinho→checkout→pagamento→tracking.
- Magic link: link de notificação `https://seudominio.com/a?t=…` autentica e cai no pedido.
- API: `https://api.seudominio.com/api/v1/storefront/home/` responde; `/health` e `/ready` ok.
- Admin/operador: `https://admin.seudominio.com/admin/` loga e abre consoles (pedidos/KDS/produção).
- PDV: `https://pos.seudominio.com/` opera (login operador, venda, fechamento).
- Nuxt: `/health/live` responde em todos; nos apps de operador `/health/ready` também.
- Marketing: login e leitura não geram
  outbox; `make marketing-diagnose` não mostra divergência. Envio real só entra no
  roteiro após G-H08/G-H09 e canário autorizado.
- Notificações: WhatsApp/ManyChat entrega com links apontando para o apex.

## Media

Arquivos estáticos ficam resolvidos pelo build + WhiteNoise. Arquivos de usuário
(foto de receita, anexos) não podem morar no disco da App Platform: o contêiner
não tem disco persistente e o arquivo some no próximo deploy.

Decisão (D-010, 01/10/2026): **Cloudflare R2**, fora da DO. O código lê a flag
`SHOPMAN_MEDIA_STORAGE` (vazia = disco local, como sempre; `r2` = R2) e, com
`r2`, exige `R2_ACCOUNT_ID`, `R2_BUCKET`, `R2_ACCESS_KEY_ID` e
`R2_SECRET_ACCESS_KEY` (opcional `R2_URL_EXPIRE_SECONDS`, padrão 3600). Faltando
alguma, o boot cai listando o que falta. Ver `config/media_storage.py` e
[settings.md](../reference/settings.md#arquivos-de-usuário-cloudflare-r2).

Essas envs **não** estão nos specs versionados de `.do/` de propósito: o vivo
ainda não as tem, e o drift acusaria. Quando o dono entregar bucket e token
([passo a passo](../runbooks/r2-passo-a-passo-do-dono.md)), elas entram no
painel da DO como segredo (Encrypt) em App-Level Environment Variables (valem
para web, workers e release), e só então, com a palavra dele, `SHOPMAN_MEDIA_STORAGE=r2`. Depois de
ligado no vivo, acrescente as chaves aos specs versionados com `EV[...]`.

Até lá, uploads manuais seguem descartáveis.

## Critério de Pronto

Staging técnico está pronto quando:

1. App Platform deploya `web`, `directive-worker` e `release` sem erro.
2. `/health/` e `/ready/` respondem 200.
3. `make release-readiness` não reporta falhas locais.
4. `make release-readiness-strict` aponta somente bloqueios externos reais.
5. `marketing-nuxt` responde em `/health/live` e `/health/ready` (rotas da layer), enquanto os dois
   consumers de Marketing continuam desligados se o canário ainda não foi autorizado.

Piloto público só fica pronto quando:

1. Gateways sandbox/staging passam em `make smoke-gateways-sandbox`.
2. QA Omotenashi físico/staging está registrado.
3. Media persistente está decidido e configurado se houver upload real.
4. PostgreSQL e Valkey estão em plano gerenciado adequado para o risco do piloto.
5. Marketing só participa depois de shadow reconciliation sem mismatch inexplicado,
   canário interno observado e autorização explícita; deploy saudável não concede esse
   gate.
