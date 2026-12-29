# Go-live — sequência de cutover

> Procedimento do dia D. Não executar sem a
> [matriz canônica](../plans/GO-LIVE-READINESS-PLAN.md) fechada e uma autorização
> GO contextual do incident commander/owner. Este runbook nunca concede essa
> autorização por si só.

## 0. Regra de parada

Parar antes de qualquer mutação quando:

- houver `PENDENTE`, `BLOQUEADO` ou `DESCONHECIDO` aplicável na matriz;
- SHA, manifesto, deployment ou ambiente não coincidirem;
- backup/restore ou rollback não estiverem comprovados;
- o **ensaio do Pix real** do [pré-flight §4](go-live-preflight.md#4-integrações-externas)
  não estiver feito (Pix em `payment_efi` com `EFI_SANDBOX=true` e
  `SHOPMAN_EXPOSE_MOCK_CAPTURE=false`, o que fecha o botão público de simular
  pagamento; D-006) ou o `EFI_WEBHOOK_TOKEN` não tiver sido rotacionado (D22).
  Efí, Stripe e Focus são as últimas chaves a ligar, não as últimas a ensaiar;
- faltar autorização específica para pagamento, estorno, emissão/cancelamento
  fiscal, envio, corrida, credencial/2FA/DNS ou tráfego comercial.

## 0a. Sequência do dia D (painel de go-live, 10/10/2026)

A loja vira produção **no próprio app vivo `shopman-nelson`, no mesmo banco**
(D-029): sem app novo, sem banco novo, sem DNS. **Sem data fixa** (D-030): a
sequência abaixo só começa quando a matriz fechar. As seções 1 a 6 detalham cada
passo; aqui está a ordem.

**O PDV abre primeiro (decisão do dono, 17/12/2026).** No dia D só o balcão vende: loja online, iFood e
WhatsApp seguem fechados no Gestor, e cada um abre depois, por decisão própria. A loja pode abrir só com
Pix se o Stripe atrasar. O cartão da maquininha não passa pelo Stripe.

O que isso muda no roteiro (lido contra o `main` e o spec vivo em 26/12/2026):

- **iFood se fecha no Portal do iFood, não no Gestor.** Com `IFOOD_MERCHANT_SYNC=0` o toggle do Gestor não
  chega ao iFood, e a ingestão não consulta o toggle: loja aberta no Portal continua mandando pedido real
  para a fila, com o canal desligado aqui.
- **Loja online e WhatsApp se fecham no Gestor, nunca pelo campo "ativo" do canal no Admin.** O release de
  todo deploy roda `bootstrap_whatsapp_channel`, que marca o canal WhatsApp como ativo. O desligamento feito
  no Gestor fica gravado com quem e por quê e continua valendo; o feito no Admin se perde no deploy seguinte.
- **`IFOOD_MERCHANT_SYNC` fica em `0`** até o dia em que o iFood abrir: ligá-la grava o horário da casa na
  loja real do iFood, e o módulo Merchant ainda não foi liberado (#2328).
- **Stripe sem chave live:** `SHOPMAN_CARD_ADAPTER=disabled` na mesma gravação
  ([Abrir sem o Stripe](go-live-delta-do-spec.md#abrir-sem-o-stripe-cartão-online-e-link-desligados)). Deixar
  a `sk_test_` com `SHOPMAN_ENVIRONMENT=production` reprova o deploy (E022).

| Quando | Passo | Quem |
|---|---|---|
| Uma semana antes | **Ensaio geral** no vivo, sem ligar dinheiro: o roteiro de QA física inteiro (cliente, balcão, cozinha, gerente), inclusive desligar a rede do balcão e provar que o PDV **para de cobrar** (a chave "Venda sem conexão" fica desligada no go-live, decisão do dono 03/11); **e o ensaio de reapontar o app para um banco restaurado** (§0b). A parte técnica, fora do vivo (cópia do banco pela `25060`, app local com o spec do dia D, delta, E026/E027, gates e a volta), é o [ensaio geral da virada](ensaio-geral-da-virada.md). Congelar o escopo. | Pablo + equipe; agente prepara os roteiros |
| Véspera | Export curado (cofre de dados, `export_backup`); conferir o backup do dia (`doctl databases backups`); inventário físico de abertura; comunicar a equipe. **Na Focus, em produção,** conferir a [série e o próximo número da NFC-e](ativar-focus-nfe.md#série-e-numeração-antes-da-primeira-nota-de-produção). **Religar a troca do PIN temporário:** Admin, Loja, Operação, seção "PIN da equipe", "Exigir a troca do PIN temporário" ligada (desligada no alpha em 21/12/2026 para os testes do dono, [#5592](https://github.com/nelsonboulangerie/django-shopman/issues/5592)); quem ainda tem PIN temporário escolhe o próprio no primeiro destrave. **Depois de fechar a loja, passar o app às tags `-prod`** (§0c): daí em diante, merge no `main` não publica mais. | Pablo + equipe |
| Dia D · abrir a janela | Nomear quem comanda, quem executa e quem observa. Congelar merges. Anotar o SHA, o deployment atual e o **instante UTC do ponto de restauração**. Guardar o spec vivo fora do repositório (`~/Dev/golive-spec/antes.yaml`, pasta só do dono, ver [delta do spec](go-live-delta-do-spec.md)), rodar `make production-readiness target=1 context=shopman-do-app-admin` e guardar a saída (o "antes"). | Incident commander |
| Dia D · fechar antes de apagar | Nada pode escrever no banco enquanto o sintético sai. (1) Fechar os canais no Gestor, aba Canais, toggle "Ativo" desligado **sem prazo**: loja online, iFood e WhatsApp (o concierge deixa de oferecer pedido), **e fechar a loja também no Portal do iFood**, porque com `IFOOD_MERCHANT_SYNC=0` o toggle não chega lá; o PDV não tem toggle, o caixa fica fechado. (2) Esperar a fila esvaziar: `/health/ready/` com `queue` `ok` e `ready backlog` zero (`DJANGO_DEBUG=true DATABASE_URL='<conexão direta 25060>' make diagnose-worker`). (3) **Nenhuma gravação no painel aqui.** O Pix já está em `payment_efi` com `EFI_SANDBOX=true` e o botão de simular pagamento já saiu (`scripts/golive_spec_delta.py --etapa ensaio-pix` sai sem pendência em 26/12). Os três workers ficam de pé: `instance_count: 0` não os para, a DigitalOcean devolve `1` (medido em 26/12 com `apps propose`, sem aplicar). Com a fila vazia e os canais fechados, o `lock_timeout` de 15 s do purge aborta e desfaz se algo segurar tabela; saiu "Nada foi gravado", rode de novo. (4) Conferir no `doctl apps logs` que o `directive-worker` está sem trabalho e que o `ifood-poll-worker` não trouxe pedido novo. | Pablo (painel e Gestor); agente confere |
| Dia D · dados | Apagar o sintético com `purge_synthetic_data --apply --confirm-database shopman` e carregar os dados reais pelo plano ensaiado (catálogo consolidado, preço, fiscal, fichas, insumos, operadores, inventário de abertura), conferindo as contagens contra o ensaio ([comando](../reference/commands.md#purge_synthetic_data)). **O ensaio (sem `--apply`) nunca roda no vivo**: ele executa os `DELETE` de verdade e só desfaz no fim, segurando os locks das tabelas durante toda a transação. O ensaio roda numa **cópia** do banco (dump pela porta direta, restaurado num Postgres de ensaio, [ensaio geral §1 e §2](ensaio-geral-da-virada.md#1-guardar-o-spec-e-copiar-o-banco-pela-porta-direta)), na véspera, com `time` na frente para medir a duração; o de 13/10, numa cópia do alpha, apagou 47.693 linhas em 79 tabelas e conferiu 84 tabelas de cadastro, sem medir o tempo; o de 25/12 apagou 197.389 linhas, com a segunda rodada em 0 e nenhuma tabela de cadastro mudada; o de 17/12 mediu cada etapa (purga 4,8 s local, dump 2 min 15 s) e lista o que falta do dado real e quem fornece ([ensaio geral §9](ensaio-geral-da-virada.md#9-purga-e-carga-do-dia-1-na-cópia-medido-17122026-refeito-25122026)). Depois da purga, desligar no Gestor os canais `google-shopping` e `meta-catalog` e no Admin os cupons, que ela mantém ativos (decisão do dono de 14/10: o Dia 1 abre sem eles). **De onde roda o `--apply`:** desta máquina, numa worktree no SHA do deployment `ACTIVE`, com `DATABASE_URL` apontando para a **conexão direta** do cluster (porta `25060`, banco `shopman`), nunca para o pool PgBouncer (`25061`, `shopman-staging-pool`): o pool em modo transaction já quebrou o `directive-worker` três vezes depois de uma cópia (CLAUDE.md). Roda antes do `SHOPMAN_ENVIRONMENT=production` e do `SHOPMAN_GO_LIVE`, que fazem o `--apply` recusar. | Agente executa com a palavra do Pablo no momento; Pablo confere |
| Dia D · chaves | **Antes:** repetir a conferência da [série e do próximo número da NFC-e](ativar-focus-nfe.md#série-e-numeração-antes-da-primeira-nota-de-produção); sem ela, não gravar. Pablo cola no painel, numa gravação só, o [delta do spec](go-live-delta-do-spec.md) (`scripts/golive_spec_delta.py` imprime o que falta): `SHOPMAN_ENVIRONMENT=production`, `EFI_SANDBOX=false` com as três credenciais de produção da Efí e um `EFI_WEBHOOK_TOKEN` novo, sai `SHOPMAN_ALLOW_MOCK_PAYMENT_ADAPTERS`, `SHOPMAN_CARD_ADAPTER=disabled` **ou** Stripe live (chave publicável `pk_live_` e segredos live), `FOCUS_NFE_ENVIRONMENT=producao` com o token de produção, `SHOPMAN_ADMIN_REQUIRE_2FA=true` (com o autenticador de quem comanda a virada; quem não tem perde só o Admin, não o PDV), `SHOPMAN_GO_LIVE=true`. Os checks de deploy recusam virada pela metade. `IFOOD_MERCHANT_SYNC` **não** entra, e o quinto resolver (`intermediated_sale`) pode esperar: os dois são do dia em que o iFood abrir, e o script lembra. Nunca `apps update` de arquivo (D-009). | Pablo |
| Dia D · deploy | Esperar `ACTIVE`; conferir `/ready/`, loja, PDV, cozinha, Gestor e Admin. **Antes de qualquer Pix, ler o log do `release`:** tem de dizer "Efí (produção): webhook do Pix cadastrado" ou "já cadastrado". É a primeira prova da credencial e do certificado de produção, e a falha dela **não** derruba o deploy (`efi_webhook --soft`). Sem essa linha, não vender Pix. `make production-readiness target=1 context=shopman-do-app-admin baseline="$HOME/Dev/golive-spec/antes.yaml"` tem de sair **verde** (o "depois"; o `baseline` prova que os segredos de produção foram colados). O gate cobra só o PDV; o que espera o iFood sai em `target.closed_channels`, sem reprovar, e volta a ser cobrado com `canais=pdv,ifood` no dia em que ele abrir. A tag `go-live-v1` **ainda não**: ela só nasce depois do GO. | Executor + observador |
| Dia D · canário de um | **No balcão:** a [Folha 6](qa-fisica-e-canario.md#folha-6--canário-de-um-dia-d), Canário 3. Abrir o caixa e vender uma unidade em cada forma (dinheiro, Pix, crédito e débito na maquininha); a NFC-e sai de verdade, e Pablo cancela uma venda no próprio PDV, em até 5 min (depois disso ele recusa), e confere a devolução. Conferir na Efí e na Focus (§4). Loja online, iFood e WhatsApp seguem fechados. O canário da loja (compra com Pix e, se o Stripe estiver ligado, com cartão, e um estorno) é o do dia em que ela abrir. | Pablo |
| Dia D · decisão | **GO limitado** (o PDV vende; os outros canais seguem fechados) ou **NO-GO** (rollback abaixo). Observar o primeiro dia antes de expandir canais (§5). | Incident commander |
| Dia D · depois do GO | Só com o GO assinado: criar e empurrar a tag `go-live-v1` no SHA do deployment `ACTIVE` (`git tag -a go-live-v1 <sha> -m "GO de <data>"` e `git push origin go-live-v1`). A tag arma a política de migrações da ADR-015 (expand-contract, aliases com prazo); o `SHOPMAN_GO_LIVE=true` das chaves já endureceu a trava `migration_safety` no ambiente. Atualizar a linha da tag na [matriz](../plans/GO-LIVE-READINESS-PLAN.md). | Incident commander |

**Rollback.** Código: com o app nas tags `-prod` (§0c), promover o Release ID anterior
([rollback-de-deploy.md §3](rollback-de-deploy.md#3-rollback-de-código)); antes disso, refazer o deployment anterior. Chaves: voltar os valores
anotados na abertura (inclusive `SHOPMAN_GO_LIVE`, que sai). Dado: restaurar o
ponto UTC anotado num cluster novo e reapontar o app pelo §0b, **com o Valkey
limpo e o spec versionado atualizado** (passos 4 e 5 do §0b). O passo 4
corrigido ainda **não foi ensaiado**: o de 21/12, só com o `cluster_name`, não
reapontou. Canais: seguem fechados até nova decisão. A trava
`migration_safety` já roda antes do `migrate` em todo deploy e, com
`SHOPMAN_GO_LIVE` ou a tag, recusa migração destrutiva sem ponto de restauração
anotado.

**A tag num NO-GO.** A tag `go-live-v1` não nasce: ela só existe depois do GO.
Se alguém a criou antes da decisão, apague-a no mesmo turno, local e remota
(`git tag -d go-live-v1` e `git push origin :refs/tags/go-live-v1`), com a
palavra do incident commander, e confira que `git ls-remote --tags origin
go-live-v1` sai vazio: com a tag de pé a ADR-015 fica ativa sem a loja ter
virado, e o gate `make canonical-docs` passa a exigir a matriz dizendo
"presente". Um NO-GO depois do GO (rollback de uma loja já aberta) não apaga a
tag: a política de produção continua valendo enquanto houver dado real.

## 0b. Ensaio de reapontar o app para o banco restaurado

É o **único passo do rollback de dado que nunca funcionou**: o restore foi provado em
01/10 e em 16/12 ([backup-e-restore.md](backup-e-restore.md)), e o ensaio de
21/12 rodou este roteiro inteiro no app vivo, mas **o app nunca falou com a
cópia** ([ensaio de 21/12](backup-e-restore.md#ensaio-de-21122026-reapontar-o-app-falhou)).
Ensaia-se junto do ensaio geral,
antes do dia D, enquanto o dado ainda é sintético. Muda o banco do app vivo,
então é **palavra e mão do dono** (tabela "Quem faz o quê" do backup-e-restore);
o agente prepara o spec e confere.

Como o app acha o banco hoje (spec vivo, 21/12): o componente `postgres` do
bloco `databases` aponta para o cluster `shopman-staging-postgres`, e
`DATABASE_URL` (variável de app, escopo `RUN_TIME`, nenhum componente a
sobrescreve) vale `${postgres.shopman-staging-pool.DATABASE_URL}`, o pool
PgBouncer daquele cluster. **Trocar só o `cluster_name` não reaponta:** em
21/12 o deployment ficou `ACTIVE`, os contêineres de 20/12 seguiram rodando e
o app, o `release` inclusive, continuou na origem.

1. **Antes.** Congelar merges. Guardar o spec vivo (`doctl --context
   shopman-do-app-admin apps spec get <app>`, fora do repositório, com sha256) e
   rodar `make deploy-spec-drift context=shopman-do-app-admin` (tem de sair
   `[OK]`). Anotar as contagens de referência do passo 3 do backup-e-restore
   (pedidos, último pedido, `django_migrations`).
2. **Restaurar.** Pelo painel, `shopman-staging-postgres` → Restore from backup →
   Restore to New Cluster (D-021), no ponto mais recente. Esperar `online`
   (cerca de 7 min em 01/10; 5 min 36 s em 16/12, medido por vigia, ver o
   [ensaio de 16/12](backup-e-restore.md#ensaio-de-16122026)).
3. **Preparar o restaurado.** Conferir que o cluster novo trouxe o pool com o
   **mesmo nome** (`shopman-staging-pool`, banco `shopman`, modo transaction):
   em 16/12 ele veio junto com a restauração (`doctl databases pool list
   <novo-uuid>`); só se faltar, criar. Incluir o app nas fontes confiáveis, se o
   cluster de origem as tiver (em 16/12 a origem não tinha nenhuma). Conferir por leitura,
   pela porta direta `25060` (nunca pelo pool `25061`), que as contagens batem.
4. **Reapontar (passo corrigido, NÃO ENSAIADO).** O agente gera os dois
   arquivos a partir do spec guardado no passo 1 (JSON, nunca YAML, nunca o
   arquivo do repositório), pelo [ensaio geral §4e](ensaio-geral-da-virada.md#4e-os-arquivos-do-0b-reapontar-e-voltar-prontos-para-o-dono):

   ```bash
   .venv/bin/python scripts/golive_ensaio.py reapontar --antes <spec-guardado> \
     --cluster <cluster restaurado> --saida <ida.json> --saida-volta <volta.json>
   ```

   A ida troca três coisas e o script recusa escrever se trocar mais: o
   componente `postgres` do bloco `databases` passa a se chamar
   `postgres-restaurado`, com `cluster_name` do cluster restaurado, e o
   `DATABASE_URL` de app passa a valer
   `${postgres-restaurado.shopman-staging-pool.DATABASE_URL}`. A referência
   nova obriga o App Platform a resolver de novo; com o texto e o valor
   resolvido diferentes, todo componente sobe de novo, o `release` inclusive.
   Os segredos `EV[...]` ficam intactos. A volta é o spec do passo 1. Rodar
   `apps propose` dos dois e só então `apps update` da ida. Anotar o deployment
   e o tempo até `ACTIVE`. **`ACTIVE` não prova nada:** seguir só quando os
   logs de execução de `web-operator` e `directive-worker` mostrarem um início
   novo ("Starting server", "Worker iniciado") depois do deploy. **No mesmo PR
   do incidente** (no ensaio, só anotar), fazer a mesma troca no spec
   versionado `.do/app.alpha-subdomains.yaml`: sem isso o `make
   deploy-spec-drift` acusa o vivo e o próximo spec aplicado a partir do
   arquivo reaponta o app para o cluster antigo.
5. **Limpar o Valkey.** O cache (`shopman-staging-cache`, sem backup por
   desenho) continua com o estado do banco de antes: catálogo, disponibilidade,
   contadores de rate limit e chaves que apontam para linhas que o restaurado
   não tem. Com o app já no restaurado, esvaziar o cache. O dono pode usar o
   console do `web-operator`:

   ```bash
   doctl --context shopman-do-app-admin apps console 40b86e35-bafe-4a1a-a1b0-e124d3d9fd0f web-operator
   python manage.py shell -c "from django.core.cache import cache; cache.clear()"
   ```

   O token do agente dá 403 no console (21/12). Para o agente, o mesmo efeito
   é um `FLUSHDB` no db 0 pelo `redis-cli --tls`. A URI do cache traz a senha:
   ela vai só para uma variável do shell, nunca para o terminal nem para o
   argumento de um processo (o `printf` é do próprio shell e entrega a URI pela
   entrada padrão), e a senha passa pelo `REDISCLI_AUTH`:

   ```bash
   U=$(doctl --context shopman-do-app-admin databases connection 13983f47-bd1c-4063-927f-c50d15c08a34 --format URI --no-header)
   eval "$(printf '%s' "$U" | python3 -c 'import sys,shlex,urllib.parse as u; p=u.urlparse(sys.stdin.read().strip()); print("H="+shlex.quote(p.hostname), "P="+str(p.port), "USR="+shlex.quote(u.unquote(p.username or "default"))); print("export REDISCLI_AUTH="+shlex.quote(u.unquote(p.password or "")))')"; unset U
   redis-cli --tls -h "$H" -p "$P" --user "$USR" -n 0 FLUSHDB; unset REDISCLI_AUTH
   ```

   Sessões de login moram no banco,
   não no cache: ninguém é deslogado por isto. **O `/ready/` pode cair por até
   30 s:** o batimento dos workers mora no cache, e o check `queue` dá
   `worker_missing` até cada worker regravar o seu. O `process_directives`
   regrava a cada ciclo (menos de 1 s); o `maintenance_worker` regrava a cada
   passo rápido, de 30 s (DEV-2026-1468, #5587; antes só no ciclo de 300 s, e o
   `/ready/` ficou 3 min 28 s em 503 em 21/12). O `/ready/` não foi afrouxado:
   503 por mais de 60 s depois da limpeza é worker parado de verdade.
6. **Provar.** Primeiro que o app está no cluster novo, por leitura pela porta
   direta `25060` dos dois lados: sessões do usuário `shopman` no
   `pg_stat_activity` do restaurado e nenhuma sessão nova na origem; as
   diretivas recorrentes (`flow_watch.maintenance_worker`, a cada 5 min) com
   `updated_at` andando no restaurado e paradas na origem. Depois, passados 60 s
   desde o passo 5: `/ready/` 200 com `database`,
   `migrations` e `queue` `ok`; loja, PDV e Admin abrem; um pedido de teste
   feito antes do passo 2 aparece; o `directive-worker` processa (sem
   `relation ... does not exist`, o sintoma de `search_path` grudado no pool);
   `make production-readiness target=1` com `target.ready` OK.
7. **Voltar.** Aplicar o arquivo da volta do passo 4, que é o spec guardado no
   passo 1 (`apps propose` e depois `apps update`). Ele desfaz as três trocas:
   o banco volta a se chamar `postgres` e a referência volta a
   `${postgres.…}`, então os contêineres sobem de novo. Esperar `ACTIVE` e o
   início novo, limpar o Valkey de novo (passo 5) e repetir o passo 6 contra a
   origem. O que foi
   escrito durante a janela no restaurado se perde, por isso o congelamento.
8. **Descartar** o cluster de ensaio no painel e registrar a evidência: horário
   de cada passo, deployments, tempo total de indisponibilidade, contagens e o
   que precisou de ajuste (pool, fontes confiáveis, cache, spec versionado). Atualizar a linha
   "Reapontar o app para banco restaurado" da
   [matriz](../plans/GO-LIVE-READINESS-PLAN.md).

Regra de parada do ensaio: qualquer `[FAIL]` no drift do passo 1, contagem que
não bate no passo 3, contêineres sem início novo ou nenhuma sessão do app no
restaurado no passo 4 ou 6, ou `/ready/` diferente de 200 no passo 6, 60 s
depois da limpeza do Valkey. Nesses casos, voltar (passo 7) e registrar a
causa antes de tentar de novo.

### Roteiro do 2º ensaio (NÃO ENSAIADO)

O que muda desde 21/12: a ida renomeia o banco e troca o `DATABASE_URL` (passo
4), e o batimento do `maintenance_worker` volta em até 30 s depois da limpeza
do Valkey (passo 5). Só roda com o DEV-2026-1468 (#5587) no ar.

**O que o dono faz no painel da DigitalOcean** (o token do agente dá 403 em
`databases create` e `databases delete`):

1. **Criar a cópia** (no começo, uns 2 min de cliques): Databases →
   `shopman-staging-postgres` → Backups → *Restore from backup* → *Restore to
   New Cluster*, ponto *Latest Transaction*, mesmo plano e região, nome
   `shopman-restore-drill-<AAAAMMDD>`. Dizer ao agente "criei" e o nome.
2. **Dizer "pode" para a ida**, quando o agente mostrar o `propose` aceito:
   é o gesto que muda o banco do app vivo.
3. **Apagar a cópia** (no fim, 1 min): Databases →
   `shopman-restore-drill-<AAAAMMDD>` → Settings → *Destroy*, digitando o nome.
   Conferir o nome duas vezes: nunca `shopman-staging-postgres`, que leva os
   backups junto.

Todo o resto (passos 1, 3 a 7, o registro do 8 e a limpeza do Valkey pelo
`redis-cli`) o agente faz com o contexto `shopman-do-app-admin`, com a fila de
merge congelada.

**Tempo estimado**, a partir do medido em 21/12 (estimativa, não medida):

| Trecho | Medido em 21/12 | Estimado no 2º ensaio |
|---|---|---|
| Cópia até `online` | 5 min 42 s | 6 min |
| Conferência pela `25060` | menos de 1 min | 1 min |
| Ida: `update` até `ACTIVE` | 3 min 22 s, sem reiniciar nada | 4 a 6 min, com todo componente subindo de novo |
| Limpeza do Valkey e prova | 3 min 28 s de `/ready/` em 503 | até 30 s de 503, prova em 2 a 3 min |
| Volta: `update` até `ACTIVE` | 4 min 35 s | 4 a 6 min |
| Apagar a cópia | menos de 1 min | 1 min |
| **Total** | cerca de 20 min | 25 a 30 min, com a mão do dono em 2 pontas |

Durante a ida e a volta o app troca de contêiner; o tempo fora do ar na troca
não foi medido (em 21/12 nenhum contêiner reiniciou).

**Antes de congelar a fila, conferir o painel logado.** Na janela de 22/12
02:00Z as pré-condições passaram (nenhuma escrita de pessoa em 20 min, fila
vazia, `shop.0157` aplicada, `/ready/` 200), mas a sessão do painel tinha
caído: a aba abriu na tela de login. O agente não loga; esperou 20 min, nada
foi criado nem reapontado e o ensaio ficou para a próxima janela. Na próxima,
o dono entra perto da hora e o agente confere a aba antes de pedir o
congelamento.

## 0c. Passar o app às tags `-prod`

Na véspera, depois de fechar a loja. Se não der, no dia D, antes do horário de abrir e antes da janela (§1).
**Nunca com a loja aberta:** a troca gera uma publicação e reinicia os apps.

Os cliques e os nomes das tags estão em [promover-release.md](promover-release.md), passos 2 e 3. A ordem:

1. Congelar merges e esperar o último Deploy Images acabar e ficar `ACTIVE`. O Release ID é o do **último run do Deploy
   Images que publicou** (passo `Release ID` do run). Não use o de um `/health/release` só: cada app é construído só
   quando muda, e o ID de um pode ser mais velho que o que está no ar nos outros.
2. Rodar o Promote Release em `mode: dry-run` com esse ID e baixar o `promotion-plan`. O `build_sha` de cada um dos
   quatro componentes tem de ser igual ao do `/health/release` dele. Diferiu, pare: o ID está errado. Batendo, rodar em
   `mode: retag-only`, que **Pablo aprova**. Ele cria as quatro tags `-prod` nas mesmas imagens e não mexe em app nenhum.
3. **Pablo troca no painel** só a `tag` dos nove componentes, numa gravação só. Trocar uma parte deixa o app misturado,
   e o Deploy Images reprova.
4. Esperar `ACTIVE`. Os quatro `/health/release` têm de mostrar o mesmo `build_sha` de antes. O PDV abre e entra.
5. Descongelar e levar à fila o PR que troca as mesmas tags em `.do/app.alpha-subdomains.yaml` e nos dois testes (o
   ramo `l244/spec-nas-tags-prod` já traz isso pronto). O run dele no Deploy Images tem de dizer que não implanta.
   Depois, `make deploy-spec-drift context=shopman-do-app-admin` sai `[OK]`.

**Para voltar:** trocar as nove tags de volta no painel e reverter o PR do passo 5.

**O que muda para quem publica, a partir daqui:**

| Antes | Depois |
|---|---|
| Merge no `main` publica | Merge no `main` só constrói a imagem |
| Uma publicação por merge | Um Promote Release leva tudo o que está no `main` até o commit escolhido |
| Ninguém aprova | Cada promoção espera a aprovação do revisor do environment `production` |
| Publica a qualquer hora | Com a loja aberta, recusa. Só passa com o motivo escrito em `urgency_reason` |
| Conserto vai ao ar com o merge | Conserto só vai ao ar quando alguém promove: `dry-run`, depois `promote` |

## 1. Abrir a janela

1. Registrar horário, incident commander, executor, observador e canal.
2. Congelar merges/deploys não relacionados pelo mecanismo aprovado.
3. Registrar SHA, ambiente, domínio e deployment anteriores.
4. Confirmar ponto de restauração e último restore ensaiado.
5. Registrar decisão **GO** assinada. Ausência de assinatura é **NO-GO**.

## 2. Preparar a release

1. Reexecutar os gates definidos no [pré-flight](go-live-preflight.md).
2. Revisar o plano de migrations e o comportamento de rollback.
3. Não criar `go-live-v1` aqui: a tag nasce só depois do GO assinado (§0a,
   "Dia D · depois do GO"). A tag é uma mudança de política, não um marcador
   decorativo, e num NO-GO ela não existe.
4. Configurar gates de migration do ambiente somente pelo canal aprovado, com
   referência de backup sanitizada.

Mudança de secret, 2FA, ingress ou DNS exige autorização específica e dupla
checagem no momento. Nunca substituir o spec vivo por um arquivo local que não
preserve secrets e configuração atual.

## 3. Deployment

1. Promover/publicar exatamente o SHA aprovado pelo fluxo vigente.
2. Acompanhar o release job e migrations; não seguir se houver warning não
   classificado.
3. Esperar o deployment correto ficar `ACTIVE`.
4. Confirmar `/ready/`, `/health/`, menu, SSR, login e superfícies do escopo.
5. Relacionar manifesto, deployment e smoke na matriz.

O fluxo normal é `main → Deploy Images (publica e cria UM deployment,
`deploy_mode: single_deployment`) → Pre-go-live Smoke`. Com o app de produção
nas tags `-prod` (§0c, na véspera), o push deixa de implantar nele, e o caminho é o
[Promote Release](promover-release.md) do digest que o `main` construiu (sem alpha
depois do go-live, decisão do dono de 10/11/2026: dry-run antes, verificação depois). Um
deploy manual excepcional precisa de registro e da mesma
rastreabilidade; não pode produzir uma segunda fonte de verdade.

## 4. Canário autorizado

Executar somente as ações individualmente autorizadas. Para cada uma:

1. registrar intenção, valor/efeito esperado e responsável;
2. executar uma unidade;
3. confirmar webhook/lifecycle/idempotência;
4. reconciliar o efeito no sistema e no provider;
5. confirmar rollback/estorno/cancelamento apenas se também autorizado;
6. parar diante de efeito `unknown`, duplicidade ou divergência.

Não automatizar pagamento, estorno, emissão fiscal, envio ou corrida para
“completar o checklist”.

## 5. GO/NO-GO final e expansão

O incident commander avalia evidência técnica, física, financeira e fiscal:

- **NO-GO:** congelar expansão, seguir
  [rollback](rollback-de-deploy.md) quando aplicável e preservar evidência; a
  tag `go-live-v1` não é criada (§0a, "A tag num NO-GO");
- **GO limitado:** criar a tag `go-live-v1`, abrir somente o volume/canal
  aprovado (o PDV, pela ordem de 17/12) e monitorar;
- **expansão** (loja online, iFood, WhatsApp, um de cada vez): nova decisão humana após a janela de observação. O GO limitado
  não autoriza automaticamente expansão ou lançamento oficial.

## 6. Encerramento

- registrar deployment/SHA, horário, decisão e owners;
- executar diagnósticos e reconciliação autorizados;
- registrar incidentes, efeitos `unknown` e follow-ups;
- atualizar a matriz canônica sem copiar o estado para outros documentos.
