# Backup antes do `migrate`, e restore ensaiado

> **O que este runbook cobre:** o banco Postgres gerenciado da DigitalOcean —
> backup automático, point-in-time recovery, o que olhar antes de um deploy com
> migração de risco, e como ensaiar uma restauração de verdade.
>
> **O que ele NÃO cobre:** o *cofre de dados curados* (catálogo, receitas,
> fornecedores, regras, copy) exportado em XLSX pelo `export_backup`. Isso é
> outra camada, com outra finalidade, e vive em
> [`docs/guides/backup-and-restore.md`](../guides/backup-and-restore.md). As
> duas se complementam: o Postgres salva o **histórico**, o cofre salva o
> **trabalho humano**. Nenhuma das duas substitui a outra.

**Por que ele existe.** Todo merge no `main` dispara um deploy, e o job
`release` (PRE_DEPLOY) roda `migrate --noinput` contra o banco real, em ~6
minutos, sem ninguém olhando. O runbook de
[rollback de deploy](rollback-de-deploy.md) manda, para migração destrutiva,
"restaurar o banco do snapshot pré-deploy" — e até 22/09/2026 **nenhum passo do
processo tirava esse snapshot**, nem dizia onde procurá-lo. Este documento fecha
essa ponta: o snapshot existe (a DO o tira sozinha), o que faltava era saber
**qual** ponto no tempo usar, ter isso anotado antes, e ter alguém que já tenha
feito o restore uma vez.

---

## 1. O que existe hoje

Um cluster *managed* de PostgreSQL 16 na DigitalOcean:

| Ambiente | Cluster | Onde está declarado |
|---|---|---|
| Alpha, e produção a partir do dia D | `shopman-staging-postgres` | spec vivo do `shopman-nelson`; versionado em `.do/app.alpha-subdomains.yaml` (`databases:`) |

A loja vira produção no próprio app vivo, no mesmo banco (D-029). O
`shopman-headless-postgres` que o `.do/app.subdomains.yaml` anexa **não existe** na
conta (`doctl databases list`, 10/10/2026): é nome de modelo para um app novo.

O que a DigitalOcean entrega por padrão, sem nada a instalar e sem custo extra
(cada afirmação com a página de onde veio):

