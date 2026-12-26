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

## Remedição de 26/12/2026

Coleta só leitura de **26/12 entre 10:04 e 10:25 BRT** (13:04 a 13:25 UTC), antes
do ensaio com a equipe marcado para segunda, 28/12, no computador do caixa.
Remedidas: baseline, gates, imagens, deployment, smoke, banco/cache, tag, perfil,
drift, credenciais, chaves do corte, `production-readiness`, backup, monitoramento
e as três linhas de código da auditoria de 10/11. Nada foi escrito no alpha e
nenhum valor de credencial entra neste documento.

O `production-readiness` reprova nos mesmos quatro pontos de 23/12. O que falta,
por quem resolve:

- **Sistema:** pool do banco de 5 para 10 (#5607; só pelo painel, com o dono
  logado), reapontar o app para banco restaurado (#5375), reparos e colunas da D-038.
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
Achado novo: `target.db_pool` FAIL, pool com 5 conexões e o corte pede 10 (#5607).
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
| Baseline candidata | VERIFICADO | GitHub `main` | 26/12 10:15 BRT: `git rev-parse origin/main` = `3a9ec031d6a8e55a2b458e7f02af9e8288f6913b` (merge do #5949), o mesmo SHA do último deploy com componentes, [Deploy Images 51878033696](https://github.com/nelsonboulangerie/django-shopman/actions/runs/51878033696). | Engenharia | Reauditar quando `main` mudar |
| Gates do commit | VERIFICADO | GitHub Actions | 26/12 10:10 BRT: [Security Gate 51878033738](https://github.com/nelsonboulangerie/django-shopman/actions/runs/51878033738) sucesso no push de `3a9ec031d`; merges passam pela fila e pelos checks obrigatórios versionados. | Engenharia | Reexecutar no PR/merge group que alterar a baseline |
| Publicação de imagens | VERIFICADO | GitHub Actions / DOCR | 26/12 10:15 BRT: [Deploy Images 51878033696](https://github.com/nelsonboulangerie/django-shopman/actions/runs/51878033696) sucesso para `3a9ec031d`; só `web` mudou neste run (`sha256:777a2e3d7cfd…`, digest no manifesto do log). As outras três imagens são de runs anteriores. | Plataforma | Relacionar manifesto e deployment quando houver componente publicado |
| Deployment técnico | VERIFICADO | DigitalOcean `shopman-nelson` | 26/12 10:18 BRT: `doctl --context shopman-do-app-admin apps list-deployments` (só leitura): `4518cd38-dd3b-4dad-b5fb-0e11d52b8ca3` ACTIVE, atualizado em `2026-12-26T01:43:42Z`; o log do Deploy Images 51878033696 diz `deployment 4518cd38… criado para 3a9ec031d…` e `ACTIVE com o que este run publicou`. | Plataforma | Relacionar o próximo manifesto publicado ao próximo ACTIVE |
| Smoke pós-deploy | VERIFICADO | app vivo | 26/12 06:47 BRT: [Pre-go-live Smoke 51930273276](https://github.com/nelsonboulangerie/django-shopman/actions/runs/51930273276) sucesso no SHA `3a9ec031d`. 26/12 10:18 BRT: `/ready/` e `/health/database/` 200. | Plataforma | Repetir depois de cada deploy publicado |
| Banco/cache/migrations do processo vivo | VERIFICADO | app vivo | 26/12 10:04 BRT: `make production-readiness target=1 context=shopman-do-app-admin` (só leitura), com `4518cd38` ACTIVE: `/health/` e `/ready/` 200; `database`, `cache`, `migrations` e `queue` `ok`. | Plataforma | Repetir no ensaio geral e no dia D |
| Tag `go-live-v1` / ADR-015 | VERIFICADO | Git/GitHub | 26/12 10:10 BRT: `git ls-remote --tags origin go-live-v1` vazio, tag `go-live-v1` remota ausente; ADR-015 **inativa**. A trava `migration_safety` já roda antes do `migrate` no job `release` do spec vivo (`target.release_job` OK às 10:04 BRT) e só endurece com a tag ou `SHOPMAN_GO_LIVE=true` | Engenharia | No corte: tag depois do deploy ACTIVE ([cutover](../runbooks/go-live-cutover.md) §0a, "Dia D · deploy") |
| Versão Django | VERIFICADO | repositório | `pyproject.toml`: `Django>=6.1,<6.2`; `docs/status.md` e runtime apontam para o mesmo contrato | Engenharia | Gate `make canonical-docs` acompanha qualquer bump |
| Onde vira produção | VERIFICADO | DigitalOcean `shopman-nelson` | D-029 (dono, 10/10): no próprio app vivo, mesmo banco (`shopman-staging-postgres`, pg 16, único cluster da conta); apagar o sintético, carregar dados reais, virar as chaves. `.do/app.subdomains.yaml` anotado como referência morta | Pablo | Executar pelo [cutover](../runbooks/go-live-cutover.md) §0a |
| Domínio `www.nelsonboulangerie.com.br` | VERIFICADO | app vivo | spec vivo: PRIMARY no `shopman-nelson`, junto de `api.`, `admin.` e dos apps de operador; com a D-029 é o domínio comercial | Pablo / owner comercial | Nenhum DNS muda na virada |
| Data e degraus da virada | VERIFICADO | produto/operação | D-030 (dono, 10/10): sem data fixa; vira quando esta matriz fechar, nos degraus do [cutover](../runbooks/go-live-cutover.md) (canário autorizado, GO limitado, expansão por nova decisão) | Pablo / owner de produto | Reavaliar quando as linhas abertas fecharem |
| Escopo v1 de iFood, ManyChat/Concierge, Machine, fiscal e Marketing | VERIFICADO | produto/operação | decisão do dono em 10/11/2026 (D-035, que supersede a D-017 no ponto do Concierge): ficam fora Marketing, B.I. e Concierge; iFood, Machine e fiscal entram. O Concierge não segura a tag e segue em modo `assist`, só leitura, liberado para um contato (D-018). Ordem do go-live (dono, 17/12/2026, [CHEFE.md](../coordination/CHEFE.md)): o PDV abre primeiro, com a loja online, o iFood e o WhatsApp fechados; se o Stripe atrasar, a loja pode abrir só com Pix | Pablo / owner de produto | Abrir a triagem para todos na abertura é decisão pendente (painel B10) |
| Perfil comercial do runtime | BLOQUEADO | app vivo | 26/12 10:04 BRT: `production.profile` FAIL, `SHOPMAN_ENVIRONMENT=staging` e `SHOPMAN_ALLOW_MOCK_PAYMENT_ADAPTERS=true` no spec vivo. | Plataforma + Pablo | Ensaio do Pix real e delta do spec do dia D, sem ligar automaticamente |
| Drift do spec vivo | VERIFICADO | DigitalOcean `shopman-nelson` | 26/12 10:10 BRT: `make deploy-spec-drift context=shopman-do-app-admin` (só leitura) `[OK] spec_drift: o spec versionado descreve o app vivo inteiro`. 25/12 13:42 BRT: [Watchman 51816190042](https://github.com/nelsonboulangerie/django-shopman/actions/runs/51816190042) `status: pass`, `warnings: []`. | Plataforma | Repetir antes de qualquer apps update, sempre pelo `make deploy-spec-apply` |
| Credenciais e integrações externas | BLOQUEADO | app vivo | 26/12 10:04 BRT: `target.money_and_fiscal` FAIL; `EFI_SANDBOX=true`, Stripe `pk_test_`, `FOCUS_NFE_ENVIRONMENT=homologacao`, e `SHOPMAN_FISCAL_EMISSION_RESOLVER` com quatro resolvers, sem o `intermediated_sale` que o corte pede ([delta do spec](../runbooks/go-live-delta-do-spec.md)); valores de produção por colar. Pendências do dono: Efí de produção (#5801), Focus (#2424), Stripe (#2422; pela ordem de 17/12 pesa na loja online, não no PDV). Ensaios comerciais de iFood/Machine/WhatsApp não foram refeitos. [Matriz de credenciais](GO-LIVE-CREDENTIALS-MATRIX.md). | Owners por integração | Credenciais e homologações de produção, com ensaio autorizado pelo dono |
| Chaves do corte (senha e 2FA do Admin, `SHOPMAN_GO_LIVE`) | BLOQUEADO | app vivo | 26/12 10:04 BRT: `target.cutover_switches` FAIL; `SHOPMAN_ADMIN_REQUIRE_2FA` e `SHOPMAN_GO_LIVE` ausentes, `IFOOD_MERCHANT_SYNC=0`. A permissão histórica de `admin/admin` no alpha não dispensa trocar a senha, cadastrar 2FA e trocar PIN antes da virada (troca obrigatória do PIN temporário: #5592); credencial não foi testada nesta coleta. | Pablo | Sessão humana de segurança antes do corte; não ligar 2FA sem cadastro |
| `production-readiness` com ambiente alvo | BLOQUEADO | app vivo | 26/12 10:04 BRT: `make production-readiness target=1 context=shopman-do-app-admin` (só leitura, saída `counts: passed=5 failed=4`): PASS em `target.spec`, `target.in_place`, `target.release_job`, `target.health`, `target.ready`; FAIL em `production.profile`, `target.money_and_fiscal`, `target.cutover_switches` e `target.db_pool` (pool `shopman-staging-pool` com 5 conexões, o corte pede 10 em modo transaction: #5607). Os mesmos quatro de 23/12. Nada alterado no vivo. | Engenharia + Plataforma | Aplicar delta autorizado do dia D e repetir no alvo |
| Fallbacks perigosos de dinheiro e fiscal | VERIFICADO | código | [inventário](fallbacks-perigosos-go-live.md): os 18 fechados no código (19/10). Os últimos: resolver fiscal quebrado grita e o `SHOPMAN_E028` reprova no boot (16, #1894), envio sem backend nomeado não cai no console (14, #1898), cancelar venda recente com trava de replay (18, #1918); 4 e 13 já estavam fechados no `main`. Da mesma frente: destrave por PIN com rate-limit (#1906) e teto diário de custo no geocoding reverso (#1909). Valores de ambiente (1 e 2) seguem como trava de deploy (E022/E026) | Engenharia | Nenhum no código; o ensaio geral confere o ambiente |
| Dados do Dia 1 | PENDENTE | app vivo | a loja vende 40 SKUs do seed (`/api/v1/storefront/menu/`, 10/10); catálogo consolidado, preços, fiscal por SKU, fichas, insumos e inventário de abertura por carregar; 4.819 pedidos sintéticos. Gates de leitura no ar (#1248, #1250). 13/10: apagar o sintético ensaiado numa cópia local (porta direta 25060) com `purge_synthetic_data`: 47.693 linhas em 79 tabelas, 84 tabelas de cadastro conferidas, segunda rodada vazia, `/ready/` 200 e nenhum 5xx nas rotas de API | Engenharia + Pablo | Respostas do dono à fila de divergências (painel A3/B5, o que entra no Dia 1); carga do catálogo consolidado e inventário de abertura |
| Arquivos de usuário (R2) | BLOQUEADO | app vivo | D-010 com código pronto e desligado; nenhuma `R2_*` no spec vivo (10/10): arquivo enviado some no próximo deploy. D-033: bucket sim, mas não agora | Pablo | Dono cria bucket e token ([passo a passo](../runbooks/r2-passo-a-passo-do-dono.md)) |
| Contador e advogado | BLOQUEADO | fiscal/jurídico | códigos `tPag`, entrega e iFood (#888, #897), encomenda paga antes, contingência offline, CEST e Imposto Seletivo; advogado: direito de arrependimento de 7 dias | Pablo | Uma leva única ao contador e uma pergunta ao advogado (painel C) |
| Contingência da NFC-e e rede de reserva | BLOQUEADO | loja física | Comunicador Offline da Focus sem build Linux publicada; sem roteador de failover nem nobreaks comprados. O PDV sabe vender sem conexão (#1635), mas a chave fica desligada no go-live (#2117, decisão do dono 03/11): sem NFC-e em contingência, sem rede o balcão espera | Pablo | Pedido de build Linux à Focus (B9) e compra do hardware (D1 a D3) |
| QA física Omotenashi | PENDENTE | dispositivos reais | não há evidência datada de cliente, operador, cozinha e gerente na baseline | Operação | Ensaio com a equipe em 28/12, pelo [roteiro por papel](../runbooks/qa-fisica-e-canario.md), com evidência sem PII |
| Impressão, gaveta e som | PENDENTE | loja física | código e agente existem; funcionamento físico atual não foi comprovado | Operação | Ensaio de 28/12 no computador do caixa: agente novo, trava da gaveta (#5728), dois agentes (#5621), início automático (#5735). O aviso de agente calado (#5657) só se prova com a loja aberta, a partir de 29/12 |
| Backup/PITR | VERIFICADO | `shopman-staging-postgres` | 26/12 10:10 BRT: `doctl --context shopman-do-app-admin databases list` e `databases backups` (só leitura): PG16 `online`, um nó `db-s-1vcpu-1gb`; os três backups diários mais novos são de `2026-12-24T00:13:18Z`, `2026-12-25T00:13:18Z` e `2026-12-26T00:13:17Z`. PITR é capacidade do serviço, não prova de um novo ensaio de restore ou reapontamento; nenhum foi executado nesta coleta. | Plataforma | Repetir na véspera e registrar ponto UTC no dia D |
| Ensaio de restore | VERIFICADO | banco isolado de recuperação | 01/10/2026: restore lógico ([Ensaio de 01/10/2026](../runbooks/backup-e-restore.md#ensaio-de-01102026)) e **fork pelo painel** (D-021): cluster `shopman-staging-postgres-oct-1-backup`, cerca de 7 min até `online`, 191 tabelas conferidas, 0 migração pendente; cluster apagado pelo dono no mesmo dia. 16/12/2026 ([ensaio](../runbooks/backup-e-restore.md#ensaio-de-16122026)): pelo painel, 5 min 36 s até `online` e 7 min 44 s até o dado conferido (243 tabelas, 241 iguais e 2 com escrita posterior ao ponto da cópia; 0 migração pendente; o pool veio junto); apagada em cerca de 8,5 min, menos de US$ 0,03 | Plataforma + owner | Nenhum até o dia D; o banco de produção é o mesmo (D-029) |
| Reapontar o app para banco restaurado | PENDENTE | app vivo + cluster de ensaio | FALHOU NO ENSAIO 21/12: trocar só o `cluster_name` deixou o deploy `ACTIVE` com o app no cluster original; volta feita, cópia apagada ([backup-e-restore.md](../runbooks/backup-e-restore.md#ensaio-de-21122026-reapontar-o-app-falhou)). Passo corrigido NÃO ENSAIADO (#5375) | Pablo + Plataforma | Ensaiar o passo 4 corrigido do [cutover](../runbooks/go-live-cutover.md) §0b |
| Banco de um nó, sem standby | VERIFICADO | `shopman-staging-postgres` | decisão do dono em 23/10/2026: cluster de **um nó** (1 GB, pool PgBouncer de 5 conexões de servidor, `max_connections` 25; `config/settings.py`), **sem nó de reserva por ora**; perda do nó é recuperação pela DO ou restore ([backup-e-restore.md](../runbooks/backup-e-restore.md)), com indisponibilidade enquanto isso. O estado verificado é a decisão, não a redundância | Pablo | Reavaliar quando a loja online pesar no faturamento (laudo GLR de 23/10, O10) |
| Aprovação comercial / GO-NO-GO | BLOQUEADO | lançamento comercial | não existe assinatura contextual do owner/incident commander para esta baseline | Pablo + incident commander | Decisão humana no momento do corte, depois dos demais gates |
| Monitoramento de infraestrutura | VERIFICADO | app vivo / CI | 25/12 13:42 BRT: [Watchman Infrastructure 51816190042](https://github.com/nelsonboulangerie/django-shopman/actions/runs/51816190042) sucesso, resumo `status: pass`, `pending: []`, `warnings: []`. Workflow verde não significa ausência de avisos em outra rodada. | Plataforma | Acompanhar a próxima rodada agendada do Watchman |
| Renovação de credenciais de infraestrutura | VERIFICADO | DigitalOcean / CI | 22/12 13:59 BRT: no [Watchman 51116389027](https://github.com/nelsonboulangerie/django-shopman/actions/runs/51116389027), o token de deploy e o administrativo do App Platform vencem em 17/12/2027 (antes: 30/12 e 31/12/2026), o de leitura em 15/10/2027 e o de acesso em 16/09/2027; `expiry_lifecycle` sem aviso. | ti@boulangerie.com.br | Rotacionar com sobreposição antes de 16/09/2027 |
| Bootstrap administrativo atual | DESCONHECIDO | job release do deployment ACTIVE | 02/11 21:57 BRT: logs de release acessíveis, 358 linhas, sem erro; há marcador de setup_groups, mas não marcador suficiente de bootstrap. ACTIVE e ausência de erro não provam credencial ou bootstrap atual. | Plataforma + Pablo | Evidência datada do bootstrap e confirmação humana da troca da credencial no corte |
| Vulnerabilidade transitiva do lint | VERIFICADO | dependências de desenvolvimento / CI | 07/11/2026: eslint-plugin-import-x 4.18.0 (publicado 06/11, proveniência npm via GitHub Actions) aceita minimatch `^11.0.1` e não importa mais `makeRe`. A exceção aninhada `minimatch: 10.2.6` saiu dos 12 manifests; os 11 locks com o plugin resolvem 4.18.0 com minimatch 11.0.4 deduplicado. `npm audit --package-lock-only` nos 12 locks: zero moderados e nenhum minimatch (antes, kds-nuxt: 2 moderados por GHSA-g3hv-75wg-m249). Lint e vitest reais em kds-nuxt e storefront-nuxt. Sem allowlist nova nem redução de gate. [Análise](../reports/go-live-resumption-20261102/security-glob-minimatch.md#revisão-de-07112026-correção-upstream). | Engenharia / ti@boulangerie.com.br | Conferir no Dependabot o fechamento dos 11 alertas depois do merge |
| Reparos estruturais de dias (D-038) | PENDENTE | código | [auditoria de 10/11](../reports/2026-11-10-auditoria-reset-arquitetural.md), seção 12, itens 1 a 6. Lido no `main` `3a9ec031d` em 26/12. **Feitos (2):** timeout na captura Stripe (`STRIPE_TIMEOUT_SECONDS`, 16/12); recibo de compra, por outro caminho: quem responde "já entrou?" é o razão do estoque (`_receipt_in_ledger`, DEV-2026-1282), e a chave de idempotência ficou efêmera de propósito. **Abertos (4):** lock de sessão do ManyChat (`pg_advisory_lock` em `resolver.py`, Core); total vigente (`handlers/loyalty.py` e a cobrança pendente em `services/closing.py` leem `order.total_q`); catracas de nascimento (o teste de fronteira ainda varre só `backstage/views`); três ports mortos (sem efeito na operação). | Engenharia | Um PR por item; fecha quando os seis estiverem no `main` |
| `FiscalDocument` antes da primeira NFC-e real (D-037) | VERIFICADO | código | 26/12, lido no `main` `3a9ec031d`: `fiscalman.FiscalDocument` existe e é a autoridade da nota, no `main` desde 24/11 (#3460, que fechou a #3428). As chaves `nfce_*` em `Order.data` seguem como espelho derivado do documento (`shop/services/fiscal_mirror.py`), por decisão da coordenação registrada no #3460. Não prova emissão em produção. | Engenharia | A primeira NFC-e de produção no canário de um |
| Carimbo dos fatos, colunas (D-038) | PENDENTE | código | [auditoria de 10/11](../reports/2026-11-10-auditoria-reset-arquitetural.md), seção 11 e seção 12, item 10: ator tipado, dispositivo, correlação e causa em `OrderEvent`, `Move`, `PaymentTransaction`, `WorkOrderEvent` e `Directive`. 26/12, lendo as colunas dessas cinco tabelas no banco vivo: nenhuma das colunas novas existe. | Engenharia | Colunas anuláveis e escritores gravando; leitores não mudam antes da tag |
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
