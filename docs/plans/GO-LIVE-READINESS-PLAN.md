# GO-LIVE-READINESS-PLAN — matriz canônica de prontidão

> **Única fonte operacional de estado de go-live.** Documentos de arquitetura,
> roadmap, credenciais e runbooks apontam para esta matriz; não mantêm cópias do
> status.

- `auditoria_id`: `GLR-2026-10-21`
- `verificado_em`: `2026-10-21T05:25:57Z`
- `baseline_git`: `4541f0a8a04056f89ca673b58819cfaf0ada090d`
- `ambiente_observado`: app DigitalOcean `shopman-nelson`, o app vivo que vira
  produção (D-029), hoje em perfil de ensaio
- `estado_comercial`: `BLOQUEADO`
- `auditor`: reauditoria canônica de 21/10/2026 (só leitura: `origin/main`, spec
  vivo via `doctl --context shopman-do-app-admin`, sondas públicas, `gh`,
  `doctl databases`); auditoria anterior `GLR-2026-10-10`

## Remedição de 27/12/2026

Coleta só leitura de **27/12 entre 17:35 e 17:52 BRT** (20:35 a 20:52 UTC), linha a
linha, para a abertura do PDV. O alvo de trabalho da coordenação é terça, **05/01/2027**;
nenhuma decisão do dono com essa data está em `DECISIONS.md`, e a D-030 segue valendo.
Toda linha da matriz diz o que foi medido hoje; o que depende de equipamento, de
terceiro ou de credencial está escrito como **não medido**. Nada foi escrito no alpha.

Mudou de estado:

- **Carimbo dos fatos**, de `PENDENTE` para `VERIFICADO` (#5991, no ar em 26/12).
- **Bootstrap administrativo**, de `DESCONHECIDO` para `PENDENTE`: a conta existe e tem
  2FA; falta a troca da senha, que não dá para medir de fora.

Sem mudança de estado, mas com fato novo: certificado de produção do Pix criado (#5801);
total vigente feito (#5983), o que deixa três itens abertos na D-038; os 11 alertas do
Dependabot fechados.

O `production-readiness` reprova em três pontos, os três do dia D: `production.profile`,
`target.money_and_fiscal` e `target.cutover_switches`.

Achados novos:

- **IBS e CBS na NFC-e (#6036):** o sistema não envia esses campos. Para o Simples sem
  opção pelo regime regular, a obrigação começa em 1º/03/2027. Falta confirmar com o
  contador a opção da casa, e na nota técnica em vigor se a SEFAZ recusa antes disso.
- **2FA de todo staff:** cinco das seis contas de staff ativas não têm autenticador, e o
  `check_admin_2fa_ready`, pré-condição do dia D, pede todas. Quem não tiver só entra no
  Admin depois de cadastrar o autenticador com a senha. O PDV não passa por essa trava.
- **Cartão sem Stripe:** o `production-readiness` cobra as chaves live do Stripe. Só com o
  PDV aberto, a saída é `SHOPMAN_CARD_ADAPTER=disabled` na gravação do dia D
  ([delta do spec](../runbooks/go-live-delta-do-spec.md#abrir-sem-o-stripe-cartão-online-e-link-desligados)).

O estado comercial continua **BLOQUEADO**.

## Remedição de 26/12/2026

Coleta só leitura de **26/12 entre 10:04 e 10:25 BRT** (13:04 a 13:25 UTC), antes
do ensaio com a equipe marcado para segunda, 28/12, no computador do caixa.
Remedidas: baseline, gates, imagens, deployment, smoke, banco/cache, tag, perfil,
drift, credenciais, chaves do corte, `production-readiness`, backup, monitoramento
e as três linhas de código da auditoria de 10/11. Nada foi escrito no alpha e
nenhum valor de credencial entra neste documento.

O `production-readiness` reprova em três pontos (26/12, 20:25 BRT); o pool do banco
saiu da lista. O que falta,
por quem resolve:

- **Sistema:** o pool do banco já está em 10 (#5607, 26/12 à noite);
  falta reapontar o app para banco restaurado (#5375), reparos e colunas da D-038.
- **Dono:** credenciais de produção da Efí (#5801) e da Focus (#2424), Stripe
  (#2422, só pesa na loja online), senha e 2FA do Admin, contador e advogado,
  bucket R2, dados do Dia 1, hardware de reserva e o GO/NO-GO.
- **Dia D:** `SHOPMAN_ENVIRONMENT`, mocks de pagamento, Efí e Focus em produção,
  `SHOPMAN_ADMIN_REQUIRE_2FA`, `SHOPMAN_GO_LIVE`; o resolver da venda intermediada e
  `IFOOD_MERCHANT_SYNC` só no dia em que o iFood abrir (`canais=pdv,ifood`). Na véspera, religar a troca do PIN temporário (#5592).
- **Ensaio de 28/12:** QA física, impressão, gaveta e som.

Mudou de estado: **`FiscalDocument`**, de `PENDENTE` para `VERIFICADO`; a tabela
está no `main` desde 24/11 (#3460) e a linha tinha ficado para trás. Correção: o
resolver fiscal não está ausente no spec vivo, como dizia a medida de 23/12; ele
tem quatro resolvers e falta o quinto. O estado comercial continua **BLOQUEADO**.

## Remedição de 23/12/2026

Coleta só leitura de **23/12 entre 12:37 e 12:58 BRT** (15:37 a 15:58 UTC), com
o go-live decidido em 17/12: PDV primeiro, loja online, iFood e WhatsApp fechados
([CHEFE.md](../coordination/CHEFE.md)). Remedidas só as linhas que a Engenharia
mede sozinha: baseline, gates, imagens, deployment, smoke, banco/cache, tag,
perfil, drift, credenciais e chaves do corte (pelo modo alvo), `production-readiness`,
backup, monitoramento e renovação de tokens. Comandos: `gh run list/view`,
`doctl --context shopman-do-app-admin apps list-deployments`, `databases list`,
`databases backups`, `make deploy-spec-drift` e `make production-readiness target=1`
com esse contexto; nenhum `apps update`, nada escrito no alpha, nenhum segredo
exibido. Mudou de estado: **Renovação de credenciais de infraestrutura**, de
`PENDENTE` para `VERIFICADO` (tokens do App Platform vencem em 17/12/2027).
Achado novo: `target.db_pool` FAIL, pool com 5 conexões e o corte pede 10 (#5607);
feito em 26/12, às 19h47.
As linhas que dependem do dono ou de prova física ficam com a data da última
medida. O estado comercial continua **BLOQUEADO**.

## Reauditoria técnica parcial de 02/11/2026

A coleta somente leitura de **02/11 às 21:57 BRT (03/11 às 00:57 UTC)** está em
[evidência sanitizada](../reports/go-live-resumption-20261102/evidence/ci-deploy-live-20261103T005747Z.json).
Somente as linhas com esse carimbo foram remedidas. O cabeçalho da auditoria de
21/10 e as demais evidências históricas não recebem uma data nova por inferência.
O estado comercial continua **BLOQUEADO**. A confirmação de produção física é
sempre humana, no equipamento e na operação reais; CI, deploy e HTTP 200 não a substituem.

## Como ler

Estados permitidos:

- `VERIFICADO`: há fonte datada e sanitizada para a afirmação exata;
- `PENDENTE`: trabalho ou evidência ainda precisa ser produzido;
- `BLOQUEADO`: depende de decisão/ação externa identificada;
- `DESCONHECIDO`: o acesso ou a evidência não permite concluir;
- `N/A`: não se aplica ao escopo confirmado.

Um workflow verde não autoriza dinheiro real, emissão fiscal, envio, corrida,
DNS, mudança de credencial ou lançamento comercial.

## Como remedir

A linha `production-readiness` se mede no ALVO, não na árvore local:

```bash
make production-readiness target=1 context=shopman-do-app-admin   # spec vivo + /health/ /ready/
make deploy-spec-drift context=shopman-do-app-admin                # drift do spec
doctl --context shopman-do-app-admin databases backups <id do cluster>
```

O modo alvo lê o spec vivo com `doctl apps spec get` (só leitura), avalia o
ambiente efetivo de cada componente Django e sonda `/health/` e `/ready/`.
Detalhe em [commands.md](../reference/commands.md#modo-alvo-target1-o-app-vivo-não-esta-árvore).

## Matriz corrente

O carimbo `verificado_em` do cabeçalho vale para todas as linhas, salvo quando a
evidência informa outro instante.

<!-- canonical-readiness:start -->
| Critério | Estado | Ambiente | Fonte / evidência sanitizada | Owner | Próximo evento |
|---|---|---|---|---|---|
| Baseline candidata | VERIFICADO | GitHub `main` | 27/12 17:38 BRT: `git rev-parse origin/main` = `be93960746b5c8138feffaa636e2a3835c02c434` (merge do #6021, só docs). O último commit com componente publicado é `1275db1ebcdfb72fa52e71fd3da9d2e42672f4ff` (#6034), em [Deploy Images 52134784806](https://github.com/nelsonboulangerie/django-shopman/actions/runs/52134784806). | Engenharia | Reauditar quando `main` mudar |
| Gates do commit | VERIFICADO | GitHub Actions | 27/12 17:38 BRT: [Security Gate 52139435687](https://github.com/nelsonboulangerie/django-shopman/actions/runs/52139435687) sucesso no push de `be9396074`; merges passam pela fila e pelos checks obrigatórios versionados. | Engenharia | Reexecutar no PR/merge group que alterar a baseline |
| Publicação de imagens | VERIFICADO | GitHub Actions / DOCR | 27/12 17:39 BRT: [Deploy Images 52139435788](https://github.com/nelsonboulangerie/django-shopman/actions/runs/52139435788) sucesso para `be9396074`, sem componente novo. Digests no manifesto do log: `web` `sha256:2e83c4085dc7…` (de `1275db1`), `storefront-nuxt` `sha256:70df03fed160…` e `operator-floor` `sha256:f1b6d40860c8…` (de `dbeb1e4`), `operator-office` `sha256:564555744cb8…` (de `a5a4942`). | Plataforma | Relacionar manifesto e deployment quando houver componente publicado |
| Deployment técnico | VERIFICADO | DigitalOcean `shopman-nelson` | 27/12 17:37 BRT: `doctl --context shopman-do-app-admin apps list-deployments` (só leitura): `0cc13028-6bcd-489b-94a0-aaadf038ae33` ACTIVE, atualizado em `2026-12-27T16:13:12Z`; o log do Deploy Images 52134784806 diz `deployment 0cc13028… criado para 1275db1e…` e `ACTIVE com o que este run publicou`. | Plataforma | Relacionar o próximo manifesto publicado ao próximo ACTIVE |
| Smoke pós-deploy | VERIFICADO | app vivo | 27/12 17:36 BRT: [Pre-go-live Smoke 52167939824](https://github.com/nelsonboulangerie/django-shopman/actions/runs/52167939824) sucesso no SHA `be9396074`. 27/12 17:37 BRT: `/health/`, `/ready/` e `/health/database/` 200. | Plataforma | Repetir depois de cada deploy publicado |
| Banco/cache/migrations do processo vivo | VERIFICADO | app vivo | 27/12 17:37 BRT: `make production-readiness target=1 context=shopman-do-app-admin` (só leitura), com `0cc13028` ACTIVE: `/health/` e `/ready/` 200; `database`, `cache`, `migrations` e `queue` `ok`. | Plataforma | Repetir no ensaio geral e no dia D |
| Tag `go-live-v1` / ADR-015 | VERIFICADO | Git/GitHub | 27/12 17:38 BRT: `git ls-remote --tags origin go-live-v1` vazio, tag `go-live-v1` remota ausente; ADR-015 **inativa**. A trava `migration_safety` já roda antes do `migrate` no job `release` do spec vivo (`target.release_job` OK às 17:37 BRT) e só endurece com a tag ou `SHOPMAN_GO_LIVE=true` | Engenharia | No corte: tag depois do deploy ACTIVE ([cutover](../runbooks/go-live-cutover.md) §0a, "Dia D · deploy") |
| Versão Django | VERIFICADO | repositório | 27/12, lido no `main` `be9396074`: `pyproject.toml`: `Django>=6.1,<6.2`; `docs/status.md` e runtime apontam para o mesmo contrato | Engenharia | Gate `make canonical-docs` acompanha qualquer bump |
| Onde vira produção | VERIFICADO | DigitalOcean `shopman-nelson` | 27/12 17:37 BRT: `databases list` mostra um só cluster PostgreSQL, `shopman-staging-postgres`. D-029 (dono, 10/10): no próprio app vivo, mesmo banco (`shopman-staging-postgres`, pg 16, único cluster da conta); apagar o sintético, carregar dados reais, virar as chaves. `.do/app.subdomains.yaml` anotado como referência morta | Pablo | Executar pelo [cutover](../runbooks/go-live-cutover.md) §0a |
| Domínio `www.nelsonboulangerie.com.br` | VERIFICADO | app vivo | 27/12: `www.` é PRIMARY no spec vivo e responde 200. spec vivo: PRIMARY no `shopman-nelson`, junto de `api.`, `admin.` e dos apps de operador; com a D-029 é o domínio comercial | Pablo / owner comercial | Nenhum DNS muda na virada |
| Data e degraus da virada | VERIFICADO | produto/operação | D-030 (dono, 10/10): sem data fixa; vira quando esta matriz fechar, nos degraus do [cutover](../runbooks/go-live-cutover.md) (canário autorizado, GO limitado, expansão por nova decisão). 27/12: o alvo de trabalho da coordenação é abrir o PDV na terça, 05/01/2027; não há decisão do dono com essa data em `DECISIONS.md`. No cadastro da loja, 01/01 e 02/01 estão fechados, e domingo e segunda não abrem: há quatro dias seguidos com a casa fechada antes do dia 05 | Pablo / owner de produto | Dono confirma a data no GO; até lá é alvo |
| Escopo v1 de iFood, ManyChat/Concierge, Machine, fiscal e Marketing | VERIFICADO | produto/operação | 27/12, no banco vivo: canal `ifood` inativo; `web`, `whatsapp`, `google-shopping` e `meta-catalog` ainda ativos, a fechar no dia D. decisão do dono em 10/11/2026 (D-035, que supersede a D-017 no ponto do Concierge): ficam fora Marketing, B.I. e Concierge; iFood, Machine e fiscal entram. O Concierge não segura a tag e segue em modo `assist`, só leitura, liberado para um contato (D-018). Ordem do go-live (dono, 17/12/2026, [CHEFE.md](../coordination/CHEFE.md)): o PDV abre primeiro, com a loja online, o iFood e o WhatsApp fechados; se o Stripe atrasar, a loja pode abrir só com Pix | Pablo / owner de produto | Abrir a triagem para todos na abertura é decisão pendente (painel B10) |
| Perfil comercial do runtime | BLOQUEADO | app vivo | 27/12 17:37 BRT: `production.profile` FAIL, `SHOPMAN_ENVIRONMENT=staging` e `SHOPMAN_ALLOW_MOCK_PAYMENT_ADAPTERS=true` no spec vivo. | Plataforma + Pablo | Ensaio do Pix real e delta do spec do dia D, sem ligar automaticamente |
| Drift do spec vivo | VERIFICADO | DigitalOcean `shopman-nelson` | 27/12 17:37 BRT: `make deploy-spec-drift context=shopman-do-app-admin` (só leitura) `[OK] spec_drift: o spec versionado descreve o app vivo inteiro`. 27/12 13:23 BRT: [Watchman 52136841216](https://github.com/nelsonboulangerie/django-shopman/actions/runs/52136841216) `status: pass`, `warnings: []`. | Plataforma | Repetir antes de qualquer apps update, sempre pelo `make deploy-spec-apply` |
| Credenciais e integrações externas | BLOQUEADO | app vivo | 27/12 17:37 BRT: `target.money_and_fiscal` FAIL; `EFI_SANDBOX=true`, Stripe `pk_test_`, `FOCUS_NFE_ENVIRONMENT=homologacao`; valores de produção por colar. **Pix (Efí):** certificado de produção criado no painel em 27/12/2026, válido até 27/12/2029; o certificado e as credenciais só entram no app no dia D (#5801). **Focus:** falta o token de produção; em homologação, 30 NFC-e autorizadas, a última em 26/12 16:29 BRT. Credenciamento, CSC e certificado do lado da Focus e da SEFAZ para produção: não medido. **Stripe** (#2422): não pesa no PDV se o cartão online ficar desligado ([delta do spec](../runbooks/go-live-delta-do-spec.md)). Pix de teste: nenhum desde 06/11, o caminho atual não foi provado. Ensaios comerciais de iFood/Machine/WhatsApp não foram refeitos. [Matriz de credenciais](GO-LIVE-CREDENTIALS-MATRIX.md). | Owners por integração | Ensaio de 28/12 com um Pix de teste; no dia D, Pablo cola os valores da Efí e da Focus |
| Chaves do corte (senha e 2FA do Admin, `SHOPMAN_GO_LIVE`) | BLOQUEADO | app vivo | 27/12 17:37 BRT: `target.cutover_switches` FAIL; `SHOPMAN_ADMIN_REQUIRE_2FA` e `SHOPMAN_GO_LIVE` ausentes (`IFOOD_MERCHANT_SYNC` só é cobrado quando o iFood abrir). No banco vivo: seis contas de staff ativas, só a do superusuário com autenticador (nove códigos de recuperação); as outras cinco, sem. Três pessoas com PIN, uma marcada para trocar; `operator_pin_forced_change` desligado (#5592). Troca da senha do Admin: não medido, credencial não se testa. | Pablo | Sessão humana de segurança antes do corte: senha, e autenticador ou retirada do acesso ao Admin para as cinco contas; não ligar 2FA sem cadastro |
| `production-readiness` com ambiente alvo | BLOQUEADO | app vivo | 27/12 17:37 BRT: `make production-readiness target=1 context=shopman-do-app-admin` (só leitura, saída `counts: passed=6 failed=3`): PASS em `target.spec`, `target.in_place`, `target.release_job`, `target.db_pool` (pool `shopman-staging-pool` com 10 conexões em modo transaction, #5607), `target.health`, `target.ready`; FAIL em `production.profile`, `target.money_and_fiscal` e `target.cutover_switches`; `target.closed_channels` pulado (só quando o iFood abrir). | Engenharia + Plataforma | Aplicar delta autorizado do dia D e repetir no alvo |
| Fallbacks perigosos de dinheiro e fiscal | VERIFICADO | código | 27/12: os PRs abaixo seguem no `main`; os 18 itens não foram relidos um a um. [inventário](fallbacks-perigosos-go-live.md): os 18 fechados no código (19/10). Os últimos: resolver fiscal quebrado grita e o `SHOPMAN_E028` reprova no boot (16, #1894), envio sem backend nomeado não cai no console (14, #1898), cancelar venda recente com trava de replay (18, #1918); 4 e 13 já estavam fechados no `main`. Da mesma frente: destrave por PIN com rate-limit (#1906) e teto diário de custo no geocoding reverso (#1909). Valores de ambiente (1 e 2) seguem como trava de deploy (E022/E026) | Engenharia | Nenhum no código; o ensaio geral confere o ambiente |
| Dados do Dia 1 | PENDENTE | app vivo | 27/12, no banco vivo: 156 produtos ativos, 130 à venda, nenhum sem preço nem sem NCM; 97 fichas ativas; 136 insumos ativos, 32 com custo (o custo pode vir depois, decisão de 14/10). Os três `ENSAIO-PAO` estão fora da venda. Resto do ensaio ainda no banco: 4.900 pedidos, um caixa aberto desde 22/12, 80 lotes abertos, 11 pedidos sem fim. A purga foi ensaiada numa cópia em 25/12: 197.389 linhas, segunda rodada vazia, cadastro intacto ([ensaio](../runbooks/ensaio-geral-da-virada.md)); o tempo no vivo não foi medido. A conferência de catálogo e preço pelo dono e a contagem de abertura não têm registro (#2438). | Engenharia + Pablo | Dono e gerente conferem catálogo e preço no Gestor; equipe conta o estoque na véspera; purga e lançamento da contagem no dia D |
| Arquivos de usuário (R2) | BLOQUEADO | app vivo | 27/12 17:37 BRT: nenhuma `R2_*` entre os 175 nomes de variável do spec vivo. D-010 com código pronto e desligado: arquivo enviado some no próximo deploy. D-033: bucket sim, mas não agora | Pablo | Dono cria bucket e token ([passo a passo](../runbooks/r2-passo-a-passo-do-dono.md)) |
| Contador e advogado | BLOQUEADO | fiscal/jurídico | códigos `tPag`, entrega e iFood (#888, #897), encomenda paga antes, contingência offline, CEST e Imposto Seletivo; advogado: direito de arrependimento de 7 dias. 27/12: resposta de terceiro não medida; seguem abertas a cortesia (#5266) e as perguntas do custo da nota (#5975). Nova e com prazo: a casa optou pelo regime regular de IBS e CBS? (#6036) | Pablo | Uma leva única ao contador, com a pergunta do #6036 na frente, antes de 05/01; e uma pergunta ao advogado (painel C) |
| Contingência da NFC-e e rede de reserva | BLOQUEADO | loja física | 27/12: não medido (compra e conta de terceiro). Última informação: Comunicador Offline da Focus sem build Linux publicada; sem roteador de failover nem nobreaks comprados. O PDV sabe vender sem conexão (#1635), mas a chave fica desligada no go-live (#2117, decisão do dono 03/11), e está desligada no banco vivo (`pos_offline_sale_enabled` falso): sem NFC-e em contingência, sem rede o balcão espera | Pablo | Pedido de build Linux à Focus (B9) e compra do hardware (D1 a D3) |
| QA física Omotenashi | PENDENTE | dispositivos reais | 27/12: não medido; não há evidência datada de cliente, operador, cozinha e gerente na baseline | Operação | Ensaio com a equipe em 28/12 e a entrega em 29/12, com a loja aberta, pelo [roteiro por papel](../runbooks/qa-fisica-e-canario.md), com evidência sem PII |
| Impressão, gaveta e som | PENDENTE | loja física | 27/12, no banco vivo: o agente do balcão instalado é o `e45faabc`, visto pela última vez em 26/12 17:04 BRT; o esperado é o `680bd110`. Duas impressões saíram pelo agente, a última em 26/12. O aviso do sensor da gaveta segue aberto desde 22/12 (#5728); o de agente calado (#5657) fechou em 27/12. Papel, trava e som no equipamento: não medido. | Operação | Ensaio de 28/12 no computador do caixa: agente novo, trava da gaveta (#5728), dois agentes (#5621), início automático (#5735) |
| Backup/PITR | VERIFICADO | `shopman-staging-postgres` | 27/12 17:37 BRT: `doctl --context shopman-do-app-admin databases list` e `databases backups` (só leitura): PG16 `online`, um nó `db-s-1vcpu-1gb`; os três backups diários mais novos são de `2026-12-25T00:13:18Z`, `2026-12-26T00:13:17Z` e `2026-12-27T00:13:21Z`. PITR é capacidade do serviço, não prova de um novo ensaio de restore ou reapontamento; nenhum foi executado nesta coleta. | Plataforma | Repetir na véspera e registrar ponto UTC no dia D |
| Ensaio de restore | VERIFICADO | banco isolado de recuperação | 27/12: nenhum ensaio novo; vale o de 16/12. 01/10/2026: restore lógico ([Ensaio de 01/10/2026](../runbooks/backup-e-restore.md#ensaio-de-01102026)) e **fork pelo painel** (D-021): cluster `shopman-staging-postgres-oct-1-backup`, cerca de 7 min até `online`, 191 tabelas conferidas, 0 migração pendente; cluster apagado pelo dono no mesmo dia. 16/12/2026 ([ensaio](../runbooks/backup-e-restore.md#ensaio-de-16122026)): pelo painel, 5 min 36 s até `online` e 7 min 44 s até o dado conferido (243 tabelas, 241 iguais e 2 com escrita posterior ao ponto da cópia; 0 migração pendente; o pool veio junto); apagada em cerca de 8,5 min, menos de US$ 0,03 | Plataforma + owner | Nenhum até o dia D; o banco de produção é o mesmo (D-029) |
| Reapontar o app para banco restaurado | PENDENTE | app vivo + cluster de ensaio | 27/12: nenhum ensaio novo. Em 22/12 a janela foi aberta e não rodou, porque o painel da DigitalOcean pedia login (#5375). FALHOU NO ENSAIO 21/12: trocar só o `cluster_name` deixou o deploy `ACTIVE` com o app no cluster original; volta feita, cópia apagada ([backup-e-restore.md](../runbooks/backup-e-restore.md#ensaio-de-21122026-reapontar-o-app-falhou)). Passo corrigido NÃO ENSAIADO (#5375) | Pablo + Plataforma | Dono logado no painel, com a loja fechada: ensaiar o passo 4 corrigido do [cutover](../runbooks/go-live-cutover.md) §0b |
| Banco de um nó, sem standby | VERIFICADO | `shopman-staging-postgres` | decisão do dono em 23/10/2026: cluster de **um nó** (1 GB, `max_connections` 25; `config/settings.py`), **sem nó de reserva por ora**; perda do nó é recuperação pela DO ou restore ([backup-e-restore.md](../runbooks/backup-e-restore.md)), com indisponibilidade enquanto isso. 27/12 17:37 BRT: um nó `online`; pool PgBouncer `shopman-staging-pool` com **10** conexões de servidor, modo transaction (eram 5 até 26/12 19:47 BRT, #5607). O estado verificado é a decisão, não a redundância | Pablo | Reavaliar quando a loja online pesar no faturamento (laudo GLR de 23/10, O10) |
| Aprovação comercial / GO-NO-GO | BLOQUEADO | lançamento comercial | 27/12: não existe assinatura contextual do owner/incident commander para esta baseline | Pablo + incident commander | Decisão humana no momento do corte, depois dos demais gates |
| Monitoramento de infraestrutura | VERIFICADO | app vivo / CI | 27/12 13:23 BRT: [Watchman Infrastructure 52136841216](https://github.com/nelsonboulangerie/django-shopman/actions/runs/52136841216) sucesso, resumo `status: pass`, `pending: []`, `warnings: []`. Workflow verde não significa ausência de avisos em outra rodada. | Plataforma | Acompanhar a próxima rodada agendada do Watchman |
| Renovação de credenciais de infraestrutura | VERIFICADO | DigitalOcean / CI | 27/12: a rodada do Watchman saiu sem aviso; as datas abaixo são da leitura de 22/12. 22/12 13:59 BRT: no [Watchman 51116389027](https://github.com/nelsonboulangerie/django-shopman/actions/runs/51116389027), o token de deploy e o administrativo do App Platform vencem em 17/12/2027 (antes: 30/12 e 31/12/2026), o de leitura em 15/10/2027 e o de acesso em 16/09/2027; `expiry_lifecycle` sem aviso. | ti@boulangerie.com.br | Rotacionar com sobreposição antes de 16/09/2027 |
| Bootstrap administrativo atual | PENDENTE | job release do deployment ACTIVE | 27/12: o job `release` do deployment ACTIVE `0cc13028` roda `check --deploy`, `migration_safety`, `migrate`, `setup_groups`, `bootstrap_whatsapp_channel` e `efi_webhook`; não cria nem troca conta de Admin. No banco vivo há um superusuário ativo, com autenticador cadastrado em 23/11 e último login em 21/12. A troca da senha provisória não é visível no banco: não medido. | Plataforma + Pablo | Pablo confirma a troca da senha do Admin, com data, antes do corte |
| Vulnerabilidade transitiva do lint | VERIFICADO | dependências de desenvolvimento / CI | 27/12 17:40 BRT: `gh api …/dependabot/alerts?state=open` devolve zero alertas; os de `minimatch` constam como `fixed` em 01/12/2026. A correção é de 07/11: eslint-plugin-import-x 4.18.0 aceita minimatch `^11.0.1` e a exceção aninhada saiu dos 12 manifests. [Análise](../reports/go-live-resumption-20261102/security-glob-minimatch.md#revisão-de-07112026-correção-upstream). | Engenharia / ti@boulangerie.com.br | Nenhum; o Dependabot segue vigiando |
| Reparos estruturais de dias (D-038) | PENDENTE | código | [auditoria de 10/11](../reports/2026-11-10-auditoria-reset-arquitetural.md), seção 12, itens 1 a 6. Relido no `main` `be9396074` em 27/12. **Feitos (3):** timeout na captura Stripe (`STRIPE_TIMEOUT_SECONDS`, 16/12); recibo de compra, por outro caminho: quem responde "já entrou?" é o razão do estoque (`_receipt_in_ledger`, DEV-2026-1282); total vigente em pontos e fechamento (`effective_total_q`, #5983, 26/12). **Abertos (3):** lock de sessão do ManyChat (`pg_advisory_lock` em `resolver.py`, Core; o [laudo](../coordination/laudos-core/lock-manychat-guestman.md) conclui pedir antes de abrir o WhatsApp); catracas de nascimento, que a coordenação deixou para depois da abertura em 26/12 (#5981); três ports mortos (sem efeito na operação). | Engenharia | Decisão escrita: pela D-038 os três seguram a tag. Ou entram antes, ou a D-038 é revista para o PDV abrir sem eles |
| `FiscalDocument` antes da primeira NFC-e real (D-037) | VERIFICADO | código | 27/12, no banco vivo: `fiscalman_fiscaldocument` com 30 notas autorizadas e 1 cancelada, todas de homologação. O modelo é a autoridade da nota, no `main` desde 24/11 (#3460, que fechou a #3428). As chaves `nfce_*` em `Order.data` seguem como espelho derivado do documento (`shop/services/fiscal_mirror.py`), por decisão da coordenação registrada no #3460. Não prova emissão em produção. | Engenharia | A primeira NFC-e de produção no canário de um |
| Carimbo dos fatos, colunas (D-038) | VERIFICADO | código | [auditoria de 10/11](../reports/2026-11-10-auditoria-reset-arquitetural.md), seção 11 e seção 12, item 10. O #5991 (26/12) entrou sem mudar o Core: pedido, estoque, produção e fila gravam o carimbo na chave `fact_context` do JSON que já tinham; o pagamento, na tabela `shop_paymenttransactioncontext`. 27/12, no banco vivo: migração `shop.0161_carimbo_da_transacao` aplicada em 26/12 20:36 BRT e as cinco colunas da tabela presentes. O registro dos escritores está provado por teste (`test_carimbo_dos_fatos.py`), não ainda por fato real: desde o deploy não houve venda, baixa nem pagamento, só tarefas de rotina, que nascem sem carimbo por desenho. | Engenharia | Conferir o carimbo nos fatos da primeira venda do ensaio de 28/12; leitores não mudam antes da tag |
<!-- canonical-readiness:end -->


## Leitura da baseline técnica

O ambiente observado está vivo e recebeu a baseline auditada. A cadeia
`main → Deploy Images → deploy_on_push → deployment ACTIVE → Pre-go-live Smoke`
foi comprovada. (Desde 30/09/2026 o elo `deploy_on_push` virou UM deployment
criado pelo próprio Deploy Images, `deploy_mode: single_deployment`; ver
[deploy.md](../guides/deploy.md).) Isso é **produção técnica de software** no sentido de haver um
serviço acessível e operado; não significa lançamento oficial, tráfego aprovado
ou autorização para efeitos externos.

Desde a D-030 (10/10/2026) não há fases com data: a virada acontece quando esta
matriz fechar, nos degraus do cutover. Os termos históricos abaixo seguem com
uso restrito:

| Termo histórico | Uso permitido agora |
|---|---|
| `staging` | somente quando uma fonte datada nomeia explicitamente o ambiente |
| `alpha` / `beta` / `soft launch` | rótulos históricos; não expressam estado corrente |
| produção técnica | app vivo com deployment e smoke comprovados |
| produção comercial | requer domínio, escopo, provedores e GO/NO-GO aprovados |
| lançamento oficial | marco comercial humano; nunca inferido de CI/deploy |

## Evidência que não pode ser promovida por inferência

- Variável declarada no spec não comprova valor válido.
- Adapter construído não comprova adapter selecionado no ambiente.
- Processo `ACTIVE` não comprova o perfil de boot de produção comercial.
- Fixture, teste hermético ou provider mock não comprova sandbox.
- Sandbox não comprova produção.
- Smoke HTTP não comprova pagamento, estorno, emissão fiscal, mensagem ou corrida.
- Domínio roteado não comprova aprovação comercial.

## Gates para cutover

Antes de abrir o [runbook de cutover](../runbooks/go-live-cutover.md), todas as
linhas aplicáveis precisam estar `VERIFICADO` ou `N/A`, com a decisão humana
registrada. `DESCONHECIDO`, `PENDENTE` e `BLOQUEADO` impedem o corte.

Fontes de procedimento:

- [Pré-flight](../runbooks/go-live-preflight.md)
- [Matriz de credenciais](GO-LIVE-CREDENTIALS-MATRIX.md)
- [Cutover](../runbooks/go-live-cutover.md)
- [Rollback](../runbooks/rollback-de-deploy.md)
- [Backup e restore](../runbooks/backup-e-restore.md)