- **Backup diário automático, retido por 7 dias.** "PostgreSQL cluster backups
  run automatically once per day and are retained for seven days"
  ([restore-from-backups](https://docs.digitalocean.com/products/databases/postgresql/how-to/restore-from-backups/)).
  O horário do backup é escolhido pela DO e **não pode ser mudado** (mesma
  página).
- **Point-in-time recovery de 7 dias, com granularidade de segundos.** "Full
  cluster backups are taken daily and write-ahead-logs are maintained to allow
  you to restore to any point-in-time within the previous seven days"
  ([features](https://docs.digitalocean.com/products/databases/postgresql/details/features/));
  "Point-in-time-recovery (PITR) is limited to the last 7 days"
  ([limits](https://docs.digitalocean.com/products/databases/postgresql/details/limits/));
  o seletor do painel tem "Date, Hrs, Mins, and Secs"
  ([fork-clusters](https://docs.digitalocean.com/products/databases/postgresql/how-to/fork-clusters/)).
- **Restaurar cria sempre um cluster NOVO.** "Restoring creates a new copy of
  the cluster's primary node… restoring into the existing primary node would
  create multiple database timelines" (restore-from-backups). Não existe
  restauração *in place*. O cluster restaurado nasce com nomes de banco e
  usuários iguais aos da origem, mas **host, porta e senha novos**.
- **Restore e fork são o mesmo mecanismo.** "Creating a database from a backup
  is the same as forking a database in the control panel"
  ([API reference](https://docs.digitalocean.com/reference/api/reference/databases/)).
  É por isso que o caminho automatizável se chama `fork`.

### O que isto cobre e o que não cobre

| Cobre | Não cobre |
|---|---|
| Deploy que corrompeu ou apagou dado nos últimos **7 dias** | Qualquer estrago descoberto **depois de 7 dias** — a janela expira e o dado vai junto |
| Voltar a um instante exato antes do `migrate` | Voltar **só uma tabela**: o restore é do cluster inteiro |
| Perda do nó primário (a DO recupera sozinha) | O Valkey/cache: "Backups are also not supported for Caching or Valkey clusters" ([API reference](https://docs.digitalocean.com/reference/api/reference/databases/)) — o cache é descartável por desenho |
| Erro humano no banco (DELETE sem WHERE, migração ruim) | **Destruir o cluster**: "Destroying a database cluster destroys the backups of that database" (restore-from-backups). Apagar o cluster apaga a rede junto com ele |

⚠️ **O limite de clusters é uma trava operacional real.** O padrão da conta é
**10 clusters**; quando ele é atingido, a opção "Restore from backup" nem
aparece no painel
([limits](https://docs.digitalocean.com/products/databases/postgresql/details/limits/)).
Descobrir isso na hora do incidente é tarde: confira a folga durante o ensaio
(seção 3), não durante o desastre.

### O que dá para fazer por API/`doctl` e o que só existe no painel

| Ação | API v2 | `doctl` | Painel |
|---|---|---|---|
| Listar backups de um cluster | `GET /v2/databases/{uuid}/backups` | `doctl databases backups <cluster-id>` | sim |
| Criar cluster a partir de backup / PITR | `POST /v2/databases` com o objeto `backup_restore` (`database_name` + `backup_created_at`) | `doctl databases fork <nome> --restore-from-cluster-id <uuid> [--restore-from-timestamp "2026-09-23 14:05:00 +0000 UTC"] --wait` | Actions → **Restore from backup** → **Restore to New Cluster** |
| Valores válidos de região/plano/versão | `GET /v2/databases/options` | — | sim |

Fontes: [fork-clusters](https://docs.digitalocean.com/products/databases/postgresql/how-to/fork-clusters/),
[doctl databases fork](https://docs.digitalocean.com/reference/doctl/reference/databases/fork/),
[doctl databases backups](https://docs.digitalocean.com/reference/doctl/reference/databases/backups/),
[API reference](https://docs.digitalocean.com/reference/api/reference/databases/).

**Não existe `doctl databases restore` nem endpoint `.../restore`.** A página
"Restore from Backups" documenta só o caminho do Control Panel; o equivalente
automatizável é o `fork`, e a própria DO diz que são a mesma coisa. Quem quiser
script usa `fork`; quem quiser clicar usa o painel.

**Escopo de token** ([API scopes](https://docs.digitalocean.com/reference/api/scopes/database/create/)):
listar backups pede `database:read`; criar o fork é um `POST /v2/databases` e
pede `database:create` mais os acompanhantes obrigatórios `database:read`,
`regions:read`, `sizes:read` e `actions:read` — e `database:view_credentials`
para ler a connection string do cluster novo.

> ⚠️ **Medido em 22/09/2026:** os tokens do contexto `shopman-alpha-deploy`
> nesta máquina **não têm escopo de database** — qualquer `doctl databases …`
> devolve 403. Tudo nesta seção veio da documentação da DO, não de medição na
> conta. Antes do ensaio, gere um token com os escopos acima (é a primeira
> tarefa da seção 3) — ou faça tudo pelo painel, onde a permissão é a do login.

> **Atualização em 29/09/2026:** o contexto `shopman-alpha-deploy` continua
> sem `database:read`, mas o contexto já existente `shopman-do-app-admin` possui
> leitura. A [auditoria somente leitura](../reports/2026-09-29-backup-pitr-verification.md)
> confirmou o cluster de staging online e oito backups diários consecutivos.
> Não gere outro token apenas para listar backups. Isso não prova que o contexto
> tenha os escopos de criação/conexão necessários para o ensaio.

> **30/09/2026:** o contexto `shopman-alpha-deploy` foi **removido** do doctl
> local (token cego para databases e, pior, era o default). Use
> `--context shopman-do-app-admin` explícito; o default agora é o contexto vazio
> `default`, que falha alto. O `shopman-do-app-admin` se chamava `shopman-spec-update` até 30/09/2026; foi renomeado para nomear o papel, não o comando perigoso (`apps update`). Em 01/10/2026 o token foi rotacionado (D-022 em `docs/coordination/DECISIONS.md`), mesmo nome de contexto.

> **01/10/2026:** nesta máquina restam só dois contextos, `default` (vazio) e
> **`shopman-do-app-admin`**. `shopman-spec-update` e `shopman-alpha-deploy` **não
> existem mais**: onde este runbook disser contexto, é
> `--context shopman-do-app-admin`. Ele tem `database:read` e
> `database:view_credentials` (lista backups, lê a connection string) e **não**
> tem `database:create` nem `database:delete`: o `fork` devolve 403 (medido,
> ver [Ensaio de 01/10/2026](#ensaio-de-01102026)).

> **16/12/2026:** continua igual. `doctl databases create --restore-from-cluster-name`
> com este contexto também volta `403 You are not authorized to perform this
> operation` (request `a9136582-…`), e `databases connection` funciona no
> cluster novo. O caminho de hoje é o painel para criar e apagar, e o
> `doctl` para todo o resto (ver [Ensaio de 16/12/2026](#ensaio-de-16122026)).

---

## 2. Antes de um deploy com migração de risco

"De risco" tem definição, não é sentimento: é migração que contém
`RemoveField`, `DeleteModel`, `RenameField`, `RenameModel` ou `AlterField` — a
lista do [ADR-015](../decisions/adr-015-backward-compat-policy-post-prod.md).
Migração aditiva volta por redeploy da versão anterior e não precisa disto.

### 2.1 Saber o que o deploy vai fazer no banco

```bash
# leitura pura; não escreve nada, não migra nada
DJANGO_DEBUG=true DATABASE_URL='postgresql://…' make migrations-pending
```

O `DJANGO_DEBUG=true` não é enfeite: sem ele as travas de produção do settings
recusam a máquina local antes de o alvo ler qualquer coisa (detalhe e variante
para worktree no passo 3 da seção 3).

A connection string sai no painel da DO (cluster → **Connection details**) ou,
com token de escopo `database:view_credentials`, em
`doctl databases connection <cluster-id>`. A saída separa o que é aditivo do que
é destrutivo, nomeando a operação:

```
migration-safety: clear
política ADR-015: inativa (pré-go-live) — tag go-live-v1 ausente e SHOPMAN_GO_LIVE não declarada
banco 'default': 3 migração(ões) pendente(s), 1 com operação destrutiva.
  [aditiva   ] orderman.0021_order_observation
  [DESTRUTIVA] orderman.0022_remove_order_note (RemoveField)
  [aditiva   ] shop.0044_ruleconfig_window
```

`make migrations-plan` mostra o plano cru do Django (`showmigrations --plan`),
aplicadas e pendentes, quando você quiser ver a fila inteira.

**Nenhuma destrutiva na lista → siga o deploy normal.** O resto desta seção é
para quando há.

### 2.2 Anotar o ponto no tempo

Esta é a parte que nenhum código faz por você, e é a parte que salva o dia.

1. Confirme que existe backup recente do cluster:
   ```bash
   doctl databases backups <cluster-id>          # size + created_at de cada um
   ```
   Pelo painel: cluster → **Backups**.
2. Anote, no PR do deploy ou no canal de operação, **três coisas**:
   - o **instante UTC** imediatamente anterior ao deploy (é o alvo do PITR —
     ele aceita qualquer segundo dos últimos 7 dias, então o que importa é ser
     um instante *antes* de o `migrate` começar);
   - o **cluster de origem** (`shopman-headless-postgres` ou
     `shopman-staging-postgres`);
   - a **contagem de referência** para conferir depois:
     ```sql
     SELECT count(*) FROM orderman_order;
     SELECT id, ref, created_at FROM orderman_order ORDER BY created_at DESC LIMIT 1;
     ```
3. Declare esse ponto no ambiente que roda o `release`, na variável
   `SHOPMAN_MIGRATION_BACKUP_REF` (App Platform → Settings → componente
   `release` → Environment Variables):
   ```
   SHOPMAN_MIGRATION_BACKUP_REF=PITR 2026-09-23T14:05:00Z, shopman-staging-postgres
   ```

O conteúdo é texto legível por gente, com uma exigência: ele **carrega o
instante em ISO 8601 com fuso** (`2026-09-23T14:05:00Z` ou
`2026-09-23T11:05:00-03:00`). `-`, `n/a`, `TBD` e vazio não contam, e texto sem
instante com fuso também não.

**A declaração vence.** Ela vale por **24 horas** contadas do instante que
carrega (`SHOPMAN_MIGRATION_BACKUP_MAX_AGE_HOURS` muda a janela). A variável
fica no spec depois do deploy; sem prazo, a declaração de hoje desarmaria a
trava para toda migração destrutiva dos meses seguintes. Instante mais de 15
minutos no futuro também não vale: o ponto de restauração é um instante *antes*
do deploy, não um jeito de a declaração nunca vencer.

Vencida (ou sem instante, ou no futuro), a trava volta a armar e o log do
release diz o motivo e o valor lido. O que fazer: anotar um ponto de
restauração novo (passos 1 e 2), trocar o valor da variável e dar redeploy.
Depois do deploy, pode apagar a variável: a próxima migração destrutiva pede
uma declaração nova de qualquer forma.

O ponto não é agradar um parser; é que, às 3h da manhã, o instante de
restauração esteja escrito em algum lugar que não seja a memória de quem deu o
deploy, e que seja o instante **deste** deploy.

### 2.3 A trava que recusa o deploy

O job `release` roda, **antes** do `migrate`:

```
python manage.py check --deploy && python manage.py migration_safety && python manage.py migrate --noinput && …
```

O `migration_safety`
([`shopman/shop/migration_safety.py`](../../shopman/shop/migration_safety.py))
lê o mesmo plano que o `migrate` vai executar e recusa o deploy — saída
diferente de zero, `PRE_DEPLOY` vermelho, versão nova não sobe — em duas
situações:

- migração destrutiva pendente **e** `SHOPMAN_MIGRATION_BACKUP_REF` vazia,
  sem instante, vencida ou no futuro, com a política do ADR-015 armada.
  `AlterField` só conta como destrutivo quando muda o que chega ao banco (tipo,
  tamanho, nulidade, coluna...); mudar `choices`, `help_text` ou
  `verbose_name` não gera SQL e não segura o deploy;
- não deu para ler o plano de migração. Um portão que não enxerga recusa, em vez
  de dizer "pode passar".

**Quando a política está armada:** `SHOPMAN_GO_LIVE=true` no ambiente (a imagem
do app não carrega o `.git`, então a tag `go-live-v1` não é legível lá dentro —
declarar essa env é item do [cutover](go-live-cutover.md)). Em dev e na CI vale
a tag; `SHOPMAN_ADR015_FORCE=1`/`0` força, para simulação.

**Antes do go-live a trava não segura nada** — ela só imprime o plano no log do
release, marcando cada destrutiva. É de propósito: a política do ADR-015 vale a
partir da tag, e armá-la antes seria inventar uma regra que o projeto não tomou.
A visibilidade, essa vale desde já.

⚠️ **O `run_command` do job mora no spec, não no código.** Mudá-lo no
repositório não muda o app vivo: alguém precisa aplicar o spec
(`doctl apps update`). Enquanto isso não acontece, a trava existe no `main` e
está **inerte no ar** — ver seção 4.

### 2.4 Se der errado depois do deploy

Classifique a mudança e siga o [rollback de deploy](rollback-de-deploy.md).
Para o caso destrutivo, o caminho é o da seção 3 com um detalhe que muda tudo:
**você não restaura por cima**. Você cria o cluster restaurado, valida, e só
então reaponta o app (`DATABASE_URL` / bloco `databases:` do spec) para ele,
pelo [cutover §0b](go-live-cutover.md#0b-ensaio-de-reapontar-o-app-para-o-banco-restaurado):
depois de reapontar, esvazie o Valkey (o cache não tem backup e guarda o estado
do banco de antes) e faça a mesma troca do passo 4 também no spec versionado
`.do/app.alpha-subdomains.yaml`, ou o drift acusa e o próximo spec aplicado do
arquivo volta o app para o cluster antigo. Trocar só o `cluster_name` não
reaponta o app (medido no [ensaio de 21/12](#ensaio-de-21122026-reapontar-o-app-falhou)). Enquanto valida, congele novos deploys e preserve o cluster atual: ele é a
evidência do que aconteceu, e destruí-lo destrói os backups dele junto.

---

## 3. Ensaio de restauração

Um backup nunca restaurado é uma esperança, não um backup. O ensaio é o que
transforma "a DO faz backup" em "nós sabemos restaurar". Faça **contra o alpha**
(`shopman-staging-postgres`), com o app de produção intocado.

**Tempo medido (16/12/2026):** cerca de 6 min do clique até o cluster `online`,
mais 2 min de conferência com os comandos do passo 3. Reserve 30 min, contando
a leitura deste runbook.

### Passo 0 — token com escopo (uma vez)

Gere em **API → Tokens** um token com `database:read`, `database:create`,
`database:view_credentials`, `regions:read`, `sizes:read`, `actions:read` (e
`database:delete` para o passo 4). Sem
isso, faça tudo pelo painel — é o mesmo procedimento, clicando.

⚠️ O contexto `shopman-do-app-admin` (o único que existe em 01/10/2026) **não
basta**: lê backups e credenciais, mas o `fork` volta `403 You are not authorized
to perform this operation`. Ou um token com os escopos acima, ou o painel.

### Passo 1 — anotar a verdade do cluster de origem

Conecte no alpha e guarde os números que você vai conferir depois:

```sql
SELECT count(*) FROM orderman_order;                                     -- total de pedidos
SELECT id, ref, created_at FROM orderman_order ORDER BY created_at DESC LIMIT 1;  -- último pedido
SELECT count(*) FROM django_migrations;                                  -- migrações aplicadas
SELECT app, name FROM django_migrations ORDER BY id DESC LIMIT 5;        -- as cinco últimas
```

Anote também o **instante UTC** deste momento — é o alvo do PITR.

### Passo 2 — criar o cluster restaurado

```bash
doctl --context shopman-do-app-admin databases list               # uuid de shopman-staging-postgres
doctl --context shopman-do-app-admin databases backups <cluster-id>  # confirme que há backup recente

# o fork pede database:create, que shopman-do-app-admin NÃO tem (403 em 01/10/2026)
doctl --context <contexto com database:create> databases fork shopman-restore-drill \
  --restore-from-cluster-id <cluster-id> \
  --restore-from-timestamp "2026-09-23 14:05:00 +0000 UTC" \
  --wait
```

Sem `--restore-from-timestamp`, a DO usa o backup mais recente
([doctl databases fork](https://docs.digitalocean.com/reference/doctl/reference/databases/fork/)).

O `doctl` tem um segundo caminho, que deixa escolher plano, região e versão
(o `fork` não deixa). Pede o mesmo `database:create`:

```bash
doctl --context <contexto com database:create> databases create shopman-restore-drill-AAAAMMDD \
  --engine pg --version 16 --region nyc3 --size db-s-1vcpu-1gb --num-nodes 1 \
  --restore-from-cluster-name shopman-staging-postgres \
  --restore-from-timestamp "<instante UTC do passo 1, AAAA-MM-DD HH:MM:SS +0000 UTC>" \
  -o json | jq -c '(if type == "array" then .[] else . end)
                   | {id, name, status, size, region, version, created_at}'
```

⚠️ `databases create` não aceita `--format`, e a saída padrão dele e o `-o json`
trazem a connection string com senha. Por isso o `jq` no fim do comando acima é
parte dele: sem o filtro, a senha vai para o terminal e para o log.

Enquanto o cluster nasce, deixe uma vigia que para em `online` ou em qualquer
estado fora do esperado, em vez de olhar o painel de minuto em minuto:

```bash
ID=<novo-uuid>
until S=$(doctl --context shopman-do-app-admin databases get $ID --format Status --no-header) \
      && [ "$S" = online ]; do
  case "$S" in forking|creating|restoring) sleep 20 ;; *) echo "parou em: $S"; break ;; esac
done; date -u +%FT%TZ
```

Pelo painel: cluster → **Actions** → **Restore from backup** → "Create a new
cluster from a backup" → escolher *latest transaction* ou *point in time* →
**Restore to New Cluster**. O nome padrão sai como
`originalname-aug-13-backup`.

⚠️ Se **Restore from backup** não aparecer: ou você abriu o menu de um nó
read-only em vez do primário, ou a conta bateu no limite de 10 clusters
([restore-from-backups](https://docs.digitalocean.com/products/databases/postgresql/how-to/restore-from-backups/)).

**Pelo `fork`, o plano do cluster de ensaio NÃO é escolha.** `doctl databases
fork` aceita só `--restore-from-cluster-id`, `--restore-from-timestamp` e
`--wait` (conferido no `--help` em 01/10/2026): não há `--size`, `--region` nem
`--num-nodes`, e o cluster novo **herda o plano da origem**. Para o alpha isso
não custa nada a mais, porque a origem (`shopman-staging-postgres`) já está no
menor plano, `db-s-1vcpu-1gb` (1 GiB / 1 vCPU, 22 conexões de backend,
[limits](https://docs.digitalocean.com/products/databases/postgresql/details/limits/)).
Ensaiar a partir do cluster de produção, se ele estiver em plano maior, custa o
plano maior pelo `fork`; o `databases create` acima é o caminho do `doctl` que
deixa pedir o menor. Se o painel oferecer escolha de plano na tela de restauração, use o
menor (NÃO VERIFICADO: em 01/10/2026 ninguém abriu essa tela).

### Passo 3 — conferir que o dado voltou

Pegue a connection string do cluster novo (painel → **Connection details**, ou
`doctl databases connection <novo-uuid>`) e refaça **as mesmas quatro consultas
do passo 1**. O que tem que bater:

- [ ] `count(*)` de `orderman_order` igual ao da origem (ou menor por exatamente
      os pedidos criados entre o instante do PITR e agora — e essa diferença
      tem que fazer sentido);
- [ ] o último pedido é o mesmo `ref`, com o mesmo `created_at`;
- [ ] `count(*)` de `django_migrations` igual, e as cinco últimas idênticas;
- [ ] o Django concorda que o schema está em dia:
      ```bash
      DJANGO_DEBUG=true \
      DATABASE_URL='<connection string do cluster novo>' make migrations-pending
      ```
      ⚠️ **Sem `DJANGO_DEBUG=true` ele não roda.** Com `DATABASE_URL` de um
      Postgres de verdade e sem DEBUG, o settings arma as travas de produção e
      cai em cascata, uma por vez: `DJANGO_SECRET_KEY`, depois
      `DJANGO_ALLOWED_HOSTS`, depois `DOORMAN['ACCESS_LINK_API_KEY']` (medido em
      01/10/2026). O alvo só lê o grafo de migração e a tabela
      `django_migrations`, então DEBUG ligado aqui não expõe nada. Dentro de uma
      worktree, acrescente o `PYTHONPATH` com a worktree e cada `packages/*`
      (o `.venv` da raiz aponta os pacotes para o checkout principal):
      ```bash
      PP="$PWD"; for d in "$PWD"/packages/*/; do PP="$PP:$d"; done
      PYTHONPATH="$PP" DJANGO_DEBUG=true \
      DATABASE_URL='<connection string do cluster novo>' make migrations-pending
      ```
      Deve dizer **0 migração(ões) pendente(s)**. Se disser mais que zero, o
      cluster restaurado é de antes de algum deploy — o que também é uma
      resposta válida do ensaio, desde que seja a que você pediu no timestamp.

**Conferência completa, em 2 minutos (como em 16/12/2026).** A connection
string vive só na variável do processo; nada abaixo a imprime. Os dois lados
são lidos pela porta direta `25060`, banco `shopman`, em transação só de
leitura:

```bash
uri() { doctl --context shopman-do-app-admin databases connection "$1" --format URI --no-header \
        | sed 's#/defaultdb?#/shopman?#'; }
ORIG=$(uri <uuid da origem>); COPY=$(uri <novo-uuid>)
export PGOPTIONS='-c default_transaction_read_only=on'
SQL="select table_name, (xpath('/row/c/text()', query_to_xml(format('select count(*) as c from public.%I',
     table_name), false, true, '')))[1]::text::bigint from information_schema.tables
     where table_schema='public' and table_type='BASE TABLE' order by 1"
psql "$COPY" -XAtF'|' -c "$SQL" > contagem-copia.txt
psql "$ORIG" -XAtF'|' -c "$SQL" > contagem-origem.txt
diff contagem-origem.txt contagem-copia.txt   # cada linha diferente precisa de explicação
```

Toda diferença tem de ser escrita **depois** do ponto da cópia: confira o
`max(created_at)` da tabela nos dois lados. E o Django, contra a cópia, com o
`PYTHONPATH` da worktree (como acima) e `DATABASE_URL="$COPY"`:

```bash
DATABASE_URL="$COPY" DJANGO_DEBUG=true .venv/bin/python manage.py showmigrations   # nenhum [ ]
DATABASE_URL="$COPY" DJANGO_DEBUG=true .venv/bin/python manage.py migrate --plan    # "No planned migration operations."
```

O `check --deploy` sem DEBUG pede valores de produção. Com valores descartáveis
gerados na hora (`DJANGO_SECRET_KEY`, `DOORMAN_ACCESS_LINK_API_KEY` por
`openssl rand`, `DJANGO_ALLOWED_HOSTS` e `AUTH_DEFAULT_DOMAIN` num domínio
`.test`; `localhost` é recusado pelo Doorman), ele roda até o fim e lê a `Shop`
do banco restaurado. Os `SHOPMAN_E…` que sobram são credenciais que só o spec
tem (Efí, Stripe, Redis, Focus, Maps, HMAC): o banco não entra neles. Para o
`check --deploy` com o env do dia D, use o [ensaio geral da
virada](ensaio-geral-da-virada.md) §5a.

Registre as saídas: é a evidência que fecha o item "Backup e restore testado
para PostgreSQL" de [security-readiness](security-readiness.md).

### Passo 4 — descartar o cluster de ensaio

**No mesmo dia.** A cobrança só para quando o cluster é destruído — "Billing
stops when you destroy the cluster"
([fork-clusters](https://docs.digitalocean.com/products/databases/postgresql/how-to/fork-clusters/)).

```bash
doctl databases delete <novo-uuid>
```

Pelo painel: cluster → Settings → **Destroy**.

⚠️ Confira o UUID **duas vezes** antes de apertar: destruir um cluster destrói
os backups dele junto (restore-from-backups). O nome do cluster de ensaio é
diferente de propósito (`shopman-restore-drill`) — não use nome parecido com o
do cluster vivo.

### Custo do ensaio

| Item | Valor | Fonte |
|---|---|---|
| Menor plano de Managed Postgres (1 GiB RAM / 1 vCPU, 10–30 GiB) | **US$ 0,02254/h · US$ 15,15/mês** | [pricing da DO](https://www.digitalocean.com/pricing/managed-databases) |
| Degrau seguinte (2 GiB / 1 vCPU) | US$ 0,04531/h · US$ 30,45/mês | mesma página |
| Tráfego de/para o banco | não conta na franquia de banda | [pricing (docs)](https://docs.digitalocean.com/products/databases/postgresql/details/pricing/) |

**Ensaio de 1 hora no menor plano ≈ US$ 0,03. De uma tarde inteira (4h) ≈ US$
0,09.** É pro-rata por hora, e a tela de criação mostra o custo mensal e a
prorata horária antes de confirmar (fork-clusters).

Duas ressalvas honestas:

- Pelo `doctl` o fork nasce **sempre no plano do cluster de origem** (não há
  `--size`), então o custo é o daquele plano. Em 29/09 e em 01/10/2026 o
  `shopman-staging-postgres` estava em `db-s-1vcpu-1gb`, o menor: o ensaio
  contra o alpha custa a primeira linha da tabela.
- A conversão hora↔mês acima é aritmética sobre os dois números da página de
  pricing (0,02254 × 672 h = 15,15), não uma frase da DO.

Isto atende a regra de custo da casa: **nenhum componente novo na DO sem provar
necessidade**. O cluster de ensaio é temporário por definição, custa centavos, e
o passo 4 é parte do procedimento — não uma boa intenção.

---

## Ensaio de 01/10/2026

Dois ensaios no mesmo dia. **Só o segundo aconteceu, e ele NÃO substitui o
primeiro.**

**Origem.** `shopman-staging-postgres` (id `dd2ca658-…`), PostgreSQL 16, `nyc3`,
`db-s-1vcpu-1gb`, banco `shopman` com 190 MB, oito ou mais backups diários
listados. Verdade da origem às **12:50:21 UTC** (passo 1):

| Consulta | Valor |
|---|---|
| `count(*)` de `orderman_order` | 4815 |
| último pedido | `PDV-260930-R62`, `created_at` 2026-09-30 21:42:31 UTC |
| `count(*)` de `django_migrations` | 306 |
| as cinco últimas | backstage `0080_recipe_rating` · shop `0085_motivos_de_recusa_aprovados` · craftsman `0016_step_advanced_label` · backstage `0079_operatorrecipefavorite` · craftsman `0015_steps_as_objects` |

### 1. Pelo fork via `doctl` (manhã de 01/10): 403, ver 1b

```
doctl --context shopman-do-app-admin databases fork shopman-restore-drill-20261001 \
  --restore-from-cluster-id dd2ca658-… \
  --restore-from-timestamp "2026-10-01 12:50:21 +0000 UTC"
→ 403 You are not authorized to perform this operation
  (request 7e4f8976-de04-4a99-9269-a12e5219ff44)
```

O contexto tem só `database:read` e `database:view_credentials`; falta
`database:create` (e `database:delete`, para descartar no passo 4). **Depende
do dono:** um token com os escopos do passo 0, ou o mesmo procedimento pelo
painel. Enquanto isso não acontecer, o item "restore ensaiado em destino
isolado" do [pré-flight](go-live-preflight.md) segue aberto: o que se provou
abaixo é que o **dado** é legível e restaurável, não que **nós sabemos
restaurar o cluster** (PITR, host novo, reapontar o app).

### 1b. Pelo fork, no painel (01/10/2026, fim da tarde): FEITO, bate com a origem

Decisão do dono (02/10): sem token temporário; o fork é dele, no painel, em três cliques
(`shopman-staging-postgres` → Actions → Restore from backup → Restore to New Cluster). Antes, a
sessão guardou o spec vivo (`doctl apps spec get`, 965 linhas, sha256 `2c601563…`, fora do
repositório).

| Etapa | Valor |
|---|---|
| Cluster novo | `shopman-staging-postgres-oct-1-backup` (`8d343ef5-…`), pg 16, `nyc3`, `db-s-1vcpu-1gb` (herdou o plano) |
| Criado | 2026-10-01 19:28:28 UTC; o dono contou de ~16h28 a ~16h35 (Brasília): **cerca de 7 min** até `online` |
| Ponto da cópia | o mais recente; anterior a 19:29:17 UTC (ver a conversa 114 abaixo) |

Conferência por leitura, a origem com `PGOPTIONS='-c default_transaction_read_only=on'` e pela
porta direta `25060`, às 19:37 UTC:

- **191 tabelas** em `public` nos dois lados; **186 com a mesma contagem**.
- `orderman_order`: 4817 nos dois; último `PDV-261001-N83`, mesmo `created_at`.
- `django_migrations`: 306 nos dois, as mesmas três últimas
  (backstage `0080_recipe_rating` · shop `0085_motivos_de_recusa_aprovados` · craftsman `0016_step_advanced_label`).
- `make migrations-pending` contra o restaurado (`DJANGO_DEBUG=true` e `PYTHONPATH` da worktree):
  `0 migração(ões) pendente(s), 0 com operação destrutiva`.
- As 5 tabelas diferentes são todas de conversa (`shop_conversation` 78 × 79,
  `shop_conversationbinding` 78 × 79, `shop_conversationmessage` 376 × 378,
  `storefront_messageintentsample` 148 × 150, `…_intents` 48 × 49), e o **restaurado tem a mais**.
  É a conversa 114 (de 24/09 19:29): as duas mensagens dela eram observação passiva com
  `retention_until` 2026-10-01 19:29:17 e 19:33:05 UTC, e a rotina de retenção as apagou da
  origem depois do ponto da cópia. A origem andou; o restaurado não perdeu nada.

**NÃO verificado:** reapontar o app para o cluster restaurado (não faz parte do ensaio); o tempo
exato pelo relógio da DO (só o `Created At` e a conta do dono).

**Descarte:** feito pelo dono no painel no mesmo dia; `doctl databases list` depois mostrou só
`shopman-staging-cache` e `shopman-staging-postgres`.

### 2. Lógico (complemento): FEITO, bate com a origem

1. `pg_dump -Fc --no-owner --no-acl` pela conexão **direta** (porta `25060`,
   banco `shopman`). **Nunca pelo pool** (`25061`): o PgBouncer em modo
   transaction herda o `search_path=''` do `pg_dump` e derruba o
   `directive-worker` (ver o CLAUDE.md da raiz). 104 s, dump de 7,1 MB.
2. `pg_restore -j4` num PostgreSQL 16 local descartável: 23 s, zero erro.
3. As quatro consultas do passo 1 contra o restaurado: **as quatro batem** com
   a tabela acima (o `created_at` só muda de fuso na exibição).
4. `make migrations-pending` contra o restaurado (com `DJANGO_DEBUG=true` e o
   `PYTHONPATH` da worktree, como no passo 3):
   `0 migração(ões) pendente(s), 0 com operação destrutiva`.
5. Banco local e arquivo de dump apagados em seguida.

Tempo total: cerca de 2,5 min. Custo na DO: zero (nenhum recurso criado).

### O que doeu, e já está corrigido acima

- `make migrations-pending` com `DATABASE_URL` de um Postgres real caiu em
  cascata nas travas de produção do settings (`DJANGO_SECRET_KEY`, depois
  `DJANGO_ALLOWED_HOSTS`, depois `DOORMAN['ACCESS_LINK_API_KEY']`). Passou com
  `DJANGO_DEBUG=true`; dentro de worktree, também com `PYTHONPATH`. Seções 2.1
  e passo 3 trazem o comando que funciona.
- O runbook mandava "dimensionar o cluster de ensaio no menor plano" como se
  fosse escolha: pelo `doctl` não é (sem `--size`), o fork herda o plano da
  origem. Passo 2 e "Custo do ensaio" corrigidos.
- Os contextos `shopman-spec-update` e `shopman-alpha-deploy` citados acima não
  existem mais; o único é `shopman-do-app-admin` (nota de 01/10 na seção 1).

---

## Ensaio de 16/12/2026

Item do quadro de aptidão do go-live: "Backup só dentro da DigitalOcean (7 dias,
mesma conta); reapontar para banco restaurado nunca ensaiado". Este ensaio
fecha a metade **restaurar e conferir**, com tempo medido. A metade
**reapontar o app** continua no [cutover §0b](go-live-cutover.md#0b-ensaio-de-reapontar-o-app-para-o-banco-restaurado),
mão do dono. Autorização do dono: cópia temporária do tamanho atual, apagada no
fim.

**Origem.** `shopman-staging-postgres` (`dd2ca658-…`), pg 16, `nyc3`,
`db-s-1vcpu-1gb`, 1 nó, 10240 MiB, sem fontes confiáveis declaradas. Oito
backups diários (09/12 a 16/12); o mais recente, 2026-12-16 00:13:19 UTC,
0,32 GB.

### Linha do tempo (UTC)

| Hora | O quê |
|---|---|
| 21:40:20 | `doctl databases create … --restore-from-cluster-name` com `shopman-do-app-admin`: **403** (sem `database:create`). Nada criado, conferido na listagem. |
| 22:03:53 | Cópia criada **pelo painel**, Restore from backup, *Latest Transaction*: `shopman-restore-drill-20261216` (`71f35cf7-…`), mesmo plano, região e versão. Início da cobrança. |
| 22:04:38 | Primeira leitura da vigia: `forking` |
| 22:09:29 | `online` (leitura anterior, 22:09:09, ainda `forking`). **RTO até `online`: 5 min 36 s** (vigia de 20 s em 20 s; o valor real fica entre 5 min 16 s e 5 min 36 s). |
| 22:09:42 a 22:09:47 | Contagem de todas as tabelas nos dois lados (5 s) |
| 22:10:11 a 22:10:36 | `showmigrations`, `migrate --plan`, `check --deploy` e a projection, contra a cópia |
| 22:11:37 | Conferência encerrada. **RTO até dado conferido: 7 min 44 s.** |
| 22:12:16 a 22:12:30 | Cópia apagada pelo painel. Às 22:12:30 a listagem do `doctl` já não a mostrava; a vigia daqui confirmou às 22:12:46 (sobraram `shopman-staging-cache` e `shopman-staging-postgres`). |

**Custo.** Vida da cópia: cerca de 8,5 min (0,14 h). Ao preço de US$ 0,02254/h
do menor plano, **US$ 0,003**. Se a DO cobrar a hora cheia, US$ 0,023. Nos dois
casos, menos de 3 centavos.

### O que bateu

- **243 tabelas** em `public` nos dois lados; **241 com a mesma contagem**.
- As tabelas principais, iguais: `orderman_order` 4885, `orderman_orderitem` 9742,
  `orderman_session` 41, `stockman_quant` 505, `stockman_move` 1098,
  `stockman_hold` 95, `cashman_entry` 49, `cashman_shift` 2, `guestman_customer`
  45, `payman_paymentintent` 3252, `payman_paymenttransaction` 3239.
- Último pedido igual nos dois: `IFOOD-261212-6868`, `created_at` 2026-12-12
  17:11:09 UTC. Nenhum pedido em 16/12 nos dois lados.
- `django_migrations`: 435 nos dois, as cinco últimas idênticas (backstage
  `0107_fantasma_alpha_run` · shop `0155_alter_campaign_trigger` · backstage
  `0106_operatoralert_technical_detail` · shop `0154_k4_historia_regras` ·
  backstage `0105_k4_historia_regras`).
- As duas tabelas diferentes têm a origem com **uma linha a mais**, e as duas
  linhas são posteriores ao ponto da cópia: `shop_aiinvocation` (5065 × 5064;
  a linha extra é das 22:05:50, a mais nova da cópia é das 22:02:18) e
  `django_session` (2097 × 2096; a sessão extra foi criada às 22:07:21). A
  cópia não perdeu nada que existisse às 22:03:53.
- Django contra a cópia, código do `main` `8d8bf0701`: `showmigrations` com
  362 `[X]` e nenhum `[ ]`; `migrate --plan` diz `No planned migration
  operations.`
- `check --deploy` sem DEBUG, com valores descartáveis: roda até o fim e lê a
  `Shop` da cópia (o `SHOPMAN_W003` sai do `Shop.defaults` restaurado). Os
  `SHOPMAN_E…` são todos de credencial ausente nesta máquina (E004, E006, E009,
  E022, E023, E025, E026) e `django_ratelimit.E003` (sem Redis); nenhum é de
  banco ou de migração.
- Projection do Histórico de pedidos (`build_order_history`), lida na cópia e
  na origem para 12/12, o último dia com pedido: "1 pedido em 12/12",
  `IFOOD-261212-6868`, o mesmo sha256 da projection inteira nos dois lados.
  Para hoje, "Nenhum pedido fechado hoje" na cópia, como na origem.
- **O pool veio junto.** A cópia nasceu com `shopman-staging-pool` (banco
  `shopman`, modo transaction, tamanho 5), igual ao da origem. O passo 3 do
  [cutover §0b](go-live-cutover.md#0b-ensaio-de-reapontar-o-app-para-o-banco-restaurado)
  vira conferir, não criar.

### O que deu errado

- **O token não cria cluster.** O `shopman-do-app-admin` segue só com leitura e
  credenciais: `databases create` (como o `fork` em 01/10) volta 403. A cópia
  saiu pelo painel, pela mão de quem tem o login; o resto foi pelo `doctl`.
  Para um agente fazer tudo sozinho, falta um token com o passo 0.
- `databases create` não aceita `--format`, e a saída dele traz a senha (passo 2
  agora avisa).
- `check --deploy` sem DEBUG recusa `AUTH_DEFAULT_DOMAIN` com `localhost`; um
  domínio `.test` passa (passo 3 agora diz).

**NÃO verificado:** reapontar o app vivo para a cópia (§0b do cutover, mão do
dono) e, portanto, `/ready/`, PDV e `directive-worker` contra um cluster
restaurado. O valor cobrado de fato: só aparece na fatura.

Evidência bruta, sem credencial: `.chefe-trabalho/pdv-1512/l35/` fora do
repositório (listagens, vigia, contagens dos dois lados, saídas do Django).

---

## Ensaio de 21/12/2026: reapontar o app, FALHOU

Primeira vez que o [cutover §0b](go-live-cutover.md#0b-ensaio-de-reapontar-o-app-para-o-banco-restaurado)
rodou inteiro no app vivo. **Resultado: o app nunca falou com a cópia.** Trocar
o `cluster_name` no spec deixa o deployment `ACTIVE`, mas o `DATABASE_URL`
continua apontando para o cluster original. O §0b, como estava escrito, não
reaponta nada. Autorização do dono (21/12): "Se for seguro, pode fazer." A
cópia foi criada e apagada pelo painel com o login dele. O token
`shopman-do-app-admin` dá 403 em `databases create`, em `databases delete` e
em `apps console`.

**Antes.** O movimento real do alpha foi medido só por leitura, pela `25060`:
nenhum pedido em 9 dias (o último é `IFOOD-261212-6868`), nenhuma conversa
desde 19/12. Só havia escrita de máquina (log de IA e reagendamento de
diretiva). A fila estava vazia, e uma vigia de 30 s a acompanhou: ficou vazia
a janela inteira. Spec vivo guardado em JSON (0600, fora do repositório),
deployment `ACTIVE` `7f20a0f3`, `make deploy-spec-drift` `[OK]`.

### Linha do tempo (UTC)

| Hora | O quê |
|---|---|
| 12:23:43 | Restore from backup, *Latest Transaction*, pelo painel: `shopman-restore-drill-20261221` (`c99a88ac-…`), criada às 12:23:52 |
| 12:29:34 | `online` (leitura anterior, 12:29:13, ainda `forking`): **5 min 42 s** desde a criação |
| 12:29:41 a 12:29:50 | Conferência pela `25060`. O pool `shopman-staging-pool` veio junto e não há fontes confiáveis. 243 tabelas, 242 com a mesma contagem; a única diferença é 1 linha de `shop_aiinvocation` escrita na origem depois do ponto da cópia. Pedidos 4885, último pedido e `django_migrations` (435, as cinco últimas) iguais |
| 12:30:07 | `apps propose` do spec da ida aceito. Diferença única: `databases/0/cluster_name` |
| 12:30:17 | `apps update`: deployment `416fe823` |
| 12:33:39 | `416fe823` `ACTIVE` (3 min 22 s) |
| 12:33:53 a 12:33:56 | Valkey: `FLUSHDB` no db 0 pelo `redis-cli`, com a credencial lida pelo `doctl` sem imprimir (377 chaves). O console dá 403 |
| 12:33:58 a 12:37:26 | `/health/ready/` e `/ready/` em 503 (a borda mostra 504), `queue` `worker_missing` |
| 12:34:22 a 12:35:38 | Prova: **zero** sessão do app na cópia e **3** na origem, ativas até 12:35:34. A diretiva `production.late_check` #27881 foi processada **na origem** às 12:34:53, depois do `ACTIVE`. Na cópia, nada se mexeu: o contador de escrita está em zero desde o nascimento dela. Regra de parada: volta |
| 12:35:56 | `apps propose` e `apps update` com o spec original: deployment `6b796e5c` |
| 12:37:31 | `/ready/` 200 de novo (o `maintenance_worker` gravou o batimento) |
| 12:40:31 | `6b796e5c` `ACTIVE` (4 min 35 s). Spec vivo com o mesmo sha256 do guardado, `make deploy-spec-drift` `[OK]`, `/ready/` 200, firewall da origem vazio como antes |
| 12:43:04 a 12:43:09 | Cópia apagada pelo painel. Nome e UUID conferidos no painel e no `doctl`; a listagem volta a ter só `shopman-staging-cache` e `shopman-staging-postgres` |

**Indisponibilidade.** Vigia de `/health/ready/` a cada 5 s, de 12:22:54 a
12:43:09: 39 leituras com 503 (504 na borda), de 12:33:58 a 12:37:26, cerca de
**3,5 min**. A causa foi a limpeza do Valkey, não o banco. `/health/live/` e a
loja responderam durante a janela. Na janela de dado não houve perda: o app
nunca saiu da origem, e a cópia não recebeu nenhuma escrita.

**Custo.** A cópia viveu cerca de 19 min (0,32 h). Pela tarifa de US$ 0,02254/h do menor plano, US$ 0,007.

### Por que o app não mudou de banco (provado só por leitura)

- O app acha o banco por uma única variável de app, `DATABASE_URL =
  ${postgres.shopman-staging-pool.DATABASE_URL}` (escopo `RUN_TIME`).
  Nenhum componente a sobrescreve.
- Com o `cluster_name` trocado, o deployment `416fe823` passou por `build`
  e `deploy` com `SUCCESS` e ficou `ACTIVE`. Mesmo assim os contêineres de
  `web-operator`, `directive-worker` e `maintenance-worker` são os de 20/12
  16:07: os logs de execução começam em "Worker iniciado" e "Starting server"
  daquele horário. Nenhum reinício aconteceu, nem na ida nem na volta.
- O job `release` da ida rodou de verdade, num contêiner novo (12:31 a
  12:33, `No migrations to apply`, `setup_commercial_groups: OK`). Mas na cópia
  `django_content_type` e `auth_permission` têm só a varredura da contagem
  desta conferência: o `post_migrate` do `migrate` não as leu ali. O `release`
  também falou com a origem.
- Conclusão: a referência `${postgres.<pool>.DATABASE_URL}` continuou
  resolvendo para o pool do cluster original. Com o valor resolvido igual, o
  App Platform não tinha por que reiniciar os componentes. O passo certo está
  no §0b do cutover, marcado **NÃO ENSAIADO**.

### O que mais se aprendeu

- **Limpar o Valkey derruba o `/ready/`.** O batimento dos workers
  (`shopman:worker_heartbeat:*`) mora no cache. Sem a chave, o check `queue`
  dá `worker_missing` até o `maintenance_worker` completar o próximo ciclo
  (`--interval` padrão de 300 s). Depois do ensaio, o `maintenance_worker`
  passou a regravar o batimento a cada passo rápido, de 30 s (DEV-2026-1468,
  #5587), e o §0b espera 60 s antes de aplicar a regra de parada. O `/ready/`
  não foi afrouxado.
- `ACTIVE` não prova que o app trocou de banco. A prova é ver sessões do usuário
  `shopman` no `pg_stat_activity` do cluster novo e diretivas avançando nele.
  Essa leitura entrou no passo 6 do §0b.
- O agente não consegue limpar o cache pelo console (403). O `FLUSHDB` pelo
  `redis-cli` tem o mesmo efeito do `cache.clear()`.
- O `golive_ensaio.py reapontar` passou a gerar a ida do passo 4 corrigido
  (banco renomeado e `DATABASE_URL` com a referência nova) e a volta
  (DEV-2026-1469). O roteiro do 2º ensaio, com o que o dono faz no painel e o
  tempo estimado, está no §0b do cutover, ainda **NÃO ENSAIADO**.

**NÃO verificado:** reapontar de fato (o passo corrigido), PDV e
`directive-worker` contra um cluster restaurado, e se o App Platform mexe no
firewall do cluster ao anexar um cluster novo. Evidência bruta, sem
credencial: `.chefe-trabalho/pdv-1512/l144/` fora do repositório (julgamento
de segurança, vigias, contagens, logs, propose).

---

## 4. Quem faz o quê

### Um agente consegue fazer sozinho

- Ler o plano de migração de um banco cuja `DATABASE_URL` lhe foi dada
  (`make migrations-pending`, `make migrations-plan`) — é leitura.
- Classificar a mudança do deploy (aditiva / destrutiva / data migration).
- Escrever e testar a trava, o comando e este procedimento.
- Rodar as consultas de conferência do passo 3 e relatar as saídas.

### Exige a palavra ou a credencial do dono

| O quê | Por quê |
|---|---|
| **Gerar o token com escopo de database** | Credencial dele; o único contexto desta máquina (`shopman-do-app-admin`) lê backups e credenciais, mas dá 403 no `fork` (sem `database:create`/`database:delete`, medido em 01/10/2026). |
| **Aplicar o spec** (`doctl apps update`) para a trava sair do papel | Muda o ambiente vivo. ⚠️ Use `apps spec get` **com escopo de banco** como base e preserve os `EV[…]`: um spec reenviado sem os valores atuais [quebra o deploy inteiro](conferir-spec-digitalocean.md). |
| **Declarar `SHOPMAN_MIGRATION_BACKUP_REF`** antes de um deploy destrutivo | É a declaração de que o ponto de restauração foi anotado — é a palavra dele, não um default. |
| **Declarar `SHOPMAN_GO_LIVE=true`** no cutover | Arma a política do ADR-015 no ambiente. Item do [go-live-cutover](go-live-cutover.md) §6. |
| **Criar o cluster de ensaio** (`fork`) e **destruí-lo** | Cria e apaga recurso pago na conta dele. Custo na tabela acima. |
| **Reapontar o app para um cluster restaurado** | É a virada de chave de um incidente: muda o banco de produção. |
| **Destruir qualquer cluster que não seja o de ensaio** | Destrói os backups junto. Irreversível. |

---

## 5. Evidência mínima

Para o ensaio: data, cluster de origem, timestamp do PITR pedido, nome e UUID do
cluster criado, as quatro conferências do passo 3 com as saídas reais, a saída
de `make migrations-pending` contra o cluster restaurado, o horário do
`doctl databases delete` e o custo cobrado.

Para um deploy com migração destrutiva: a saída de `make migrations-pending`
antes do deploy, o valor de `SHOPMAN_MIGRATION_BACKUP_REF`, o trecho do log do
job `release` com o relato do `migration_safety`, e as contagens de referência
de antes e de depois.

---

## Referências

- [ADR-015 — backward-compat e migrations pós-produção](../decisions/adr-015-backward-compat-policy-post-prod.md)
- [production-upgrades.md](../guides/production-upgrades.md) — expand-contract, rollback por tipo de mudança
- [rollback-de-deploy.md](rollback-de-deploy.md) — o que fazer quando o deploy quebrou
- [go-live-cutover.md](go-live-cutover.md) — a virada de chave
- [backup-and-restore.md](../guides/backup-and-restore.md) — o cofre de dados curados (a outra camada)
- [conferir-spec-digitalocean.md](conferir-spec-digitalocean.md) — antes de `doctl apps update`
- [`shopman/shop/migration_safety.py`](../../shopman/shop/migration_safety.py) · [`migration_safety` (comando)](../../shopman/shop/management/commands/migration_safety.py) · [testes](../../shopman/shop/tests/test_migration_safety.py)
