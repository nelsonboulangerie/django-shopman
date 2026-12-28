# Referência de Management Commands

> Gerado a partir dos arquivos em `management/commands/` do código atual.

---

## `watchman`

Executa o mesmo contrato versionado de saúde localmente, na CI e no app
publicado. `check --profile diagnostic` é curto e serve para diagnóstico vivo;
`check --profile infrastructure` é exclusivo de CLI e pode executar o contrato
hermético de produção e confrontar um snapshot da DigitalOcean.

```bash
python manage.py watchman check --profile diagnostic --format json
python manage.py watchman check --profile performance --format json
WATCHMAN_LIVE_DO_SPEC=/tmp/live.yaml SENTRY_AUTH_TOKEN=... \
  python manage.py watchman check --profile infrastructure --format json
SENTRY_AUTH_TOKEN=... python scripts/watchman_sentry.py check
```

O reconciliador é deliberadamente somente leitura: a conta externa só é alterada
pelo dono no painel, seguindo `docs/runbooks/watchman-sentry-painel.md`. O token
precisa apenas de `alerts:read` (ou `org:read`); o DSN não substitui esse acesso,
porque é uma chave de ingestão de eventos, não de leitura da configuração.
Sem `SENTRY_AUTH_TOKEN` ou sem `WATCHMAN_LIVE_DO_SPEC`, o perfil valida o que é
possível mas marca a conferência viva como `UNKNOWN` e sai com erro; ausência de
acesso nunca vira um resultado verde.

O workflow diário `Watchman Infrastructure` roda esse perfil fora dos serviços,
sempre em modo somente leitura. Ele exige o secret `DIGITALOCEAN_READ_TOKEN`
(Apps e Databases: leitura), usa `SENTRY_AUTH_TOKEN` apenas para conferir drift e
preserva o relatório JSON por 30 dias. A falta temporária do token de leitura do
Sentry vira pendência visível sem bloquear; drift real, falha de contrato ou
evidência indisponível da DigitalOcean deixam o job vermelho. Com `SENTRY_DSN`
configurado nos secrets do repositório, uma falha também abre um evento sanitizado
na escada externa do Watchman. Sem depender do Sentry, o run agendado vermelho abre
a issue `Watchman Infrastructure vermelho no main` (label `alerta`), ou comenta na
aberta, com a lista `blocking`, o link do run e a data; o run agendado verde comenta
e a fecha (job `report`, o único com `issues: write`, #5371). O workflow não contém
chamada de escrita à API da DigitalOcean ou do Sentry.

## Visão Geral

| Comando | App | Categoria | Descrição |
|---------|-----|-----------|-----------|
| [`release_expired_holds`](#release_expired_holds) | stockman | Manutenção | Libera holds expirados |
| [`compute_product_affinity`](#compute_product_affinity) | shop | Manutenção | Recalcula o que a casa vende junto (cestas do ano, lift) — segura a própria cadência |
| [`bake_alpha_tradi_daily`](#bake_alpha_tradi_daily) | backstage | Manutenção | Só no alpha: a fornada diária da TRADI pelo caminho do operador, para o Google ler a baguete disponível. Segura a própria cadência |
| [`propose_product_attributes`](#propose_product_attributes) | shop | Catálogo | Propõe natureza, sabor e temperatura pela coleção primária, para o gestor revisar |
| [`sweep_orphan_holds`](#sweep_orphan_holds) | shop | Manutenção | Libera holds indefinidos órfãos (sem sessão viva ou com data passada) |
| [`act_on_incidents`](#act_on_incidents) | backstage | Manutenção | Repescagem do acionador de incidentes: refaz a directive perdida e vence a conferência atrasada. Não aciona nada sozinha |
| [`issue_incident_reader_credential`](#issue_incident_reader_credential) | backstage | Operação | Emite a credencial de leitura da ponte de incidentes (GitHub) e imprime o token uma vez |
| [`sweep_dead_production_stock`](#sweep_dead_production_stock) | shop | Manutenção | Zera pelo ledger o resíduo de processo (target vencida) de WOs mortas |
| [`relocate_resale_stock`](#relocate_resale_stock) | shop | Dados | Leva para a posição que vende o saldo de revenda guardado fora da venda |
| [`repair_corrupted_tags`](#repair_corrupted_tags) | shop | Dados | Conserta etiquetas gravadas pelo Admin como repr de objeto ("[<Tag: pao>"); sem `--apply` só relata |
| [`load_crafting_demo`](#load_crafting_demo) | craftsman | Seed | Carrega dados demo de produção |
| [`bootstrap_recipe_book`](#bootstrap_recipe_book) | craftsman | Seed | Cria no inventário uma receita (versão 1 publicada) para cada ficha que ainda não tem — idempotente |
| [`import_recipe_versions`](#import_recipe_versions) | backstage | Dados | Importa de um JSON gerado na hora (nunca versionado) uma versão nova por receita do inventário; sem `--apply` só mostra, `--publish` publica a parte antes da massa |
| [`export_recipe_book_schema`](#export_recipe_book_schema) | backstage | Dev | Regenera o espelho TypeScript do contrato do inventário de receitas (Produção) |
| [`process_directives`](#process_directives) | orderman | Worker | Processa fila de directives |
| [`bootstrap_whatsapp_channel`](#bootstrap_whatsapp_channel) | config | Operação | Cria o canal de venda `whatsapp` do concierge no banco vivo, sem reseed, e liga o espelho da vitrine na loja online |
| [`efi_webhook`](#efi_webhook) | shop | Operação | Confere e cadastra na Efí o webhook do Pix com a URL canônica do deployment (roda no release) |
| [`migration_safety`](#migration_safety) | shop | Release | Recusa o deploy com migração destrutiva pendente e nenhum ponto de restauração declarado (roda antes do `migrate` no release) |
| [`setup_commercial_groups`](#setup_commercial_groups) | config | Operação | Instala os grupos comerciais que o descritor da Instância declara e ainda faltam no banco, sem sobrescrever edições do gestor |
| [`issue_menuboard_player_credential`](#issue_menuboard_player_credential) | shop | Operação | Emite credenciais escopadas e o JSON do player Raspberry Pi dos menuboards |
| [`cleanup_idempotency_keys`](#cleanup_idempotency_keys) | orderman | Manutenção | Remove chaves de idempotência antigas |
| [`customers_cleanup`](#customers_cleanup) | guestman | Manutenção | Remove eventos processados antigos |
| [`auth_cleanup`](#auth_cleanup) | doorman | Manutenção | Remove tokens/códigos expirados |
| [`prune_unbacked_login_identifiers`](#prune_unbacked_login_identifiers) | guestman (identifiers) | Segurança | Lista (padrão) ou, com `--apply`, apaga identificador de telefone/WhatsApp/e-mail sem contato que o sustente (A4-1); manual |
| [`purge_consent_ip`](#purge_consent_ip) | guestman | Privacidade | Conta (padrão) ou, com `--apply`, apaga o IP bruto vencido das provas de consentimento — manual, fora do worker |
| [`recalculate_customer_insights`](#recalculate_customer_insights) | shop | Manutenção | Recalcula os insights vencidos por recência — percebe quem PAROU de comprar (1x/dia, madrugada) |
| [`reconcile_payments`](#reconcile_payments) | shop | Operação | Reconcilia pedidos cujo webhook de pagamento pode ter sido perdido |
| [`diagnose_remote_order`](#diagnose_remote_order) | shop | Operação | Diagnostica pedido remoto preso lendo fontes canônicas |
| [`fiscal_audit_catalog`](#fiscal_audit_catalog) | shop | Operação | Lista vendáveis publicados sem classificação fiscal completa (NFC-e) |
| [`check_catalog_visibility`](#check_catalog_visibility) | shop | Manutenção | Alerta produto que sumiu do cardápio porque a coleção dele foi desativada |
| [`check_allergen_gaps`](#check_allergen_gaps) | shop | Manutenção | Alerta produto cuja lista de alérgenos omite o que a ficha comprova |
| [`check_ingredient_text_gaps`](#check_ingredient_text_gaps) | shop | Manutenção | Alerta produto com texto de ingredientes escrito à mão cuja ficha mudou depois |
| [`check_unstocked_products`](#check_unstocked_products) | shop | Manutenção | Alerta item vendido fora do balcão que nunca teve saldo no estoque |
| [`check_discount_hours`](#check_discount_hours) | shop | Manutenção | Alerta desconto por horário cuja janela nunca encontra a casa aberta |
| [`check_integration_drift`](#check_integration_drift) | backstage | Manutenção | Alerta integração em configuração insegura/incompleta — a prontidão deixa de esperar alguém abrir a tela |
| [`export_marketing_client`](#export_marketing_client) | backstage | Dev/CI | Gera e verifica schema, OpenAPI e cliente TypeScript de Marketing v2 |
| [`diagnose_marketing`](#diagnose_marketing) | shop | Diagnóstico | Resume outbox/ledger/alertas sem PII, escrita ou provider |
| [`process_marketing_outbox`](#process_marketing_outbox) | shop | Worker | Reconcilia e entrega intents commitadas à fila durável |
| [`process_marketing_delivery`](#process_marketing_delivery) | shop | Worker | Processa destinos com leases, outcomes e reconciliação segura |
| [`capture_ifood_catalog`](#capture_ifood_catalog) | shop | Diagnóstico | Captura catálogo por GET em arquivo privado, sem escrita remota |
| [`prepare_ifood_catalog_review`](#prepare_ifood_catalog_review) | shop | Diagnóstico | Prepara revisão de snapshot completo, sem HTTP ou gravações |
| [`reconcile_ifood_catalog`](#reconcile_ifood_catalog) | shop | Diagnóstico | Compara inventário local iFood com SKUs, sem HTTP ou gravações |
| [`sync_platform_catalogs`](#sync_platform_catalogs) | shop | Manutenção | Reenvia ao Google e à Meta o catálogo vencido (24h) e retira o que saiu do canal; roda no `maintenance_worker` |
| [`inject_ifood_order`](#inject_ifood_order) | shop | Dev | Injeta pedido iFood simulado pela ingestão canônica (apenas DEBUG) |
| [`reconcile_financial_day`](#reconcile_financial_day) | backstage | Operação | Reconcilia pedido, intent, transação e fechamento diário |
| [`reconcile_user_notifications`](#reconcile_user_notifications) | backstage | Operação | Fecha o alerta pessoal cuja causa acabou e que o produtor não fechou; roda no `maintenance_worker` |
| [`smoke_gateways`](#smoke_gateways) | backstage | Operação | Estressa webhooks/gateways com fixtures locais e matriz sandbox |
| [`omotenashi_qa`](#omotenashi_qa) | backstage | QA | Lista matriz manual QA Omotenashi com evidências do seed |
| [`ingest_yooga`](#ingest_yooga) | backstage | B.I. | Aterrissa o export do Yooga em `HistoricalSale`, por lote (hash, validação, uma transação) |
| [`profile_data_artifact`](#profile_data_artifact) | backstage | Dados | Gera um manifest sanitizado e somente leitura de CSV/XLSX/XML/JSON/SQLite |
| [`audit_catalog_day1`](#audit_catalog_day1) | backstage | Dados | Compara o catálogo consolidado normalizado com o estado operacional, sem gravar ou publicar |
| [`audit_recipe_material_day1`](#audit_recipe_material_day1) | backstage | Dados | Audita fichas e dependências reais de insumo/custo para um escopo Day-1 explícito |
| [`suggest_aliases`](#suggest_aliases) | backstage | B.I. | Propõe de-paras (produto, categoria, forma de pagamento) a partir do histórico; nunca confirma |
| [`benchmark_alias_matchers`](#benchmark_alias_matchers) | backstage | B.I. | Piloto: mede fuzzy × Jev × LLM × embeddings no de-para de produto contra o gabarito confirmado; não grava |
| [`run_alias_benchmark`](#run_alias_benchmark) | backstage | B.I. | Placar do de-para de produto, guardado no Admin (B.I. → Placar do de-para); só à mão, com travas de custo |
| [`concierge_check`](#concierge_check) | storefront | Concierge | Confere se o Concierge ligado consegue atender (configuração; com `--live`, o campo de atendimento humano no ManyChat) |
| [`run_intent_pilot`](#run_intent_pilot) | storefront | Concierge | Piloto de intenções: um ciclo (sorteia, pré-marca com IA, mede, sombra do Jev); roda no `maintenance_worker` |
| [`concierge_triage_shadow`](#concierge_triage_shadow) | storefront | Concierge | O Jev decidindo a intenção em sombra: onde ele e a regra local discordam |
| [`concierge_verification_sweep`](#concierge_verification_sweep) | storefront | Concierge | Os prazos do "vou verificar": aviso ao cliente no primeiro, conversa para a equipe no segundo (no `maintenance_worker`) |
| [`concierge_handoff_sweep`](#concierge_handoff_sweep) | storefront | Concierge | Conversa com a equipe: aviso no bolso do dono aos 10 min sem ninguém pegar, volta à Concierge às 2 h sem atividade (no `maintenance_worker`) |
| [`record_usd_brl_quotes`](#record_usd_brl_quotes) | shop | B.I. | Grava a PTAX de venda final dos dias com gasto de IA, para o B.I. dizer o gasto em reais (no `maintenance_worker`; só lê a API quando falta dia) |
| [`check_fiscal_sources`](#check_fiscal_sources) | shop | Fiscal | Baixa as tabelas oficiais de NCM e CEST toda semana e as põe em uso quando a diferença é normal |
| [`concierge_eval`](#concierge_eval) | storefront | Concierge | O ensaio do leitor da Nice no ar: a bateria de 56 pedidos pela IA da rota `intents`, com teto de chamadas, sem efeito e sem escrita no banco |
| [`concierge_engine_tick`](#concierge_engine_tick) | storefront | Concierge | Os prazos vencidos do motor do framework: avisa o cliente uma vez, só com classe ligada na Shop e frase da Nice para o aviso (no `maintenance_worker`) |
| [`setup_intent_categories`](#setup_intent_categories) | storefront | Concierge | Piloto de intenções: cria o vocabulário inicial (só o que falta; nunca sobrescreve) |
| [`sample_intent_messages`](#sample_intent_messages) | storefront | Concierge | Piloto de intenções: sorteia mensagens de clientes para rotular no Admin |
| [`benchmark_intent_classifiers`](#benchmark_intent_classifiers) | storefront | Concierge | Piloto de intenções: mede regex × embeddings × LLM × Jev contra o gabarito rotulado; não grava |
| [`refresh_bi_daily_series`](#refresh_bi_daily_series) | backstage | B.I. | Recomputa a série diária materializada (últimos dias no worker; `--all` do início) |
| [`evaluate_bi_alerts`](#evaluate_bi_alerts) | backstage | B.I. | Avalia os alarmes do B.I. (regras no Admin) e avisa o operador quando disparam |
| [`release-readiness`](#release-readiness) | script | Release | Consolida checks locais e bloqueios externos |
| [`export_backup`](#export_backup) | shop | Dados | Exporta o cofre de dados curados (XLSX/CSVs, uma aba por entidade) |
| [`import_backup`](#import_backup) | shop | Dados | Importa o cofre de volta — dry-run por padrão, `--apply` numa transação única |
| [`export_backup_to_drive`](#export_backup_to_drive) | shop | Dados | Banco → Drive: sobe o cofre como Sheets nativo, atualizando no lugar |
| [`import_backup_from_drive`](#import_backup_from_drive) | shop | Dados | Drive → banco: baixa a planilha curada e emenda no `import_backup` (dry-run por padrão) |
| [`convert_material_base_unit`](#convert_material_base_unit) | shop | Dados | Troca a unidade-base de um insumo e reexpressa tudo que o conta (ensaio por padrão) |
| [`rewrite_recipe_per_unit`](#rewrite_recipe_per_unit) | shop | Dados | Reexpressa por unidade a ficha que rende unidade, preservando a razão (ensaio por padrão) |
| [`seed`](#seed) | shop | Seed | Popula banco com dados da Nelson Boulangerie |
| [`refresh_seed_dates`](#refresh_seed_dates) | config | Seed | Re-ancora um banco SEMEADO em hoje (QA; recusa produção) |
| [`qa_scenarios`](#qa_scenarios) | config | Seed | Arma cenários de vitrine (esgotado, pausado, previsto) num banco SEMEADO, sem reseed |
| [`apply_search_presence`](#apply_search_presence) | config | Seed | Grava textos de busca, perfis da marca e FAQ inicial que faltam num banco SEMEADO, sem reseed |
| [`relocate_product_images`](#relocate_product_images) | config | Dados | Leva as fotos de produto para o host dedicado (`img.`), conferindo cada destino antes (relatório por padrão) |
| [`apply_product_brands`](#apply_product_brands) | config | Seed | Grava a Marca (e o GTIN conferido) do Catálogo: a da casa nos feitos aqui, a do fabricante na revenda |
| [`apply_grocery_catalog`](#apply_grocery_catalog) | config | Seed | Cria a revenda real da Mercearia e as caixas presente (PDV; canal remoto só com foto) e troca os placeholders que já têm produto real |
| [`apply_catalog_decisions`](#apply_catalog_decisions) | config | Dados | Executa o que o dono decidiu que sai do catálogo (apaga, com lápide), fica oculto em todos os canais ou vende só no balcão — ensaio por padrão |
| [`apply_material_skus`](#apply_material_skus) | config | Dados | Aplica a curadoria da LISTA DE INSUMOS num banco que já roda: renomeia, cria o que falta, reaponta a ficha (ensaio por padrão) |
| [`purge_synthetic_data`](#purge_synthetic_data) | config | Dados | Dia D: apaga o dado do ensaio e mantém o cadastro do Dia 1 no mesmo banco (ensaio por padrão; `--apply` com o nome do banco digitado) |
| [`calibrate_conversions`](#calibrate_conversions) | buyman | Dados | Lista as equivalências APROXIMADAS que ninguém pesou, e grava a pesagem da casa com carimbo de procedência |

---

## Detalhes

### setup_commercial_groups

Cria, somente quando ainda faltarem no banco vivo, os grupos comerciais que o
descritor da Instância declara em `bootstrap.customer_groups` (na Nelson: Equipe,
30% na retirada, e Aliança Francesa, 15%). Instância que não declara grupo não
ganha grupo. O release não chama este comando: o deploy recriava grupo e desconto
apagados. Ele roda à mão e dentro do `instance_descriptor apply`; edições e pausas
feitas no Gestor são preservadas, e o que foi apagado volta quando alguém o roda.

```bash
python manage.py setup_commercial_groups
```

### act_on_incidents

Roda no `maintenance_worker`. O acionador de incidentes nasce com o alerta (Directive
`incident.act`); aqui entra o alerta com remédio cuja directive se perdeu, e a
conferência que passou do prazo vira "não resolveu". Contrato em
[incidents.md](incidents.md).

### issue_incident_reader_credential

Emite a credencial de LEITURA da ponte de incidentes e imprime o token uma vez. Ele vira
o segredo `INCIDENTS_TOKEN` do repositório; o banco guarda só o HMAC. Revoga-se no
Admin (Incidentes, Credenciais da ponte). Só lê `/api/v1/backstage/incidents/`.

```bash
python manage.py issue_incident_reader_credential --ttl-days 365
```

### issue_menuboard_player_credential

Emite uma credencial independente por menuboard e imprime a configuração pronta
do player Raspberry Pi. Os segredos aparecem **uma única vez**; no banco ficam
somente os digests HMAC. A ordem das refs define HDMI/CEC e posição horizontal.

```bash
python manage.py issue_menuboard_player_credential tv-cafe tv-salao \
  --server-url https://gestor.example \
  --label 'Raspberry Pi 4 · Menuboards'
```

Por padrão, o marquee permanece 30 minutos antes do standby e as credenciais
expiram em 365 dias. Ajustes disponíveis: `--standby-delay-minutes`,
`--ttl-days`, `--width` e `--height`. O Bearer emitido abre apenas
`/menuboard/<ref>/control/`; página, dados, preços e SSE continuam dependendo da
autorização própria do perfil do Chromium. Instalação completa em
[`tools/menuboard-player/README.md`](../../tools/menuboard-player/README.md).

### Gate PWA das surfaces opt-in

Valida cada PWA instalável com Node 22. O alvo instala dependências pelo lock,
faz o build, verifica o manifesto Nitro e seus assets e inspeciona o service
worker. O Storefront também roda o smoke Playwright de registro, fallback
offline e ausência do convite no checkout.

```bash
make pwa app=storefront
make pwa app=pos
```

Falha se o precache contiver `/api/`, `/events/` ou `/admin/`, se houver HTML
além de `offline.html`, se o cache de runtime não estiver restrito a imagens de
produto e fontes, se o `/sw.js` perder `no-cache`, se os metadados iOS estiverem
incompletos ou se os assets obrigatórios estiverem ausentes.

Para regenerar os assets antes do gate:

```bash
cd surfaces/storefront-nuxt
npm run pwa:assets

cd ../pos-nuxt
npm run pwa:assets
```

O comando usa `brand/nelson-mark.svg` como fonte única dos ícones e o wordmark
horizontal de `brand/nelson-logo.svg` apenas na composição dos splash screens.
O splash aprovado usa kraft virgem claro `#D0A66E`, tinta marrom `#54321F` e
uma granulação sutil de papel; as cores do manifesto continuam vindo da Loja.

### release_expired_holds

**App:** `shopman.stockman`
**Arquivo:** `packages/stockman/shopman/stockman/management/commands/release_expired_holds.py`

Libera bloqueios de estoque que ultrapassaram o TTL configurado (`STOCKMAN.HOLD_TTL_MINUTES`).

| Flag | Default | Descrição |
|------|---------|-----------|
| `--dry-run` | — | Mostra quantos holds seriam liberados sem executar |

```bash
# Verificar holds expirados
python manage.py release_expired_holds --dry-run

# Liberar holds expirados
python manage.py release_expired_holds
```

**Recomendação:** Executar via cron a cada 5–15 minutos.

---


### apply_product_brands

Declara a Marca que o feed Google/Meta (`g:brand`) e a página de produto
(JSON-LD `brand`) publicam, em `Product.metadata['social']`. Produto feito ou
montado na casa leva `Shop.brand_name`; revenda leva a marca do fabricante e,
quando conferido pelo dígito verificador GS1, o GTIN. É a MESMA tabela que o
`seed` aplica num banco novo.

```bash
python manage.py apply_product_brands            # só mostra o que faria
python manage.py apply_product_brands --apply    # grava
python manage.py apply_product_brands --sku QC   # um SKU só
```

Só preenche campo **vazio**: marca ou GTIN que o Gestor já curou fica como
está e sai no relatório como divergência. Revenda nunca recebe a marca da loja,
e SKU sem fabricante confirmado fica fora da tabela. Idempotente.

---


### apply_grocery_catalog

Traz a Mercearia real da planilha consolidada do dono: cria a revenda que tem
nome, marca, embalagem, preço > 0, NCM e GTIN válido pelo dígito verificador
GS1, e troca nome/preço dos placeholders que já viraram produto real (RTAT,
TPND, Camembert). É a MESMA tabela que o `seed` aplica num banco novo.

```bash
python manage.py apply_grocery_catalog            # ensaio: executa e desfaz
python manage.py apply_grocery_catalog --apply    # grava
```

Cada item nasce vendável e despublicado (ficha da embalagem por preencher),
perfil fiscal por item (`standard` 102/5102 ou `tax_substitution` 500/5405) com
o CEST do Anexo do Conv. ICMS 142/2018, marca e GTIN em `metadata.social`,
o cadastro de compra do mesmo SKU (`buyman.Material`) e coleção `mercearia`. **Listagem: PDV
sempre; loja online, WhatsApp e iFood só com foto** — sem foto, o item sai do
canal remoto. Quem não tem dado suficiente fica em `LEFT_OUT`, com o motivo.
Item a quilo (`unit="kg"`, o Queijo Vale do Testo) nasce sem GTIN e nunca vai a
canal remoto; sem preço, fica cadastrado e fora da venda (preço zero não vende). GTIN que veio de pesquisa na web leva
`metadata.gtin_source`. Também cria as quatro caixas presente da casa
(DIJON, LILLE, MIMO, NICE), sem GTIN.
Nome/preço que o Gestor já mexeu fica e sai como divergência. Idempotente.

---


### apply_catalog_decisions

Executa as decisões do dono sobre o catálogo, listadas no próprio comando
(`DELETE`, `UNPUBLISH`, `AWAITING_OWNER` e `COUNTER_ONLY`, cada SKU com o motivo e a data). Excluir
**apaga**; ocultar tira de todos os canais, PDV incluído (`AWAITING_OWNER` é o oculto que espera o
destino do dono); só no balcão publica e pausa os remotos.

```bash
python manage.py apply_catalog_decisions            # ensaio: executa e desfaz
python manage.py apply_catalog_decisions --apply    # grava
```

Antes do delete, grava a lápide com as coleções de origem (a URL vira 410),
esvazia a FK do de-para (o alias fica) e desfaz o vínculo de canal. Peça de
bundle vivo é recusada. Pedido antigo não impede: o item guarda o SKU como
texto. Idempotente — SKU que já saiu aparece como "já não está no catálogo".

---


### apply_material_skus

Aplica a curadoria da lista de insumos (`WP-INSUMOS-DA-VIDA-REAL`) num banco que
já roda: renomeia insumo arrastando a ficha técnica e o ledger, cria o insumo que
falta, e reaponta a linha de ficha que citava um SKU de **produto**. Espelha, do
lado do Buyman, o que o `apply_product_skus` faz no catálogo.

```bash
python manage.py apply_material_skus                    # ensaio: executa e desfaz
python manage.py apply_material_skus --apply            # grava
python manage.py apply_material_skus --sku MANTEIGA-FR  # um só, pelo SKU de hoje
python manage.py apply_material_skus --confirmar FARINHA-T55  # a compra presa é mesmo do insumo novo
```

O relatório mostra o preço, a embalagem e a nota presos a cada insumo. Com preço ou nota, a troca só
acontece com `--confirmar <SKU de hoje>`, que pode repetir. A ligação da nota vai junto com o código.

Não mexe em unidade-base, custo, conversão de compra nem GTIN — esses são outros
WPs, e todos assumem que a lista está certa. Idempotente.

**Duas ordens de problema, e elas não param igual.** *Recusa* diz que a tabela
está errada (dois insumos no mesmo endereço, alvo que já é produto vendável) e aí
**nada** é gravado. *Impedimento* diz que o mundo trava uma frente: ela para
nomeada e o resto segue.

⚠️ **O ledger é o impedimento vivo.** `Move` recusa `delete()`/`update()` e a FK
para o quant é `PROTECT`, então o quant de um insumo que teve qualquer movimento
— nem que seja o saldo de abertura do seed — **não sai do banco**. É o que segura
o insumo órfão `AGUA`: para ele sair de verdade o caminho é o `seed --flush`, e
reseed pede a palavra do dono.

A varredura de colisão olha `unique_together` e `UniqueConstraint`, e não só
`unique=True`, porque `unique_quant_coordinate` é
`(sku, position, target_date, batch)` com `NULLS NOT DISTINCT`: dois insumos no
mesmo depósito com `target_date` nulo colidem de verdade. Foi isso que travou o
`AGUA-FILTRADA → AGUA` enquanto esse par existiu — ele saiu da tabela em 23/09,
por decisão do dono.

⚠️ **O `seed.py` é a FONTE da lista.** Renomear só no banco é meia correção: o
próximo reseed recria o nome antigo. O relatório conta as ocorrências no código e
cobra; quem as troca é o commit.

---


### purge_synthetic_data

Passo "Dia D · dados" do [cutover](../runbooks/go-live-cutover.md) (D-029: a
loja vira produção no próprio app, no mesmo banco). Apaga pedidos, pagamentos,
clientes e suas contas, turnos e livro-caixa, produção, estoque, conversas e o
marketing de ensaio; mantém catálogo, preços, fichas, insumos, fornecedores,
canais, regras, Shop, operadores (com PIN e 2FA), terminais, estações pareadas e
o histórico real do Yooga.

```bash
python manage.py purge_synthetic_data                                    # ensaio: executa, mede e desfaz
python manage.py purge_synthetic_data --json relatorio.json              # o relatório inteiro, por tabela
python manage.py purge_synthetic_data --apply --confirm-database shopman # grava
```

A política mora em `config/synthetic_purge.py` (`POLICY`): **todo** modelo tem
destino e motivo. Modelo novo sem linha, ou cadastro que aponta por FK para
tabela que vai ser apagada, faz o comando recusar antes de tocar em qualquer
coisa. Uma transação só; antes de terminar, as constraints são conferidas e a
contagem de cada tabela mantida tem de bater com a de antes, ou tudo é
desfeito. O `--apply` recusa com a política do go-live armada
(`SHOPMAN_GO_LIVE`/tag `go-live-v1`) ou com `SHOPMAN_ENVIRONMENT=production`.
Idempotente. O estoque fica zerado e **rastreado**: cada SKU que tinha saldo
volta com saldo zero, sem movimento, na posição onde estava (o Stockman lê SKU
sem saldo nenhum como "não rastreado", sempre disponível). Depois: inventário de
abertura, `refresh_bi_daily_series --all` e o `compute_product_affinity` do worker.

---


### calibrate_conversions

Lista as equivalências **aproximadas** que ninguém pesou, e grava a pesagem da
casa. Pedido dele em 24/09/2026, ao perguntar o peso da folha de louro fresca —
que fonte nenhuma sabe dizer.

```bash
python manage.py calibrate_conversions                          # o que falta
python manage.py calibrate_conversions --weigh OVOS:ovos=0.058  # ensaio
python manage.py calibrate_conversions --weigh OVOS:ovos=0.058 --apply
```

**O buraco que ele fecha.** A ADR-024 separa três tipos de conversão, e só a
aproximada carrega incerteza — "1 ovo ≈ 50 g", "1 limão ≈ 100 g". O `kind` diz
que a incerteza existe; não diz **quanto** dela. Até aqui, o ovo a 50 g estava no
banco exatamente como estaria um número que a casa tivesse pesado, e ninguém
sabia qual calibrar primeiro. A procedência da salsicha estava escrita — em
comentário do `seed`, onde tela nenhuma lê.

`MaterialConversion.source` passa a dizer de onde veio o número: lida na nota ·
declarada pelo dono · **pesada na casa** · estimativa. Vazio conta como pendente
de propósito, porque o silêncio de hoje é de fator que ninguém sabe de onde veio.

⚠️ **Conversão convencionada não entra**: "1 saco = 25 kg" é contrato do
fornecedor, não equivalência física — calibrar ali seria duvidar da nota, e o
conserto de uma embalagem que mudou é corrigir a embalagem.

O gesto: **pesar dez e dividir por dez**. A média de dez erra menos que a de um,
e é o que o fator representa.

---


### apply_search_presence

Leva a presença de busca da Nelson a um banco que já existe: textos de busca e
dados do negócio (Admin → Busca e compartilhamento), perfis reais da marca em
`Shop.social_links` e a FAQ inicial (`FAQEntry`). É a MESMA fonte que o `seed`
grava num banco novo.

```bash
python manage.py apply_search_presence            # só mostra o que faria
python manage.py apply_search_presence --apply    # grava
```

Só preenche campo de busca **vazio**, só cria pergunta que **não existe** (casa
pela `ref`) e só acrescenta perfil que **falta**; tira o link de exemplo
(`example`). Toda pergunta nasce como **rascunho**: a copy pública espera o aval
do dono, que é bloqueio de go-live (`config/public_copy_review.py`, check
`production.public_copy_review` do `make production-readiness`). **Não** mexe em horário,
endereço, coordenadas, preço nem catálogo. Idempotente.

---


### relocate_product_images

Conserto do dado que o check `catalog.product_image_host` do `make
production-readiness` reprova: foto de produto fora do host dedicado
(`SHOPMAN_PRODUCT_IMAGE_BASE`, hoje `https://img.nelsonboulangerie.com.br/products`).

```bash
python manage.py relocate_product_images            # relatório (não escreve)
python manage.py relocate_product_images --apply    # grava
```

O destino de cada foto vem, nesta ordem, de `config/product_photos.py`
(`HOSTED_PHOTOS`, SKU → arquivo em `surfaces/storefront-nuxt/public/img/products/`)
ou, para foto da casa servida por um host de site (`.../img/products/<arquivo>`),
do mesmo arquivo no host dedicado (foto principal e galeria). Cada destino é
conferido no host (HEAD 200, `image/*`) antes de gravar; o que não responde fica
como está. O que não tem destino (o placeholder do Unsplash sem foto da casa) sai
no relatório com o SKU e não é apagado: sem foto o produto sai dos canais remotos,
e isso é decisão do dono. Idempotente; grava com histórico (`simple_history`).

Foto nova entra por `scripts/import_product_photo.py <SKU> <arquivo ou URL>`
(receita da casa: quadrado, 1200 px, webp q80, sem EXIF; recusa sobrescrever,
porque o host serve com cache imutável), mais a linha em `HOSTED_PHOTOS` no mesmo
PR. O `seed` lê a mesma tabela. Depois do deploy, `--apply` no banco vivo.

---


### refresh_seed_dates

Re-ancora um banco **semeado** em hoje, sem reseed e sem tocar na história —
o antídoto para o ambiente de QA envelhecido (26/08: alpha com insumo zerado,
409 `material_shortage` em todo finish, nenhuma fornada do dia).

```bash
python manage.py refresh_seed_dates            # só mostra o que faria
python manage.py refresh_seed_dates --apply    # executa
```

Uma âncora de relógio (`timezone.localdate()`), lida uma vez. Repõe **até o
alvo, só o delta**: despensa de insumos (`material_opening_targets()`, a mesma
fonte do seed), mise en place, vitrine e lotes de "sobra de ontem"; avança
feriados que ficaram no passado; cancela (VOID) fornadas planejadas
seed/refresh que apodreceram e planta o horizonte planejado de hoje a +7 no
`PRODUCTION_PLAN` calibrado, com `production_changed` para os dias futuros
virarem estoque planejado. **Não** apaga história, **não** recria a narrativa
demo do dia e **recusa `SHOPMAN_ENVIRONMENT=production` sem flag de override**.
Idempotente: a segunda passada no mesmo dia responde "Nada a fazer".

### qa_scenarios

Arma os estados de **disponibilidade da vitrine** num banco já semeado, para QA
manual. O perfil `qa` do `seed` já nasce com eles, mas chegar lá custa
`seed --flush`; e o alpha roda o perfil `demo`, em que todo produto tem estoque
— então o "Avise-me" não tinha como aparecer na tela para ser testado.

```bash
python manage.py qa_scenarios                     # relatório (não escreve)
python manage.py qa_scenarios --arm               # arma todos os cenários
python manage.py qa_scenarios --arm sold_out      # arma só um
python manage.py qa_scenarios --arm sold_out=TRADI # ... num SKU escolhido
python manage.py qa_scenarios --restock TRADI     # repõe → dispara o "Avise-me"
python manage.py qa_scenarios --reset             # devolve tudo ao alvo do seed
python manage.py qa_scenarios --reset TRADI       # ... incluindo um SKU pausado à mão
```

| Estado | Como | O que aparece na loja |
|--------|------|-----------------------|
| `sold_out` | sem pronto, sem plano | "Indisponível" + sino **"Avise quando voltar"** |
| `low_stock` | 2 prontos (limiar 5) | badge "Últimas unidades", ainda vende |
| `planned` | sem pronto hoje, fornada amanhã | indisponível hoje, orderável ao escolher data futura |
| `paused` | `Product.is_sellable=False` | aparece, não vende, **sem** sino |
| `paused_channel` | `ListingItem.is_sellable=False` na vitrine `web` | pausado só na loja; segue vendável no PDV |

Os estados são armados pela **mesma função** que o perfil `qa` usa
(`seed.apply_storefront_state`) — o cenário testado à mão é o cenário que a
suíte afirma. O relatório fecha toda execução — sobre os SKUs padrão **e** sobre o que aquela
execução mirou —, com a coluna "amanhã" separando `sold_out` de `planned` (os
dois são `unavailable` com zero pronto) e a lista de avisos pendentes com
telefone mascarado. O `--reset` reencontra sozinho todo SKU que o comando já
mexeu (rastro no `reason` do `Move`); só a **pausa** precisa do SKU nomeado,
porque pausar não gera movimento de estoque.

⚠️ `--restock` é um `Move` de entrada de verdade, igual ao que a fornada faz:
**quem estiver inscrito recebe a mensagem no telefone que informou**. É esse o
teste; só não use com número de terceiro. Recusa
`SHOPMAN_ENVIRONMENT=production` sem flag de override.

### sweep_orphan_holds

**App:** `shopman.shop`
**Arquivo:** `shopman/shop/management/commands/sweep_orphan_holds.py`

Backstop para holds INDEFINIDOS (`expires_at IS NULL` — planejados/demanda, AVAILABILITY-PLAN §8),
que nunca caem no `release_expired_holds`. Libera, com `OperatorAlert`, holds cuja referência é
sessão sem Session aberta (morta/committed/deletada) ou cuja `target_date` já passou. Nunca toca
reservas de produção (`purpose=workorder`) nem holds adotados por pedido (`order:<ref>`).
Roda no ciclo do `maintenance_worker`, entre `cleanup_stale_sessions` e `cleanup_stale_planning`.

| Flag | Default | Descrição |
|------|---------|-----------|
| `--dry-run` | — | Lista os holds candidatos sem liberar |

```bash
python manage.py sweep_orphan_holds --dry-run
python manage.py sweep_orphan_holds
```

---

### repair_corrupted_tags

**App:** `shopman.shop`
**Arquivo:** `shopman/shop/management/commands/repair_corrupted_tags.py`

Até 13/10/2026 o campo de etiquetas do Admin (palavras-chave do Produto, etiquetas do Cliente)
mostrava o repr da lista (`[<Tag: pao>, <Tag: hamburger>]`) e cada save sem mexer gravava esse
texto de volta, quebrado na vírgula. O comando acha as etiquetas corrompidas (`<Tag: `,
`<CustomerTag: ` ou `[]`), tira as camadas de repr até sobrar o nome, religa o objeto à etiqueta
limpa (reusando a que existe), solta a ligação quando não sobra nome e apaga a corrompida.
Cobre `taggit.Tag` e `guestman.CustomerTag`. Idempotente.

| Flag | Default | Descrição |
|------|---------|-----------|
| `--apply` | — | Grava a correção. Sem ela, só relata (dry-run) |

```bash
python manage.py repair_corrupted_tags
python manage.py repair_corrupted_tags --apply
```

---

### relocate_resale_stock

**App:** `shopman.shop`
**Arquivo:** `shopman/shop/management/commands/relocate_resale_stock.py`

Para cada SKU de revenda (à venda e não produzido aqui), transfere o saldo PRESENTE e livre que
está numa posição que não vende para a posição de recebimento da revenda
(`shop/services/receiving_position.py`, padrão `vitrine`), com `Move.kind=TRANSFER`. Conserta o
que o recebimento antigo (posição padrão `massa`) e o saldo de abertura do seed (`deposito`)
deixaram fora da venda. Estoque planejado e reservado não é mexido. Idempotente.

| Flag | Default | Descrição |
|------|---------|-----------|
| `--apply` | — | Transfere. Sem isto, só mostra o que moveria |

```bash
python manage.py relocate_resale_stock
python manage.py relocate_resale_stock --apply
```

---

### sweep_dead_production_stock

**App:** `shopman.shop`
**Arquivo:** `shopman/shop/management/commands/sweep_dead_production_stock.py`

Zera pelo ledger (`stock.adjust`, nunca delete) quants em posição de PROCESSO (ou lote
`started`) com `target_date` vencida cuja WorkOrder está MORTA — void com o ajuste do handler
falho, ou quant órfão sem WO. Esse resíduo conta como `in_production` no `total_promisable`
(estoque fantasma prometido ao cliente até a shelf-life vencer). A janela é "WO morta", nunca
idade: quant de WO viva (planned/started) é matéria de finish tardio e quem cobra é o alerta
`production_unfinished`; quant de WO `finished` com o ledger aberto é território do
`sweep_unrealized_production`; quant com hold ativo espera os liberadores de hold. Roda no
ciclo do `maintenance_worker`, logo depois do `sweep_unrealized_production`.

| Flag | Default | Descrição |
|------|---------|-----------|
| `--dry-run` | — | Lista os quants que seriam zerados sem escrever no ledger |

```bash
python manage.py sweep_dead_production_stock --dry-run
python manage.py sweep_dead_production_stock
```

---

### load_crafting_demo

**App:** `shopman.craftsman`
**Arquivo:** `packages/craftsman/shopman/craftsman/management/commands/load_crafting_demo.py`

Cria dados de demonstração para produção: 4 receitas de padaria (croissant, pão francês, baguette, brioche) com BOM de ingredientes e work orders distribuídas em 10 dias.

| Flag | Default | Descrição |
|------|---------|-----------|
| `--clear` | — | Limpa dados existentes antes de carregar |

```bash
# Carregar dados demo
python manage.py load_crafting_demo

# Limpar e recarregar
python manage.py load_crafting_demo --clear
```

---

### convert_material_base_unit

Troca a **unidade-base** de um insumo num banco já povoado e reexpressa, na mesma
transação, tudo que conta aquele insumo: ledger (`Move`, `Quant`), reservas, alertas de
mínimo, fichas técnicas, o BOM congelado das fornadas **abertas**, o mínimo do Compras e o
custo por fornecedor. Fecha deixando a unidade antiga cadastrada como `MaterialConversion`,
para a nota fiscal seguinte não travar (ADR-024 R4).

**Ensaio por padrão** (como o `refresh_seed_dates`): sem `--apply` ele só relata.

```bash
python manage.py convert_material_base_unit LEITE AZEITE --to kg              # ensaio
python manage.py convert_material_base_unit LEITE AZEITE --to kg --apply      # executa
python manage.py convert_material_base_unit AGUA-FILTRADA --to kg --apply --no-bridge
```

O fator sai da física (`shopman.utils.units`) quando a dimensão é a mesma, e da
`density_g_per_ml` declarada no cadastro quando atravessa volume↔massa. **Sem densidade
declarada ele recusa**, nomeando o que cadastrar; contagem não atravessa nunca. É genérico:
não conhece SKU da Nelson nem tem tabela de densidade embutida.

`--no-bridge` converte sem deixar a conversão para trás. É para insumo que **não entra por
nota** (água de torneira): a ponte só viraria anotação sem informação na tela de separação.

O que ele deliberadamente **não** reescreve, e anuncia a cada rodada: item de fornada já
concluída, a prova de conversão no `Move.metadata`, a `RecipeVersion` publicada do livro de
receitas, o snapshot do `DayClosing` e os `params` de regra. História não se reescreve.

⚠️ **Depois de rodar, re-exporte o cofre** (`export_backup`): uma planilha anterior
reimportada escreve a unidade antiga por cima, e como ela reverte cadastro e ficha juntos,
os dois voltam a concordar e nada grita — só o saldo fica errado. Ver
[WP-BASE-UNIT-LIQUIDS-KG](../plans/completed/WP-BASE-UNIT-LIQUIDS-KG.md).

### rewrite_recipe_per_unit

Reexpressa por unidade, num banco já povoado, a ficha de produto que **rende unidade**:
`batch_size` vira `1` e cada quantidade é dividida pelo rendimento antigo. A baguete deixa
de dizer "7 kg de Massa Tradição rendem 25 un" e passa a dizer "0,280 kg rendem 1 un"
(WP-FICHA-DE-PRODUTO-E-PROMESSA §A). O `seed` já nasce assim; este comando é o mesmo gesto
onde o dado já está gravado.

**É reexpressão, não mudança**: o consumo é `quantidade ÷ batch_size × quantidade do item`,
e dividir os dois lados pelo mesmo número não mexe na razão. Nenhum movimento de estoque
nasce daqui. **Ensaio por padrão**; sem `--apply` ele só relata.

```bash
python manage.py rewrite_recipe_per_unit                    # ensaio, todas
python manage.py rewrite_recipe_per_unit --apply            # executa
python manage.py rewrite_recipe_per_unit baguete --apply    # só uma ficha
```

A régua é o que a ficha **rende**, declarado (catálogo ou `meta["output_unit"]`): rende
unidade, é produto e vira por unidade; rende massa, é fórmula e não se toca — 1 kg de Massa
Tradição não é "uma" de nada. Ficha já com `batch_size = 1` é pulada, então rodar duas vezes
é inofensivo. Linha que arredondaria a zero em três casas **recusa a rodada inteira**,
nomeando a ficha.

Não toca fornada concluída (história) nem fornada aberta: o `meta["_recipe_snapshot"]`
congela rendimento e itens JUNTOS, então a razão dela já é coerente. A exceção é o snapshot
com itens e **sem** rendimento, que cairia na ficha viva: nesse o comando grava o rendimento
de agora, preservando a pesagem. Fecha relatando as `RecipeVersion` publicadas que ainda
falam o rendimento de lote — republicar uma delas reescreveria a ficha de volta.

### bootstrap_recipe_book

Percorre as `Recipe` (fichas de execução) e cria, para cada uma que ainda não tem, uma
`RecipeEntry` com a versão 1 **publicada** e `source.kind="ficha"` — o inventário das
fichas que já existem (ADR-027). Ordem por dependência (partes antes das massas que as
usam). **Não escreve na `Recipe`**.

A fórmula de quem **rende massa** nasce na forma base: partes com ficha própria (levain,
pasta autolisada, yudane) são dissolvidas e sua farinha entra na soma. Quem **rende
unidade** não dissolve nada: a ficha da peça já diz o que entra numa peça, e dissolver ali
inventaria uma fórmula que ela nunca declarou — a baguete é "280 g de Massa Tradição", não
farinha, água e levain. Sem farinha própria, a âncora é a massa total e a lente de padaria
não aparece.

```bash
python manage.py bootstrap_recipe_book             # cria o que falta
python manage.py bootstrap_recipe_book --dry-run   # só conta
```

Idempotente: entry com o mesmo `ref` é pulada. O `seed` chama isto no fim das receitas.

### import_recipe_versions

Cria, a partir de um arquivo JSON passado por caminho, uma `RecipeVersion` nova em cada
`RecipeEntry` existente (`create_version`), com `source.kind="import"`, `origin` = o bloco
como está na planilha, fórmula em grama, `steps` vazio e o `label` do arquivo. Os valores
**não** moram no repositório: o arquivo é gerado na hora a partir da planilha do dono e
apagado depois (WP-RECEITAS-DO-DONO §C.7). Linha que é parte (o levain) entra em `parts`,
e o que ela carrega entra na base pela composição da parte. `autolyse` passa toda a farinha
da mistura final pela pasta autolisada só quando a conta fecha exata e cabe na água da
planilha; senão a receita fica em rascunho e o motivo é dito.

```bash
python manage.py import_recipe_versions receitas.json                      # só o plano
python manage.py import_recipe_versions receitas.json --apply              # grava rascunhos
python manage.py import_recipe_versions receitas.json --apply --publish    # publica, parte antes da massa
```

Idempotente: rascunho igual é reaproveitado; versão igual já publicada é pulada. A versão
publicada antes fica "Substituída". O formato do arquivo está na docstring do comando.

### export_recipe_book_schema

Renderiza as dataclasses de `shopman/backstage/projections/recipe_book.py` em
`surfaces/production-nuxt/app/generated/recipeBookContract.ts`. Mesmo padrão do
`export_production_schema`; o teste de deriva `test_recipe_book_schema_export` falha
quando o arquivo gerado está velho.

```bash
python manage.py export_recipe_book_schema
```

### process_directives

**App:** `shopman.orderman`
**Arquivo:** `packages/orderman/shopman/orderman/management/commands/process_directives.py`

Processa directives enfileiradas usando os handlers registrados. Implementa row-level locking (`skip_locked`), retry com backoff exponencial, e reaping de directives "stuck".

| Flag | Default | Descrição |
|------|---------|-----------|
| `--topic` | *(todos)* | Tópico específico para processar (repetível) |
| `--limit` | `50` | Máx. directives por execução |
| `--watch` | — | Modo contínuo (loop simples) |
| `--interval` | `2` | Segundos entre iterações no modo watch |
| `--max-attempts` | `5` | Máx. tentativas antes de marcar como falha |
| `--reap-timeout` | `10` | Minutos para considerar directive "stuck" |

```bash
# Processar uma vez
python manage.py process_directives

# Modo worker contínuo
python manage.py process_directives --watch

# Processar apenas stock e payment
python manage.py process_directives --topic stock.hold --topic payment.capture

# Worker com configuração customizada
python manage.py process_directives --watch --interval 5 --limit 100 --max-attempts 3
```

**Veja também:** [ADR-003 — Directives sem Celery](../decisions/adr-003-directives-sem-celery.md)

---

### bootstrap_whatsapp_channel

**App:** `config`
**Arquivo:** `config/management/commands/bootstrap_whatsapp_channel.py`

Põe de pé, no banco vivo, o canal de venda dos pedidos do [concierge de WhatsApp](../guides/whatsapp-concierge.md):
`Channel` ref `whatsapp`, com a definição que o descritor da Instância declara (`SHOPMAN_INSTANCE_DESCRIPTOR`,
item `whatsapp` de `bootstrap.channels`; sem config própria no comando), e a vitrine `whatsapp`
**espelhando** a da loja online pelo ponteiro `pricing.listing_from` (`shop/services/listing_mirror.py`).
Idempotente: cria o que falta e só preenche chave de config que falta. Canal desligado continua
desligado (o release não reabre o que alguém fechou). Alinha a
vitrine uma vez (item que só o WhatsApp tinha sai, preço diferente vira o do site); dali em diante cada
mudança no site chega ao WhatsApp sozinha, sem rodar nada. `pricing.listing_from = ""` gravado no canal
mantém vitrine própria (chave presente não é tocada). Instância que não declara o canal: nada a fazer.
Roda no release do alpha. `--dry-run` mostra o plano.

```bash
python manage.py bootstrap_whatsapp_channel
```

**Veja também:** [WHATSAPP-CONCIERGE-PLAN](../plans/WHATSAPP-CONCIERGE-PLAN.md)

---

### efi_webhook

**App:** `shopman.shop`
**Arquivo:** `shopman/shop/management/commands/efi_webhook.py`

O webhook do Pix é cadastrado **por chave** na Efí, fora do banco e fora do spec. Este comando
consulta o cadastrado (`GET /v2/webhook/:chave`) e, se divergir da URL canônica, cadastra
(`PUT`, com `x-skip-mtls-checking: true`, porque a DO não faz mTLS) e relê para confirmar.
Só age quando o adapter efetivo do Pix é a Efí. URL canônica:
`https://<SHOPMAN_OPERATOR_API_HOST>/api/webhooks/efi/pix/?token=<EFI_WEBHOOK_TOKEN>&ignorar=`
— o `&ignorar=` absorve o `/pix` que a Efí acrescenta ao fim da URL (sem ele o acréscimo cairia
dentro do token e todo webhook voltaria 401). O token nunca sai inteiro na saída.

Roda no job `release` do alpha com `--soft`: falha aparece no log do release e no Sentry, sem
derrubar o deploy. Rotacionar o `EFI_WEBHOOK_TOKEN` basta: o próximo release recadastra.

```bash
python manage.py efi_webhook            # confere e cadastra se divergir
python manage.py efi_webhook --check    # só confere (sai com erro se divergir)
python manage.py efi_webhook --soft     # erro visível sem código de saída
```

---

### migration_safety

A trava entre o deploy e o `migrate`. Roda no job `release` (PRE_DEPLOY),
**antes** do `migrate --noinput`, e lê o mesmo plano que o `migrate` vai
executar: quantas migrações estão pendentes neste banco e quais delas contêm
operação destrutiva (`RemoveField`, `DeleteModel`, `RenameField`,
`RenameModel`, `AlterField` — a lista do ADR-015).

```bash
python manage.py migration_safety            # trava (sai != 0 quando recusa)
python manage.py migration_safety --report   # só relata; nunca recusa
python manage.py migration_safety --json     # saída legível por máquina
python manage.py migration_safety --database <alias>
```

Recusa o deploy em três situações, todas fechadas:

- banco à frente do código, antes e depois do go-live: o banco já aplicou
  migração que o código deste deploy não conhece (rollback por cima de
  migração) e não há confirmação recente em `SHOPMAN_DB_AHEAD_ACK` (instante
  ISO 8601 com fuso, válido 24 h). Linha velha abaixo do maior número do código
  (história de squash) não conta;
- política do ADR-015 armada **e** migração destrutiva pendente **e**
  `SHOPMAN_MIGRATION_BACKUP_REF` vazia — migração destrutiva não tem rollback
  barato, e o ponto de restauração precisa estar anotado antes, não depois;
- não foi possível ler o plano de migração — um portão que não enxerga recusa,
  em vez de dizer "pode passar".

A política é armada por `SHOPMAN_GO_LIVE` (o ambiente de deploy; a imagem não
carrega o `.git`), pela tag `go-live-v1` no repositório local (dev/CI) ou à
força por `SHOPMAN_ADR015_FORCE=1`/`0`. **Antes do go-live a trava só relata**,
marcando cada destrutiva no log do release.

Não roda system checks de propósito: ele executa antes do `migrate`, quando uma
tabela nova ainda não existe, e vários checks do Shopman consultam o banco. O
`check --deploy` do release job continua rodando, logo antes, no comando dele.

Atalhos de leitura, contra o banco de `DATABASE_URL`:

```bash
DATABASE_URL='postgresql://…' make migrations-pending   # o que o próximo deploy vai migrar
DATABASE_URL='postgresql://…' make migrations-plan      # o plano inteiro (showmigrations --plan)
```

Procedimento humano — como anotar o ponto de restauração, como ensaiar um
restore e quanto custa: [`docs/runbooks/backup-e-restore.md`](../runbooks/backup-e-restore.md).

### cleanup_idempotency_keys

**App:** `shopman.orderman`
**Arquivo:** `packages/orderman/shopman/orderman/management/commands/cleanup_idempotency_keys.py`

Remove IdempotencyKeys expiradas ou antigas. Limpa 3 categorias: keys com `expires_at` passado, keys antigas (done/failed), e opcionalmente keys "in_progress" órfãs (> 1h).

| Flag | Default | Descrição |
|------|---------|-----------|
| `--days` | `7` | Remove keys mais antigas que N dias |
| `--dry-run` | — | Mostra o que seria removido |
| `--include-in-progress` | — | Inclui keys "in_progress" órfãs (> 1h) |

```bash
# Preview
python manage.py cleanup_idempotency_keys --dry-run

# Cleanup padrão (7 dias)
python manage.py cleanup_idempotency_keys

# Cleanup agressivo incluindo keys órfãs
python manage.py cleanup_idempotency_keys --days 3 --include-in-progress
```

**Recomendação:** Executar via cron diariamente.

---

### prune_unbacked_login_identifiers

**App:** `shopman.guestman.contrib.identifiers` (app label: `customer_identifiers`)
**Arquivo:** `packages/guestman/shopman/guestman/contrib/identifiers/management/commands/prune_unbacked_login_identifiers.py`

Acha o `CustomerIdentifier` de telefone, WhatsApp ou e-mail cujo cadastro não tem mais nenhum `ContactPoint` da mesma família com o mesmo valor. Até o A4-1, a troca de número ou de e-mail deixava essa sobra, e o porto de identidade a lê: o valor antigo abria a conta por OTP. Desde a correção, o `post_delete` do contato apaga o identificador no mesmo ato; este comando limpa o que já existia. Sem flag só lista (cadastro, tipo, valor mascarado); `--apply` apaga. Num ambiente com dado real, o `--apply` é decisão de quem responde por ele.

```bash
python manage.py prune_unbacked_login_identifiers          # lista
python manage.py prune_unbacked_login_identifiers --apply  # apaga
```

### customers_cleanup

**App:** `shopman.guestman` (app label: `guestman`)
**Arquivo:** `packages/guestman/shopman/guestman/management/commands/customers_cleanup.py`

Remove ProcessedEvent mais antigos que o threshold configurado (`GUESTMAN.EVENT_CLEANUP_DAYS`, default 90 dias).

| Flag | Default | Descrição |
|------|---------|-----------|
| `--days` | *(da config)* | Override do threshold em dias |
| `--dry-run` | — | Mostra quantos eventos seriam removidos |

```bash
# Preview com default da config
python manage.py customers_cleanup --dry-run

# Cleanup com threshold custom
python manage.py customers_cleanup --days 30
```

**Recomendação:** Executar via cron semanalmente.

---

### auth_cleanup

**App:** `shopman.doorman` (app label: `doorman`)
**Arquivo:** `packages/doorman/shopman/doorman/management/commands/auth_cleanup.py`

Limpa artefatos de autenticação expirados: AccessLinks, VerificationCodes e TrustedDevices.

| Flag | Default | Descrição |
|------|---------|-----------|
| `--dry-run` | — | Mostra o que seria removido |

```bash
# Preview
python manage.py auth_cleanup --dry-run

# Cleanup padrão
python manage.py auth_cleanup
```

O prazo de sete dias da política R10 é fixo no comando e não recebe override.

**Recomendação:** Executar via cron diariamente.

---

### purge_consent_ip

**App:** `shopman.guestman` (app label: `guestman`)
**Arquivo:** `packages/guestman/shopman/guestman/management/commands/purge_consent_ip.py`

Aplica o prazo R11 da [matriz de retenção](../governance/data-retention-schedule.md)
à prova de consentimento: apaga só o IP bruto coletado há mais do que o prazo.
Finalidade, versão e texto apresentados, hashes, decisão, origem e instante
continuam — a prova segue demonstrando a escolha, só sem o IP.

O prazo conta da **coleta**: na trilha, o `occurred_at` do evento; na situação
atual, o do evento que ela aponta (`last_event_ref`), com `updated_at` como
segunda porta para linha legada sem evento. O `data_retention` conta R11 pelo
mesmo serviço, então o inventário e o comando dão o mesmo número.

| Flag | Default | Descrição |
|------|---------|-----------|
| `--days` | `SHOPMAN_CONSENT_IP_RETENTION_DAYS` (`90`) | Prazo do IP; sempre entre 1 e 90 (acima de 90 vira 90) |
| `--apply` | — | Apaga de fato. Sem ela o comando só conta e não altera nada |

```bash
# Simulação (padrão): só contagens, sem dado pessoal na saída
python manage.py purge_consent_ip

# Apagar — em produção, só com a palavra do dono (gate humano de R11)
python manage.py purge_consent_ip --apply
```

**Não é agendado.** Fica fora do `maintenance_worker` de propósito: a página
pública de privacidade diz que hoje nada é apagado sozinho. Agendar pede
decisão do dono e, antes, a nova versão da página.

---

### recalculate_customer_insights

O `CustomerInsight` é recalculado no `customer.ensure` de **cada pedido**, então quem
compra está sempre em dia. Quem **parou** de comprar não dispara nada — e ficava
congelado no dia da última visita. Esta varredura existe só para isso.

O que envelhece sozinho é apenas a parte derivada de recência
(`days_since_last_order`, `churn_risk`, `rfm_segment`). Contagem, ticket médio e
favorito só mudam com pedido novo, e esse caminho já está coberto.

**Cadência: 1x/dia, de madrugada.** A escada de recência do RFM é 7/30/90/180 dias
(`guestman/contrib/insights/conf.py`); nada se move em menos de um dia-calendário.

```bash
python manage.py recalculate_customer_insights            # varredura do ciclo
python manage.py recalculate_customer_insights --force    # ignora a janela
python manage.py recalculate_customer_insights --dry-run  # só conta os vencidos
python manage.py recalculate_customer_insights --all      # base inteira (backfill manual)
```

`--all` **recusa** `--dry-run`: `recalculate_all` não tem ensaio, e deixar o par passar
recalcularia a base inteira em silêncio para quem só queria contar.

Roda no `maintenance_worker`, depois do `check_directive_health`. Está no ciclo de 5
min mas **não trabalha a cada 5 min**: carrega a própria janela (03h–05h local) e o
próprio teto de lote (200 por execução). Três decisões valem registro:

- **Cliente sem nenhum pedido fica de fora.** Sem pedido não há recência para
  envelhecer. E sem pedido não há segmento: o próprio `InsightService.recalculate`
  grava `rfm_segment` vazio (e R/F/M e `churn_risk` nulos) para quem nunca comprou,
  então nenhum caminho, `--all` incluído, carimba "Perdido" nele. Para dar insight a
  cliente importado, use `--all` (ou a ação do CustomerAdmin).
- **Teto de lote porque o worker é serial.** Varrer a base inteira num ciclo atrasaria
  `reconcile_payments` e tudo atrás dela. A janela de 2h drena o resto, do insight mais
  velho para o mais novo.
- **A marca d'água é o próprio dado.** `calculated_at` é `auto_now`, então "quem está
  vencido" é uma query — não há estado novo para guardar nem para desincronizar, e noite
  perdida por worker fora do ar se resolve na noite seguinte.

---

### reconcile_payments

**App:** `shopman.shop`
**Arquivo:** `shopman/shop/management/commands/reconcile_payments.py`

Reconcilia pedidos `new`/`accepted` antigos com `PaymentIntent` quando o
webhook pode ter sido perdido. E idempotente e deve ser rodado primeiro em
`--dry-run` durante incidente.

| Flag | Default | Descrição |
|------|---------|-----------|
| `--since` | `2h` | Considera pedidos criados antes de N tempo (`30m`, `4h`, `1d`) |
| `--dry-run` | — | Lista a acao sem executar transicao |

```bash
# Preview seguro
python manage.py reconcile_payments --since=4h --dry-run

# Executar reconciliacao apos validar gateway/dry-run
python manage.py reconcile_payments --since=4h
```

**Veja também:** [runbook de pedido pago sem confirmacao](../runbooks/pedido-pago-sem-confirmacao.md).

---

### reconcile_user_notifications

**App:** `shopman.backstage`
**Arquivo:** `shopman/backstage/management/commands/reconcile_user_notifications.py`

Para toda caixa com alerta pessoal ativo, compara o alerta com a condição de
origem (anúncio em revisão, ticket da Cozinha, revisão de qualidade, segundo
controle do Marketing) e fecha o que já não vale. Cada produtor fecha o próprio
alerta no caminho feliz; isto é a rede para o signal que falhou. Antes era a
leitura do sino (GET da caixa) que fazia esta conferência, e leitura não produz
efeito. Roda no `maintenance_worker`, depois do `check_directive_health`.
Idempotente, sem flags.

```bash
python manage.py reconcile_user_notifications
```

---

### courier_machine_probe

**App:** `shopman.shop`
**Arquivo:** `shopman/shop/management/commands/courier_machine_probe.py`

Sonda de homologação da TaOn (Machine). Sem `--write` só faz `GET`: lê a conta
(webhooks, categorias, se a mesma API Key abre a v2), uma corrida pelas vias da v1
e da v2 (`--ride`, `--recent`), cota com paradas para achar o separador de
`latlng_paradas` (`--stop=`) e lista as corridas abertas há pouco (`--window`). O
laudo mostra formato e não conteúdo: nome, telefone, CPF, placa, endereço,
coordenada e código de confirmação saem mascarados. As quatro sondas que escrevem
(`--cancel`, `--attach`, `--remove-stop`, `--boost`) pedem `--write`, uma corrida
só e o mesmo id em `--confirm`. Usa a credencial que o adaptador já lê. Roteiro em
[courier-machine-homologacao](../runbooks/courier-machine-homologacao.md).

```bash
python manage.py courier_machine_probe --recent 3 --out /tmp/taon-laudo.txt
make taon-probe homolog=1 args='--ride <id>'   # homologação: pergunta as credenciais no terminal
```

---

### fiscal_audit_catalog

**App:** `shopman.shop`
**Arquivo:** `shopman/shop/management/commands/fiscal_audit_catalog.py`

Responde "quais vendáveis publicados estão fiscalmente incompletos?" — a pergunta
que precisa de resposta **antes** do primeiro dia de emissão obrigatória, e não a
cada nota recusada pela SEFAZ. Varre os produtos publicados+vendáveis em vitrine
ativa de canal de venda (`commerce_policy=order`) e valida a classificação pela
mesma função que o porteiro de publicação e o builder de itens usam
(`shopman.fiscalman.classification.validate_for_emission`): perfil + NCM de 8
dígitos, CEST obrigatório na revenda com ST.

Só lê. Não depende de adapter fiscal nem da chave
`SHOPMAN_FISCAL_REQUIRE_CLASSIFICATION_ON_PUBLISH` — serve justamente para saber
o que aconteceria ao ligar a chave na virada do go-live.

| Flag | Default | Descrição |
|------|---------|-----------|
| `--json` | — | Saída em JSON: `channels`, `ready_to_enforce` (o veredito) e `incomplete` com os erros |
| `--strict` | — | Exit code 1 quando o catálogo não estiver pronto (gate de deploy/CI) |

`--strict` é o **pré-requisito documentado** para ligar
`SHOPMAN_FISCAL_REQUIRE_CLASSIFICATION_ON_PUBLISH`. Ele sai 1 em **duas**
situações, não uma:

1. há vendável publicado com classificação incompleta; **ou**
2. não há canal de venda ativo — a auditoria não varreu nada, logo não atesta nada.

A segunda condição existe porque só ela é satisfeita à toa: sem ela, bastaria rodar
o gate contra um banco sem canal configurado para colher um verde que não significa
"pronto para emitir". Em JSON, o mesmo veredito é `ready_to_enforce`.

```bash
# Leitura humana
python manage.py fiscal_audit_catalog

# Gate antes de ligar a emissão obrigatória
python manage.py fiscal_audit_catalog --strict
```

**Veja também:** [procedimento do flip](settings.md#ligar-o-porteiro-fiscal-do-catálogo) ·
[parametrização fiscal NFC-e](fiscal-parametrizacao-nfce.md) ·
[auditoria do catálogo (19/08)](../reports/auditoria-catalogo-fiscal-2026-08-19.md).

---

### check_catalog_visibility

**App:** `shopman.shop`
**Arquivo:** `shopman/shop/management/commands/check_catalog_visibility.py`

**Propósito:** Avisar o operador sobre o produto que sumiu do cardápio sem ninguém ter
escondido nada. O agrupamento do cardápio põe o produto no grupo de cada coleção **ativa**
e recolhe no fim quem não tem coleção **nenhuma**; quem tem só coleção **desativada** não
cabe em nenhum dos dois e some da loja inteira — publicado, na vitrine, com preço e com
estoque. A política do cardápio não muda: o comando só torna o estado visível.

A regra de detecção mora em `shopman/shop/services/catalog_visibility.py` e é a mesma que
marca a linha do produto no Gestor (`hidden_by_inactive_collection` na matriz do catálogo).

**Uso:**
```bash
python manage.py check_catalog_visibility
python manage.py check_catalog_visibility --hours 12   # janela do dedupe
python manage.py check_catalog_visibility --dry-run    # só reporta
```

**Alerta:** `catalog_hidden_by_inactive_collection` (severidade `warning`), com os SKUs
nomeados (os 8 primeiros e "e mais N") e as coleções a reativar. É alerta de **estado**, não
de evento: o dedupe é a lista de coleções presas, numa janela de 24h que conta também os
alertas já reconhecidos — um aviso enquanto o estado durar, não um por varredura. Coleção
diferente desativada é fato novo e alerta novo. Roda no `maintenance_worker`, depois do
`check_directive_health`.

---

### check_allergen_gaps

**App:** `shopman.shop`
**Arquivo:** `shopman/shop/management/commands/check_allergen_gaps.py`

Compara a lista de alérgenos de cada produto à venda com a que a ficha vigente comprova, só
para **falta**. A lista escrita à mão trava a derivação, então um insumo novo com alérgeno
não chegava ao produto. A regra mora em `shop/services/dietary_from_recipe.py::allergen_gaps`.

**Uso:**
```bash
python manage.py check_allergen_gaps         # o que o ciclo roda
python manage.py check_allergen_gaps --all   # confere todos os produtos agora
```

**Alerta:** `allergen_missing` (severidade `error`), um por produto, com o alérgeno, o insumo
que o traz e onde corrigir. A varredura inteira roda uma vez por dia; quem tem aviso aberto é
reconferido a cada ciclo, e o aviso se fecha sozinho quando a lista passa a dizer.

---

### check_ingredient_text_gaps

**App:** `shopman.shop`
**Arquivo:** `shopman/shop/management/commands/check_ingredient_text_gaps.py`

O texto de ingredientes escrito à mão trava a derivação, e a ficha podia mudar por baixo dele sem ninguém saber.
O comando compara o que a ficha diz hoje com o que ela dizia quando o texto foi visto pela última vez
(`Product.metadata["ingredients_checked"]`). Diferença de palavras não avisa; mudança da ficha avisa. A regra mora em
`shop/services/nutrition_from_recipe.py::ingredient_text_gaps`.

**Uso:**
```bash
python manage.py check_ingredient_text_gaps         # o que o ciclo roda
python manage.py check_ingredient_text_gaps --all   # confere todos os produtos agora
```

**Alerta:** `ingredients_text_outdated` (severidade `warning`), um por produto, com o que a ficha diz hoje e onde
corrigir. A varredura inteira roda uma vez por dia; quem tem aviso aberto é reconferido a cada ciclo. O aviso se fecha
sozinho quando o texto é editado ou volta a ser igual ao da ficha.

---

### check_unstocked_products

**App:** `shopman.shop`
**Arquivo:** `shopman/shop/management/commands/check_unstocked_products.py`

Item sem nenhum registro no estoque não tem limite de venda: a loja aceita qualquer quantidade e o pedido nasce sem
reserva. O comando lista os que se vendem em algum canal além do PDV. Ficam de fora o feito na hora e o de política
`demand_ok`; no pacote, conta o componente.

**Uso:**
```bash
python manage.py check_unstocked_products             # o que o ciclo roda
python manage.py check_unstocked_products --dry-run   # só lista
```

**Alerta:** `product_without_stock_control` (severidade `warning`), um só, com a lista. Item novo na lista reabre o
aviso; sem item nenhum, ele se fecha sozinho. Para sair da lista: contar no Compras (zero vale), planejar o primeiro
lote na Produção ou tirar da venda.

---

### check_discount_hours

**App:** `shopman.shop`
**Arquivo:** `shopman/shop/management/commands/check_discount_hours.py`

Compara a janela do desconto por horário ligado (`happy_hour`) com os turnos vivos da casa
(`business_calendar.weekly_shifts`). A janela que não pega nenhum minuto de casa aberta, em nenhum dia da
semana, nunca dá desconto.

**Uso:**
```bash
python manage.py check_discount_hours
```

**Alerta:** `discount_outside_opening_hours` (severidade `warning`), um só, com a janela, o horário da casa e o
botão que abre a regra no Admin. Fecha sozinho quando a janela ou o horário muda e os dois se encontram, ou quando
a regra é desligada. Loja sem horário cadastrado não gera aviso.

---

### check_integration_drift

**App:** `shopman.backstage`
**Arquivo:** `shopman/backstage/management/commands/check_integration_drift.py`

**Propósito:** Empurrar o que a tela de prontidão já sabia. `build_provider_readiness`
responde há tempos que o Pix está no simulador, que a NFC-e aponta para homologação e que
ninguém entrega o código de login — e essa verdade morava só em `/admin/diagnostics/`,
esperando alguém abrir. O comando é o irmão do `check_directive_health`: mesma forma
(varredura no ciclo do `maintenance_worker`, resultado vira alerta com debounce), aplicada à
**configuração** em vez da fila. Nenhuma regra de prontidão muda aqui; só o caminho até o
operador.

**Uso:**
```bash
python manage.py check_integration_drift
python manage.py check_integration_drift --dry-run   # só reporta
```

**Alerta:** `integration_config_drift`, um por provedor degradado. A régua tem dois eixos —
onde estamos e o que o dono já decidiu:

| instância | prontidão | severidade | janela |
| --- | --- | --- | --- |
| produção | `error` (insegura) | `critical` | 24h |
| produção | `warning` (falta config) | `error` | 24h |
| não-produção | `error` | `error` | 24h |
| não-produção | `warning` | `warning` | 7 dias |

A própria prontidão já vira a expectativa pelo ambiente (em `staging`, apontar para a NFC-e
de **produção** é que é inseguro), então a tabela não repete o julgamento dela — só decide o
tom. Para a instância que se declara `production` e ainda assim mantém, de propósito, a NFC-e
em homologação, existe `SHOPMAN_INTEGRATION_DRIFT_EXPECTED`: uma lista de `provider` cujo
estado degradado é decisão registrada. Provedor listado nunca passa de `warning` e usa a
janela longa — lembrete semanal em vez de crítico diário, e continua existindo, porque a
decisão de hoje é a surpresa de daqui a três meses.

O dedupe é `(provider, lista de pendências)`, com `active_only=False`: consertar uma
pendência de três é fato novo e merece aviso novo; o mesmo conjunto de novo na janela, não —
nem depois de reconhecido.

O mesmo ciclo lê Compras (`purchase_nfe`) quando ela está ligada — leitor de NF-e ou
certificado configurado (`build_monitored_readiness`). O PDV e a guarda de deploy
(`SHOPMAN_E022`) continuam só com a prontidão do balcão.

**Alerta:** `certificate_expiring`, o vencimento dos certificados digitais que a casa guarda
(Efí e o e-CNPJ A1 de Compras). A prontidão só acusa o certificado depois de vencido; este
aviso vem antes:

| faltam | severidade |
| --- | --- |
| 30, 15 e 7 dias | `warning` |
| 3 dias ou menos, ou vencido | `critical` (sai por e-mail) |

Cada marco é um alerta só na vida do certificado — dedupe `(provedor, data de vencimento,
marco)`, sem janela. Certificado renovado tem outra data e recomeça os marcos. A NFC-e fica de
fora: o e-CNPJ dela mora no painel da Focus, e a API de emissão não informa a validade.

---

### diagnose_remote_order

**App:** `shopman.shop`
**Arquivo:** `shopman/shop/management/commands/diagnose_remote_order.py`

Diagnostica um pedido remoto especifico lendo `Order`, Payman, Directives,
Stockman holds, channel policy e projection conversacional. O comando nao altera estado; ele imprime `result=OK/WARN/FAIL` e `recommendation=...`.

| Argumento | Descrição |
|-----------|-----------|
| `ref` | `Order.ref` do pedido remoto |

```bash
python manage.py diagnose_remote_order ORDER-REF
```

**Veja também:** [runbook de pedido remoto preso](../runbooks/pedido-remoto-preso.md).

---

### reconcile_ifood_catalog

**App:** shop · **Categoria:** Diagnóstico iFood, somente leitura
**Arquivo:** `shopman/shop/management/commands/reconcile_ifood_catalog.py`

Recebe snapshot JSON UTF-8 de categorias com itens e compara códigos efetivos
no contexto indicado com os SKUs canônicos do banco configurado. Imprime JSON
com ocorrências, sugestões e pendências; não confirma vínculos, não grava
Product/Listing/Directive, não consulta credenciais nem faz chamadas HTTP.

```bash
.venv/bin/python manage.py reconcile_ifood_catalog \
  --inventory /caminho/inventario-categorias.json \
  --merchant-id UUID-DA-LOJA \
  --catalog-id UUID-DO-CATALOGO \
  --context DEFAULT
```

Todos os argumentos são obrigatórios. O arquivo deve conter a lista retornada
por `categories?includeItems=true` de um único escopo. O comando valida formato,
mas a origem e completude do snapshot dependem de quem o forneceu. Erros de
arquivo, formato, escopo e banco usam `CommandError` sem conteúdo sensível.

Veja [regras e interpretação da saída](../guides/IFOOD-CATALOG-RECONCILIATION.md).

---

### sync_platform_catalogs

**App:** shop · **Categoria:** Manutenção (rede de segurança do envio ao Google e à Meta)
**Arquivo:** `shopman/shop/management/commands/sync_platform_catalogs.py`

O envio ao Google (Merchant API) e à Meta (`items_batch`) acontece na hora de cada
mudança. Este comando é a reconciliação: reenvia o SKU cujo último envio passou de
`--min-interval-hours` (24h; o Google expira produto sem reenvio em 30 dias) e retira
o que saiu da composição do canal. Só age nos canais com envio ligado
(`GOOGLE_MERCHANT_PROJECTION`, `META_CATALOG_PROJECTION`). Roda no `maintenance_worker`.

```bash
.venv/bin/python manage.py sync_platform_catalogs                    # o que venceu
.venv/bin/python manage.py sync_platform_catalogs --force            # tudo, agora
.venv/bin/python manage.py sync_platform_catalogs --dry-run --channel google-shopping
```

`--dry-run` mostra o que seria enviado, sem credencial e sem enfileirar. Plano:
[CATALOG-PUSH-GOOGLE-META-PLAN](../plans/CATALOG-PUSH-GOOGLE-META-PLAN.md).

---

### inject_ifood_order

**App:** `shopman.shop`
**Arquivo:** `shopman/shop/management/commands/inject_ifood_order.py`

Monta um payload iFood mínimo com o primeiro produto real do Offerman (para
passar as checagens de estoque/preço de ponta a ponta) e o ingere via
`ifood_ingest.ingest` no canal `ifood`. Ferramenta de dev, gated por DEBUG:
fora de `DEBUG=True` o comando falha. Substitui a antiga admin action
`inject_simulated_ifood_order` do ChannelAdmin.

```bash
python manage.py inject_ifood_order
```

---

### reconcile_financial_day

**App:** `shopman.backstage`
**Arquivo:** `shopman/backstage/management/commands/reconcile_financial_day.py`

Gera auditoria financeira diária cruzando pedidos, `PaymentIntent`,
`PaymentTransaction`, o livro-caixa (`cashman.Entry`) e `DayClosing`. Quando não
está em `--dry-run`, persiste o resumo em
`DayClosing.data["financial_reconciliation"]` e divergências em
`DayClosing.data["financial_reconciliation_errors"]`. Divergência `error` ou
`critical` cria alerta `payment_reconciliation_failed`.

Os checks por pedido somam os intents liquidados (um por **método** numa venda
mista do terminal, ADR-022) contra o total selado; intents sem gateway
(dinheiro, externo, pix/cartão atestados no balcão) passam pelas mesmas
invariantes que os de gateway. O check `cash_ledger_mismatch` cruza o dinheiro
em espécie do dia: `Σ capturas − Σ estornos` dos intents `cash` (pelo
`created_at` da transação) **==** `Σ Entry.amount_q` das linhas `sale`,
`cod_settled` e `refund` (pelo `at`). Na venda do PDV os dois nascem no mesmo
`atomic`, então COD conta no dia do **acerto** nos dois livros; `float_in`,
`cash_in`, `cash_out` e `count` ficam fora (mexem na gaveta, não são
pagamento). A saída humana ganha a linha `Dinheiro (Payman × livro-caixa)` e o
resumo persistido o campo `cash_ledger` (ver
[data-schemas](data-schemas.md#dayclosingdata)).

| Flag | Default | Descrição |
|------|---------|-----------|
| `--date` | ontem | Data local `YYYY-MM-DD` |
| `--dry-run` | — | Gera relatório sem persistir e sem alertar |
| `--require-closing` | — | Ausência de `DayClosing` vira erro |
| `--no-alert` | — | Persiste sem criar `OperatorAlert` |
| `--json` | — | Imprime JSON auditável |

```bash
# Preview seguro de uma data
make reconcile-financial-day date=2026-05-05 dry_run=1

# Rotina pós-fechamento, exigindo DayClosing
make reconcile-financial-day date=2026-05-05 require_closing=1

# JSON para anexar em incidente
python manage.py reconcile_financial_day --date=2026-05-05 --dry-run --json
```

**Veja também:** [runbook de pagamento divergente](../runbooks/pagamento-divergente.md).

---

### smoke_gateways

**App:** `shopman.backstage`
**Arquivo:** `shopman/backstage/management/commands/smoke_gateways.py`

Executa um smoke operacional de gateways usando fixtures locais com rollback:
Efí PIX duplicado e atrasado após cancelamento, Stripe capture/replay/refund
cumulativo fora de ordem e iFood pedido externo duplicado. Também reporta matriz
de prontidão sandbox/staging para Focus NFe homologação, Efí sandbox, Stripe
test e demais provedores, sem marcar provedor real como validado quando faltam
credenciais.

| Flag | Default | Descrição |
|------|---------|-----------|
| `--local-only` | — | Só executa fixtures locais |
| `--sandbox-only` | — | Só avalia credenciais/prontidão sandbox |
| `--require-sandbox` | — | Falha se sandbox estiver bloqueado |
| `--keep-data` | — | Não faz rollback das fixtures locais |
| `--json` | — | Imprime JSON auditável |

```bash
# Smoke local + matriz sandbox, com rollback
make smoke-gateways

# JSON para anexar em release/incidente
make smoke-gateways json=1

# Gate estrito de sandbox/staging real
make smoke-gateways-sandbox
```

Sem credenciais reais, `smoke-gateways-sandbox` retorna
`blocked_by_credentials`; isso é bloqueio honesto, não sucesso falso.

Para staging de POS, a matriz também bloqueia configurações perigosas: Focus NFe
em produção, Efí com `EFI_SANDBOX=false` ou Stripe com chaves `sk_live_` /
`pk_live_`.

---

### omotenashi_qa

**App:** `shopman.backstage`
**Arquivo:** `shopman/backstage/management/commands/omotenashi_qa.py`

Lista a matriz manual QA Omotenashi para mobile, tablet/KDS e desktop gerente,
apontando a URL a abrir e a evidência concreta criada pelo seed Nelson. O modo
estrito falha quando qualquer cenário não tem dado seed correspondente.

| Flag | Default | Descrição |
|------|---------|-----------|
| `--json` | — | Imprime JSON auditável |
| `--strict` | — | Falha se algum cenário estiver sem evidência |

```bash
# Depois do seed, verificar se a rodada manual está pronta
make omotenashi-qa strict=1

# JSON para anexar em release
make omotenashi-qa json=1
```

**Veja também:** [QA Manual Omotenashi E2E](../guides/omotenashi-qa.md).

---

### omotenashi-browser-qa

**Script:** `scripts/run_omotenashi_browser_qa.mjs`

Navega a matriz Omotenashi em Chrome headless usando DevTools Protocol, captura
screenshots por cenário e gera relatório JSON. O servidor Shopman precisa estar
rodando. Em localhost, o script cria uma sessão admin local automaticamente; em
staging/remoto, informe cookie autenticado via `SHOPMAN_SESSION_COOKIE` ou
`--session-cookie`.

| Variável/flag | Default | Descrição |
|---------------|---------|-----------|
| `strict=1` / `--strict` | — | Retorna erro se qualquer cenário ficar em `review` |
| `base_url=...` / `--base-url=...` | `http://127.0.0.1:8000` | Servidor Shopman a navegar |
| `matrix=...` / `--matrix=...` | saída de `omotenashi_qa --json` | Matriz JSON já gerada |
| `screenshots=...` / `--screenshots-dir=...` | `/tmp/shopman-omotenashi-qa-screens` | Destino das screenshots |
| `report=...` / `--report=...` | `/tmp/shopman-omotenashi-qa-browser.json` | Relatório JSON de saída |
| `SHOPMAN_CHROME_PATH` / `--chrome-path=...` | autodetectado | Binário Chrome/Chromium |

```bash
make run
make omotenashi-browser-qa strict=1
```

O target verifica login inesperado, overflow horizontal global e controles fora
da viewport fora de containers roláveis. Rails horizontais intencionais, como os
chips de categoria do cardápio mobile, são registrados sem virar falha.

---

### omotenashi-browser-ci

**Script:** `scripts/run_omotenashi_browser_ci.sh`

Gate reprodutível para CI/local: compila CSS, aplica migrations, recria o seed,
sobe servidor temporário, espera `/ready/` e roda `omotenashi-browser-qa` em modo
estrito. Ele encerra apenas o processo de servidor que criou.

| Variável/flag | Default | Descrição |
|---------------|---------|-----------|
| `port=...` / `SHOPMAN_QA_PORT` | `8001` | Porta local do servidor temporário |
| `SHOPMAN_QA_SERVER_LOG` | `/tmp/shopman-omotenashi-browser-ci-server.log` | Log do `runserver` temporário |

```bash
make omotenashi-browser-ci
make omotenashi-browser-ci port=8010
```

Esse alvo é destrutivo para o banco configurado no ambiente porque executa o
seed com flush. Use-o em ambiente local descartável ou CI.

---

### profile_data_artifact

**Propósito:** inventaria um artefato privado em modo somente leitura e produz um manifest
sanitizado. Suporta CSV, XLSX, XML, JSON e SQLite. O relatório contém hash, tamanho, schema e
contagens agregadas; nunca contém valores de células, texto XML, caminho pessoal ou linhas do
artefato.

**Uso:**

```bash
python manage.py profile_data_artifact \
  --file /landing/catalogo.xlsx \
  --source catalogo_nelson_consolidado \
  --purpose catalog_candidate \
  --key 'Produtos:sku' \
  --date 'Produtos:as_of' \
  --output /evidence/catalogo-manifest.json
```

- `--key` e `--date` são repetíveis. Em XLSX, `ABA:CAMPO` limita o seletor a uma aba;
  `CAMPO` aplica-o a todas.
- XML é lido por parser seguro e só expõe contagem de elementos. SQLite abre em
  `mode=ro&immutable=1` e só expõe schema/contagem de tabelas.
- `--output` recusa arquivo existente e nunca pode apontar para a origem. Sem ele, o JSON vai
  para stdout.
- O comando não abre conexão com o banco, não cria `ImportBatch` e não importa nada. O manifest
  é a evidência de descoberta/profiling que antecede `dry-run` e aprovação.

---

### audit_catalog_day1

**Propósito:** compara um CSV normalizado do `Catálogo Nelson — consolidado` com o estado
operacional de produtos, vitrines, coleções, insumos e fichas técnicas. O resultado é uma fila
determinística de divergências e decisões; o comando faz apenas leitura e não oferece `--apply`.

```bash
python manage.py audit_catalog_day1 \
  --file /landing/catalogo-consolidado-normalizado.csv \
  --output /evidence/catalogo-day1-audit.json
```

O contrato mínimo do CSV é `sku`, `nome_consolidado`, `situacao_consolidado`,
`preco_consolidado_brl` e `unidade_consolidado`. Campos de curadoria como
`peso_g_consolidado`, `ncm`, `cest`, `gtin`, `marca`, `copy_curta`, `foto_consolidado`,
`categoria_consolidado`, `receita_consolidado` e `origem` enriquecem os gates.

- `ativo` e `novo` compõem o mix candidato; `despublicar`, `excluir`, `adicional` e `insumo`
  são estados restritivos. Qualquer outro valor vira decisão explícita.
- SKU novo nunca sai como publicável: no máximo `draft_only`, e os bloqueios de foto, copy,
  fiscal, peso ou receita permanecem visíveis.
- Divergências não alteram o banco. Até uma retirada solicitada no consolidado vira decisão
  humana quando o SKU ainda está publicado ou em vitrine ativa.
- O relatório inclui SKUs e dados comerciais necessários à decisão, mas não inclui caminho
  local do artefato. `--output` recusa sobrescrita para preservar a trilha de auditoria.

---

### audit_recipe_material_day1

**Propósito:** recebe uma lista explícita de SKUs que a casa pretende produzir no Day-1 e
percorre toda a árvore de fichas técnicas até os insumos folha. O relatório separa quatro
perguntas operacionais, além do gate do catálogo: produção, rastreabilidade da ficha,
prontidão de compra e custo vigente. `day1_ready` só fica verdadeiro quando as cinco
dimensões estão comprovadas.

```bash
python manage.py audit_recipe_material_day1 \
  --sku BGG --sku MELON \
  --output /evidence/recipe-material-day1.json

# ou um SKU por linha; linhas vazias e comentários com # são ignorados
python manage.py audit_recipe_material_day1 \
  --sku-file /landing/day1-production-skus.txt \
  --output /evidence/recipe-material-day1.json
```

- não existe `--apply`: o comando só lê Produto, Receita, Livro de Receitas, Material,
  Conversão e Custo de Fornecedor;
- ficha ausente, ciclo, insumo obrigatório desconhecido ou inativo bloqueiam apenas a dimensão
  de produção e aparecem com o SKU exato;
- fornecedor, custo preferencial e proveniência ausentes viram decisões explícitas — nunca
  valores estimados ou defaults silenciosos;
- ausência de conversão de embalagem é informativa, pois comprar diretamente na unidade-base
  continua válido; conversões aproximadas permanecem rotuladas;
- o escopo nunca é inferido de vendas históricas. Ele precisa ser declarado pelo responsável
  operacional, preservando a separação entre `HistoricalSale*`/BI e operação corrente;
- `--output` recusa sobrescrita para preservar a trilha de auditoria.

---

### ingest_yooga

**Propósito:** Faz o export consolidado do Yooga (xlsx, abas `Vendas`/`Itens`/`Produtos`)
aterrissar em `HistoricalSale`/`HistoricalSaleItem`, **por lote** (`ImportBatch`).

**Uso:**
```bash
python manage.py ingest_yooga --file var/yooga-consolidado.xlsx
python manage.py ingest_yooga --file var/yooga-consolidado.xlsx --rebuild
```

**Comportamento (BI-DATA-FOUNDATION-PLAN, P0):**
- Um `ImportBatch` por arquivo (nome, sha256, contagens). **O mesmo arquivo não entra duas
  vezes**: hash já concluído nesta origem é recusa declarada (`CommandError`), não silêncio.
- Validação na fronteira: aba, coluna ou linha inválida é erro com nome da aba e número da
  linha, **nada é gravado**, e o lote fica registrado como `failed` com o motivo.
- Uma transação: vendas e itens entram juntos ou não entram.
- Idempotente e completável: chave natural = `pedido`; um export **novo** insere o que
  falta, completa `metadata` das vendas que já existiam (nunca sobrescreve) e grava itens só
  das vendas que ainda não têm.
- `--rebuild` apaga vendas, itens **e lotes** de `source=yooga` e recarrega do arquivo.
- Telefone do cliente entra só como hash + últimos 4 (`HistoricalSale.metadata`, ver
  data-schemas.md).

O arquivo não entra no git (`var/` é gitignored); o comando abre o xlsx em modo somente
leitura. Lotes e vendas são visíveis no Admin (grupo "B.I."), somente leitura.

### suggest_aliases

**Propósito:** Preenche a fila de curadoria dos de-paras do B.I. (`ProductAlias`,
`CategoryAlias`, `PaymentMethodAlias`) a partir do histórico carregado. **A máquina propõe, a
pessoa confirma** (Admin → B.I. → De-paras); só o confirmado entra na leitura.

**Uso:**
```bash
python manage.py suggest_aliases --dry-run
python manage.py suggest_aliases --source yooga --kind product --min-score 80
```

**Comportamento (BI-DATA-FOUNDATION-PLAN, P1):**
- Produto: SKU exato do catálogo antes de nome parecido (`rapidfuzz.token_set_ratio` sobre nome
  normalizado). Abaixo do corte, a linha entra **sem produto**, com o melhor palpite na nota — a
  fila mostra o que falta mapear. Linha do histórico sem SKU ganha alias pelo nome.
- Categoria e forma de pagamento: propõe só o valor cru que **nenhum trecho existente casa**, sem
  significado (a pessoa decide leitura/coleção ou forma canônica ao confirmar).
- Nunca sobrescreve: chave com alias em qualquer estado (inclusive rejeitado) é pulada.
- Idempotente; `--dry-run` não grava.

As regras **padrão** de categoria (23 trechos) e de forma de pagamento (15) não vêm daqui: vêm
do `seed` / `setup_bi_reference`, já confirmadas (curadoria do dono).

### benchmark_alias_matchers

**Propósito:** Piloto do de-para de produto ([BI-JEV-PILOT](../plans/BI-JEV-PILOT.md)). Mede três
concorrentes contra os `ProductAlias` **confirmados**: `fuzzy` (o `suggest_aliases` de hoje), `jev`
(TypeSafe Jev, a conexão de IA `decision`), `llm:<modelo>` (um por `--llm-model`, pela conexão de
IA `benchmark`; preço da tabela `LLM_PRICES` ou o cadastrado na conexão, `model_prices` em
`shopman/shop/services/ai_pricing.py`) e `embed` (embeddings locais via `fastembed`, que não
está na imagem: `pip install fastembed` no console antes). Não grava alias.

**Uso:**
```bash
python manage.py benchmark_alias_matchers --matcher fuzzy
python manage.py benchmark_alias_matchers --limit 200 --llm-model claude-haiku-4-5 --llm-model claude-opus-5 --csv /tmp/piloto.csv
```

**Placar:** acerto; quantos aceitaria sozinho (confiança ≥ `--accept-at`, default 0.9) e quantos
desses errados; latência p50/p95; tokens; custo total e por 1.000 itens; falhas. Jev e LLM veem os
mesmos `--shortlist` candidatos do fuzzy mais a opção "nenhum destes"; a cobertura dessa lista é o
teto deles e sai no relatório. O `embed` procura no catálogo inteiro (corte `--min-similarity`). Concorrente sem credencial fica de fora (ou falha, se pedido por
`--matcher`). Gabarito vazio falha com o caminho para confirmar no Admin.

### concierge_check

**Propósito:** Responde "o Concierge, ligado, consegue atender?". Sem rede, repete o system check
`SHOPMAN_W022`/`SHOPMAN_W023` (`shopman/storefront/checks.py`): modo `assist`, contrato 3,
conexão de IA do `concierge` (`shopman/shop/ai.py`), conexão ativa, coorte de assinantes, `CONCIERGE_API_KEY`,
`MANYCHAT_API_TOKEN`, campo de atendimento humano e fuso da janela de 24 horas. Com `--live`,
pergunta ao ManyChat (`getCustomFields`) se o campo que a triagem usa para calar o bot existe.
Desligado, só informa o modo e sai com 0; com pendência, sai com 1. Não confere o grafo do flow
(a API do ManyChat não o expõe): isso é o ensaio do checklist do
[WHATSAPP-CONCIERGE-PLAN](../plans/WHATSAPP-CONCIERGE-PLAN.md). O `manychat_flows --check` não
cobre o Concierge.

### run_intent_pilot

**Propósito:** Um ciclo do piloto de intenções ([INTENT-PILOT-PLAN](../plans/completed/INTENT-PILOT-PLAN.md)),
e roda sozinho no `maintenance_worker`: garante o vocabulário, sorteia mensagens recentes (até 40
por dia, fila aberta de até 200, dentro da retenção da observação), pré-marca as intenções com
o modelo da rota de IA `labeling` (estado "sugerida", se a conexão estiver liberada para mensagem
de cliente e tiver chave) e, com 30
conferidas, mede e guarda o placar (`IntentPilotReport`) no máximo uma vez por semana. Com a
conexão do Jev liberada e com chave, grava a sombra do Jev em até 60 mensagens novas por ciclo
(ver `concierge_triage_shadow`). `--measure-now` força o placar.
`SHOPMAN_INTENT_PILOT_ENABLED=false` desliga.

### concierge_triage_shadow

**Propósito:** O teste do Jev decidindo a intenção na Concierge (dono, 02/10/2026, D-028), sem
mudar nada para o cliente. Lê `ConversationMessage.envelope["triage_shadow"]` (a decisão da regra
local e a do Jev, gravadas pelo `run_intent_pilot`) e diz quantas concordam, as discordâncias
mais comuns, onde o Jev escalaria e a regra não, e o tempo do Jev. `--run N` grava a sombra de até
N mensagens antes; `--days` (padrão 7) e `--examples`. Quando a Concierge atende, quem decide é o
Jev (com `CONCIERGE_TRIAGE_WITH_MODEL` ligado), e a regra local sensível vence.

### concierge_reading_check

**Propósito:** A Concierge atendendo sem modelo vira aviso no Gestor (decisão do dono, 19/11/2026, "opção 1",
camada 3). Roda no `maintenance_worker`, depois do `concierge_verification_sweep`. Lê a rota de IA `intents`
(`concierge/reading_health.py`): sem conexão, sem chave, sem liberação, sem modelo, freio de gasto ou três
leituras seguidas falhando no provedor abrem UM aviso `concierge_no_model` por causa (cor de erro, sino e topo
do Gestor, `AlertSpec.on_screen`); a causa que passou é resolvida. Nunca chama modelo. A mesma leitura é a sonda
`concierge_reading` do Watchman (`storefront/watchman_checks.py`). Saída: `{"opened": n, "resolved": n}`.

### concierge_keywords

**Propósito:** As palavras-chave dos produtos, que a Concierge usa para achar o produto chamado por outro
nome ("folhado de maçã" é o Chausson aux Pommes; dono, 24/11/2026). Sem `--write` só lê: quantos
produtos publicados têm palavras-chave, quais não têm e o que a proposta
(`shopman/storefront/concierge/keywords_proposal.json`) acrescentaria ou tiraria em cada um. Com
`--write` grava a proposta. No ar, `--write` só com a aprovação do dono.

```bash
python manage.py concierge_keywords           # levantamento e o que mudaria
python manage.py concierge_keywords --write   # grava (no ar, só com a aprovação do dono)
```

### concierge_verification_sweep

**Propósito:** O relógio do "vou verificar" da Concierge (WP-05/WP-06 do
[plano da Concierge](../plans/CONCIERGE-PLANO-DE-ACAO.md)). Roda no `maintenance_worker`, logo depois do
`recover_concierge`. Para cada verificação aberta (`Conversation.flags["verification"]`): no primeiro prazo
(`ChannelConfig.confirmation.concierge_verify_nudge_minutes`, 10 por padrão) sem resposta da equipe, o cartão
`concierge_verify`, que conta até esse prazo desde que nasceu, segue na janela do aviso dizendo há quanto passou e o
cliente recebe UM aviso ("Ainda estou confirmando com a equipe..."); no segundo
(`concierge_verify_handoff_minutes`, 30), a conversa vai para a equipe, com a pergunta no cartão de
handoff, e o cliente recebe "Alguém da equipe continua com você por aqui.". Os prazos contam só tempo de loja
aberta, e com a casa fechada nada corre. Cada passo é reivindicado sob trava antes do envio: sai uma vez só.
Custo zero, nenhuma chamada de modelo. Imprime as contagens do ciclo em JSON.

### concierge_handoff_sweep

**Propósito:** Os dois prazos da conversa que está com a equipe (handoff; dono, 24/11/2026: "X 10 min · Y 2 h
(no horário da loja)", #3583). Roda no `maintenance_worker`, logo depois do `concierge_verification_sweep`.
Atividade da equipe é o cartão `concierge_handoff` reconhecido (Visto) ou resolvido: o Live Chat do provedor não
chega aqui. No primeiro prazo (`ChannelConfig.confirmation.concierge_handoff_escalate_minutes`, 10), contado da
primeira mensagem do cliente depois da última atividade da equipe, o aviso vai também ao bolso do dono: alerta
pessoal `concierge_handoff_waiting` (Web Push crítico) para cada superusuário ativo, um por espera. No segundo
(`concierge_handoff_return_minutes`, 120), contado do handoff ou da última atividade, a conversa volta sozinha à
Concierge pelo mesmo `return_to_concierge` do Admin, com a nota "Voltou para o concierge: 2 h sem atividade da
equipe.". Os prazos contam só tempo de loja aberta, e com a casa fechada nada corre. Custo zero, nenhuma chamada
de modelo. Imprime as contagens do ciclo em JSON.

### concierge_eval

**Propósito:** O ensaio do leitor da Nice (passo 5 do pedido pelo motor). Roda a bateria de 56 pedidos pelo leitor de verdade: o portão do Jev e a IA da rota `intents` (no ar, a DeepSeek), pelo freio e pelo medidor de gasto da casa. Imprime o placar por caso, a transcrição (o que a IA leu de cada fala), a latência p95 e o custo estimado.

Nenhum efeito, nenhuma mensagem, nenhuma linha nova no banco: a conversa e a sacola são de memória. O produto é conferido pelo nome do item no catálogo.

```bash
python manage.py concierge_eval --battery                 # os 56, tetos de 150 chamadas e US$ 0,50
python manage.py concierge_eval --battery --case frase    # só os casos cujo id contém "frase"
python manage.py concierge_eval --battery --max-calls 20  # teto menor
python manage.py concierge_eval --cards                   # os 5 cartões do WP-14 pelo motor, em memória
```

`--cards` roda os 5 cartões do WP-14 pelo motor da Nice, de ponta a ponta. Usa as regras, os moldes, os formatadores e o perfil dela, com o leitor de verdade. A sacola, a cotação, a execução, o pedido e os registros ficam em memória, com as portas falsas do pacote. O "sim" fecha um pedido de memória.

Do Shopman vem só o que se lê: o cardápio, e o nome e o preço base de cada item. A linha P08 e a validade da concessão (`grant.validity_seconds`, 600 s, a do perfil de teste do pacote) são ligadas SÓ no perfil do ensaio.

A transcrição, em texto puro, traz por turno:
- a fala;
- a resposta da Nice;
- o que se leu;
- os movimentos e os bloqueios;
- quando o motor não responderia, e no ar a conversa iria para a equipe.

Sem conexão utilizável na rota `intents` (ou com o freio puxado), o comando falha antes de chamar. Sai com código diferente de zero, depois de imprimir o placar, quando um teto estoura (`--max-calls`, `--max-usd`) ou quando a IA recusa alguma fala, com o erro verdadeiro dela (aí o placar não mede o leitor).

### concierge_engine_tick

**Propósito:** Os prazos do motor do framework conversacional (#3298). Roda no `maintenance_worker`, depois da
limpeza das observações. Não faz nada com as classes da Shop desligadas (`Shop.conversational_live_*`) nem
enquanto algum molde do aviso de prazo (`wait.*`) não tem frase da Nice aprovada em
`turn_framework.NICE_TEMPLATE_COPY`: aviso em frase genérica do pacote nunca sai. Ligado, cada conversa com
compromisso do motor aberto e vencido ganha o próprio motor (contexto e envio dela) e `Engine.tick` avisa o
cliente UMA vez (K22). A falha numa conversa não derruba as outras. Nenhuma chamada de modelo. Imprime as
contagens em JSON (`conversations`, `notices`, `failed`, `skipped` com o motivo).

### record_usd_brl_quotes

**Propósito:** A cotação que diz em reais o gasto com IA no B.I. (seção IA, DEV-2026-067). O B.I. só lê
(`services/usd_brl.quotes_for`); quem grava é este comando, no `maintenance_worker`. Pega os dias com gasto de
IA dos últimos `--days` dias (40 por padrão) que ainda não têm cotação em `UsdBrlQuote`, pede a PTAX de venda ao
Banco Central numa chamada só e grava a final de cada dia (dia passado, ou o próprio dia depois de publicada).
Fim de semana e feriado usam a do último dia útil (`quoted_on`). Sem dia faltando, não chama a API.

### check_fiscal_sources

**Propósito:** Manter as tabelas oficiais de NCM e CEST em dia sem deploy (DEV-2026-1605, DEV-2026-1621). Roda no `maintenance_worker`: uma vez
por semana, de 6 em 6 horas enquanto a fonte não responde ou não se lê. A tabela baixada vai ao
`fiscalman.table_versions`: igual, nada muda; diferença normal, passa a valer; grande demais, fica retida em Admin,
Fiscal, Tabelas oficiais. O CEST vem do CONFAZ por um leitor nosso em São Paulo (`tools/cest-reader`), porque o CONFAZ
não aceita conexão do servidor; o endereço dele fica em Integrações. Não grava produto. O resultado sai no log
(`fiscal_sources.checked`) e, com a próxima leitura, no alto de Tabelas oficiais; quem avisa são as sondas `ncm_ingest`, `cest_checked` e `fiscal_codes`. Fora do
deploy, não faz nada. As travas do download moram em `shop/services/fiscal_sources.py`.

### run_alias_benchmark

**Propósito:** A medição do [BI-JEV-PILOT](../plans/BI-JEV-PILOT.md) sem console. **Só à mão**:
saiu do `maintenance_worker` em 11/11/2026, depois de gastar cerca de US$ 1.180 de API em loop. Com pelo
menos 20 `ProductAlias` confirmados e o último placar com mais de 7 dias (ou com `--now`), mede `fuzzy`
e `embed`. Os pagos (`llm:claude-haiku-4-5`, `llm:claude-opus-5`, `jev`) só entram com
`--paid`. Valem sempre os tetos de casos (`--max-cases`, default 60) e de gasto estimado
(`--budget-usd`, default US$ 1). As travas são flags, nunca settings: nenhuma variável de ambiente
religa o gasto. A vaga da semana é reservada antes de medir:
uma medição interrompida aparece como tal no Admin e não recomeça sozinha. Grava `AliasBenchmarkReport`
(Admin → B.I. → Placar do de-para, só leitura, só agregado).

### setup_intent_categories

**Propósito:** Cria as doze intenções do piloto (pedido, dúvida de produto, horário/endereço/entrega,
status do pedido, encomenda especial, como funciona a casa, reclamação, alergia, falar com uma
pessoa, vaga de emprego, parceria ou divulgação, proposta de fornecedor). Idempotente; cria só as
referências que faltam e nunca sobrescreve o que foi editado no Admin (Clientes → Intenções). O
ciclo automático já faz isto; o comando é para ambiente novo.

### sample_intent_messages

**Propósito:** Sorteia mensagens de clientes (`ConversationMessage` de entrada, com texto) para o
gabarito do piloto. Cria `MessageIntentSample` "a rotular"; não copia texto e nunca repete uma
mensagem já sorteada.

**Uso:**
```bash
python manage.py sample_intent_messages --limit 200 [--days 90] [--min-chars 3]
```

### benchmark_intent_classifiers

**Propósito:** Mede `regex` (a transferência de hoje), `embed` (embeddings locais, `fastembed`),
`llm:<modelo>` e `jev` contra as mensagens conferidas. Placar de conjunto (uma mensagem pode ter
várias intenções): conjunto exato, exato nas mensagens com 2+ intenções, precisão, cobertura, F1,
cobertura das sensíveis, cobertura por intenção, latência, custo por 1.000 mensagens. Não grava.

**Uso:**
```bash
python manage.py benchmark_intent_classifiers --csv /tmp/intencoes.csv
python manage.py benchmark_intent_classifiers --llm-model claude-haiku-4-5 --llm-model claude-sonnet-5
```

**Comportamento:** todos recebem o texto **redigido** (`redact_observation_text`). `llm` e `jev`
mandam esse texto para fora e só entram se a conexão de IA deles estiver liberada para mensagem de cliente
(Anthropic aprovada pelo dono em 23/09, Jev em 02/10); sem isso saem do placar dizendo por quê. Só mensagens **conferidas** contam. O CSV não leva
texto de cliente, só o número da amostra.

### refresh_bi_daily_series

**Propósito:** Recomputa `DailySalesFact`, a série diária de vendas **materializada** do B.I.
(BI-DATA-FOUNDATION-PLAN, P3), a partir da camada canônica. Uma linha por dia coberto —
dia sem venda entra com zero vendas (presença = cobertura); o leitor (`sales_series.daily_sales`)
só usa a tabela quando a janela está inteira coberta e cai para o cálculo ao vivo se não.

**Uso:**
```bash
python manage.py refresh_bi_daily_series            # últimos 3 dias (o que o worker roda)
python manage.py refresh_bi_daily_series --all      # zera e recomputa do primeiro dia com venda
python manage.py refresh_bi_daily_series --from 2026-08-01 --to 2026-08-18
```

Roda sozinho no `maintenance_worker` (ciclo de 300 s), no fim do `ingest_yooga` (`--all`) e no
fim do `seed`. Recomputável do zero em segundos; nada aqui é fonte de verdade.

### evaluate_bi_alerts

**Propósito:** Avalia cada `BIAlertRule` ativa contra a camada de leitura do B.I.
(BI-DATA-FOUNDATION-PLAN §7.2) e, quando dispara, cria um `OperatorAlert` (o bus de alertas com
reconhecimento) + um `BIAlertEvent` (trilha append-only). Respeita o **cooldown** obrigatório
de cada regra: mede e registra a cada ciclo, mas não avisa de novo antes do silêncio configurado.

**Uso:**
```bash
python manage.py evaluate_bi_alerts
```

**Métricas:** `import_silence` (a origem deveria receber lote concluído a cada N dias e não
recebeu — lote que falhou não conta); `daily_revenue_vs_baseline` (faturamento de **ontem** abaixo
de X% da média do mesmo dia da semana nas últimas N semanas, fora dos dias fechados/atrapalhados;
com menos de 3 dias parecidos a regra **não opina**); `native_overrides_history` (nos últimos N
dias, um dia com até K pedidos nativos apagou mais de M vendas históricas — o guard da fusão,
lido de `DailySalesFact.historical_dropped`); `cash_variance_by_operator` (|Σ quebra| de algum
operador acima da régua em centavos na janela — **apuração**: o aviso ao operador não carrega
nome nem valor, o detalhe fica no disparo e só quem tem `cashman.audit_shift` o vê no Admin);
`curation_pending` (no último lote concluído da origem, % de linhas sem de-para de produto
confirmado acima da régua). Roda no `maintenance_worker` depois do
`refresh_bi_daily_series`. As regras padrão vêm do `seed`/`setup_bi_reference` (a de importação
nasce desligada: o export do Yooga é único até hoje).

## `make limpeza` (disco local)

Libera espaço só com o que se regenera por comando (`scripts/limpeza.py`, DEV-2026-169). Lista de
permitidos: `node_modules`, `.nuxt`, `.output`, `.venv` e caches de Python de worktree limpa, sem
commit fora do remoto, com PR MERGED ou CLOSED, sem sessão viva e parada há 24 h; subpastas de
`/private/tmp/claude-*` paradas há 7 dias; arquivos com mais de 24 h dos caches de npm, pnpm, pip e
uv; `git worktree prune` e `git gc --prune=14.days.ago`. Nunca toca memórias, dumps, `.env*`,
cofre, `.git`, nem caminho que passe por link simbólico, nem mata processo.

```bash
make limpeza ensaio=1   # só lista o que sairia e o total
make limpeza            # apaga (ensaio=0 também)
```

Cada rodada grava em `~/.shopman-limpeza/<data>.jsonl` (ensaio: `<data>.ensaio.jsonl`) o caminho,
os bytes e o motivo do que saiu; a pasta que fica por link entra como `pulada`, com o caminho e o
motivo. A rodada de verdade não depende de ensaio gravado: a segurança está na lista de permitidos.
Quem acrescenta ou afrouxa uma classe de alvo traz no PR a saída do `make limpeza ensaio=1`.

## `make estado` (vigia da máquina)

Depois do painel, `scripts/vigia_maquina.py` (DEV-2026-175) imprime `== Máquina`: carga, swap, disco e `pytest -n`/preflight local com PID, tempo e worktree; a linha `trava do git:` (DEV-2026-222), com as barragens do commit do Chefe por falha do git nas últimas 24 h e a última, lidas de `~/.shopman-trava/<data>.jsonl` (mostra, não alerta); `ALERTA:` acima dos limites do topo do arquivo; `make estado notificar=1` avisa pelo macOS; nunca mata processo e sai sempre 0.

## Wrappers de diagnóstico

Os diagnosticos operacionais vivem em `scripts/diagnose_operational.py` e sao
expostos por Makefile para nao exigir conhecimento de Docker:

```bash
make diagnose-runtime
make diagnose-worker
make diagnose-payments
make diagnose-webhooks
make diagnose-health
```

Saida `FAIL` significa acao operacional pendente. Ver
[`docs/runbooks/`](../runbooks/README.md).

---

### release-readiness

**Script:** `scripts/check_release_readiness.py`

Consolida a prontidão de piloto/release em uma saída única. O alvo roda checks
locais leves e reporta bloqueios externos sem fingir validação real. O script
tem perfis: `pilot` (historico), `alpha` (staging tecnico com mocks
explicitos) e `production` (go-live real, sem affordances de teste):

- `django check`;
- migrations pendentes;
- matriz seed Omotenashi;
- smoke local de gateways com rollback;
- prontidão sandbox/staging de gateways;
- evidência manual/física Omotenashi;
- URL/ambiente de pre-prod.

Por padrão, bloqueios externos são informativos e o comando retorna sucesso se
os checks locais passaram. Em modo estrito, bloqueios externos também falham.

| Variável/flag | Default | Descrição |
|---------------|---------|-----------|
| `json=1` / `--json` | — | Imprime JSON auditável |
| `profile=...` / `--profile=...` | `pilot` | `pilot`, `alpha` ou `production` |
| `manual_qa=...` / `--manual-qa-evidence=...` | `SHOPMAN_MANUAL_QA_EVIDENCE` | Relatório manual/físico de QA |
| `preprod_url=...` / `--preprod-url=...` | `SHOPMAN_PREPROD_URL` | URL de staging/pre-prod |
| `--strict-external` | — | Falha também se gateway/manual/pre-prod estiver bloqueado |
| `read_only=1` / `--read-only` | — | Zero escrita no banco: pula o que grava, recusa todo SQL que não é leitura |

```bash
# Local: mostra bloqueios externos sem falhar por eles
make release-readiness
make release-readiness json=1

# Alpha tecnico: aceita Pix/card mockados declarados, mas cobra staging, fiscal/iFood e URL
make alpha-readiness preprod_url=https://staging.example.com

# Release real: exige credenciais/staging/evidência física e remove switches de teste
make production-readiness manual_qa=docs/reports/manual-qa.md preprod_url=https://staging.example.com
make release-readiness-strict manual_qa=docs/reports/manual-qa.md preprod_url=https://staging.example.com
```

Use este alvo como contrato de honestidade: `passed_with_external_blockers`
significa que a árvore local está coerente, mas ainda não há prova de gateway
real, dispositivo físico ou staging.

O script serializa execuções concorrentes com lock de processo porque os smokes
locais escrevem no banco durante transações com rollback. Isso evita falso
negativo `database is locked` quando dois operadores ou automações disparam o
readiness ao mesmo tempo em SQLite local.

#### Modo `--read-only` (banco alvo, preflight do corte)

Contra o banco vivo, rode com `read_only=1` (`--read-only`). O modo garante
**zero escrita** por mecanismo, não por convenção:

- toda conexão ganha um `execute_wrapper` que levanta `ReadOnlyViolation`
  **antes** de o comando chegar ao banco, para qualquer SQL que não seja
  leitura (`SELECT`, `WITH` e `SHOW` sem `INSERT`/`UPDATE`/`DELETE`/`INTO`/
  `FOR UPDATE`/`FOR SHARE`/`nextval`, `EXPLAIN` sem `ANALYZE`, `PRAGMA` de
  consulta e controle de transação). Formato desconhecido conta como escrita;
- no PostgreSQL, cada check roda ainda numa transação aberta com
  `SET TRANSACTION READ ONLY` e desfeita no fim: o próprio servidor recusa
  escrita. O comando vale só para a transação, não gruda na conexão de
  servidor, então é seguro atrás do PgBouncer em modo transaction;
- `Shop` é lido direto do banco, sem aquecer o cache (`Shop.load()` faria
  `cache.set`), e o lock de processo não é usado.

Continuam rodando todos os checks respondidos por leitura (`django check`,
perfil, migrations sem model pendente, contato, seed Omotenashi, validades,
copy pública, host de fotos, carga de `RuleConfig`, prontidão sandbox/staging,
evidência manual e pre-prod). Entram três checks de runtime do alvo:
`database.connectivity` (`SELECT 1`), `django.migrations_applied` (plano do
`MigrationExecutor` sem aplicar; migration pendente reprova) e `cache.read`
(`get` de chave inexistente). O smoke local de gateways (`gateways.local`)
cria canal, produto, pedido e webhooks, então sai como `SKIP` com o motivo;
prove-o com `make smoke-gateways` no CI ou num clone descartável do banco.

`skipped` não bloqueia: o código de saída segue a mesma regra (1 se algum
check falhou ou, em modo estrito, se há bloqueio externo). O JSON ganha
`"read_only": true` e `counts.skipped`.

```bash
make production-readiness read_only=1 json=1 manual_qa=docs/reports/manual-qa.md preprod_url=https://staging.example.com
```

#### Numa worktree ou na CI, sem segredo

Os alvos de prontidão rodam igual no checkout principal, numa worktree e na CI.
Numa worktree (sem `.venv`), usam o `.venv` da árvore principal com o código
da worktree à frente no `PYTHONPATH`. Sem `.env` e sem `DJANGO_SECRET_KEY`, a
medição **local** roda no perfil de desenvolvimento com chave descartável (o
`settings` recusa subir fora de DEBUG sem segredo, e localmente não há segredo
a medir); o que vier do ambiente, como na CI, é preservado. Banco vazio não
derruba mais o relatório: cada passo que quebra vira uma linha `FAIL` com o
motivo (e a dica `make migrate seed` quando faltam tabelas), e os demais passos
seguem medindo.

#### Modo alvo (`target=1`): o app VIVO, não esta árvore

A medição local responde sobre o `settings` do processo que a roda, nunca sobre
o app que atende a loja. Para a linha `production-readiness` da
[matriz canônica](../plans/GO-LIVE-READINESS-PLAN.md), use o modo alvo
(`scripts/release_readiness_target.py`). Ele não importa Django nem toca banco:

- lê o spec vivo com `doctl apps spec get` (só leitura; nenhum `update`);
- avalia o ambiente efetivo (app + componente) de cada componente que roda
  Django contra a **tabela única do dia D** (`DELTA` de
  `scripts/golive_spec_delta.py`, explicada em
  [go-live-delta-do-spec.md](../runbooks/go-live-delta-do-spec.md)), em quatro
  checks: perfil `production` (interruptores de ensaio), dinheiro e nota
  (`EFI_SANDBOX=false`, `FOCUS_NFE_ENVIRONMENT=producao`, Stripe `pk_live_`,
  segredos de produção colados; ausência reprova, porque o default do
  `settings` é de ensaio), as chaves que só se ligam no corte
  (`SHOPMAN_ADMIN_REQUIRE_2FA`, `SHOPMAN_GO_LIVE`) e as que já estão em dia e
  não podem sair; mais o job de release com `migration_safety` antes do `migrate`;
- sonda `/health/` e `/ready/` do domínio da API (`/ready/` com qualquer
  dependência fora de `ok` reprova, mesmo com 200).

Valor de segredo nunca é lido nem impresso; regra que dependa de um vira
`WARN`. Com `baseline=<spec guardado antes da troca>`, a troca de cada segredo
de produção se prova pelo cifrado que mudou, e o `WARN` some. É sempre estrito:
sai 1 enquanto houver qualquer `FAIL`. A lista do que colar no painel, chave a
chave, sai do mesmo avaliador: `.venv/bin/python scripts/golive_spec_delta.py`.

| Variável/flag | Default | Descrição |
|---------------|---------|-----------|
| `target=1` / `--target` | — | Liga o modo alvo |
| `context=...` / `--doctl-context=...` | `SHOPMAN_DOCTL_CONTEXT` | Contexto do `doctl` (hoje `shopman-do-app-admin`) |
| `app=...` / `--target-app=...` | `shopman-nelson` | Nome ou UUID do app |
| `target_spec=...` / `--target-spec=...` | — | Spec já baixado (pula o `doctl`) |
| `target_url=...` / `--target-url=...` | `https://api.boulangerie.com.br` | Base das sondas |
| `baseline=...` / `--target-baseline=...` | — | Spec guardado antes da troca: prova que os segredos de produção foram colados |
| `canais=...` / `--target-canais=...` | `pdv` | Canais que abrem nesta virada (`pdv`, `ifood`): o que só serve aos outros sai em `target.closed_channels`, sem reprovar |

```bash
make production-readiness target=1 context=shopman-do-app-admin
make production-readiness target=1 context=shopman-do-app-admin json=1
make production-readiness target=1 context=shopman-do-app-admin baseline="$HOME/Dev/golive-spec/antes.yaml"
make production-readiness target=1 context=shopman-do-app-admin canais=pdv,ifood
```

No **ensaio geral da virada** o mesmo gate roda contra o spec do dia D gerado
fora do vivo (`scripts/golive_ensaio.py depois`) e contra o app local com o
banco restaurado (`target_spec=<depois.ensaio.yaml> target_url=http://127.0.0.1:37210`).
Roteiro em [ensaio-geral-da-virada.md](../runbooks/ensaio-geral-da-virada.md).

---

### export_backup

**App:** `shopman.shop`
**Arquivo:** `shopman/shop/management/commands/export_backup.py`

Exporta o cofre de dados curados — as entidades não reconstruíveis (catálogo,
receitas, fornecedores/custos, regras, canais, copy, promoções, de-paras do
B.I.) — para um XLSX com uma aba por entidade, identidade por chave natural.
Guia completo: [backup-and-restore.md](../guides/backup-and-restore.md).

| Flag | Default | Descrição |
|------|---------|-----------|
| `--out` | `var/backups` | Diretório de saída |
| `--format` | `xlsx` | `xlsx` (um arquivo) ou `csv` (um arquivo por entidade, diff em git) |
| `--only` | — | Entidades específicas, separadas por vírgula |
| `--with-transactional` | — | Inclui abas somente-leitura de conferência (pedidos, ledger, caixa, pagamentos, fornadas); o import as recusa |

```bash
python manage.py export_backup
python manage.py export_backup --format csv --only products,recipes
python manage.py export_backup --with-transactional
```

O mesmo arquivo sai por `GET /api/v1/backstage/backup/export/` (permissão
`backstage.export_backup`) — o caminho sem shell de um deploy.

---

### import_backup

**App:** `shopman.shop`
**Arquivo:** `shopman/shop/management/commands/import_backup.py`

Importa um arquivo do `export_backup` de volta — upsert por chave natural, sem
apagar nada. **Dry-run por padrão**; falha fechado em aba desconhecida, coluna
renomeada e linha inválida (`full_clean` por linha). `--apply` roda numa
transação única: qualquer erro desfaz o arquivo inteiro.

| Flag | Default | Descrição |
|------|---------|-----------|
| `--apply` | — | Escreve de verdade (sem isso, só relata) |
| `--only` | — | Entidades específicas |
| `--force` | — | Obrigatório para `--apply` em produção (mesmo contrato do `seed`) |

```bash
python manage.py import_backup var/backups/backup-20260901-090000.xlsx
python manage.py import_backup var/backups/backup-20260901-090000.xlsx --apply
```

---

### export_backup_to_drive

**App:** `shopman.shop`
**Arquivo:** `shopman/shop/management/commands/export_backup_to_drive.py`

**Banco → Drive.** Sobe o cofre como planilha **Google Sheets nativa**,
atualizando sempre o mesmo arquivo (URL estável). Exige a ponte configurada
(`SHOPMAN_GOOGLE_SERVICE_ACCOUNT_FILE` + `SHOPMAN_BACKUP_DRIVE_FOLDER`); sem
ela, falha fechado apontando o guia. Zero dependência nova (PyJWT +
cryptography, já no lock).

| Flag | Default | Descrição |
|------|---------|-----------|
| `--name` | `shopman-backup` | Nome da planilha na pasta do Drive |
| `--only` | — | Entidades específicas |
| `--with-transactional` | — | Inclui as abas somente-leitura de conferência |

---

### import_backup_from_drive

**App:** `shopman.shop`
**Arquivo:** `shopman/shop/management/commands/import_backup_from_drive.py`

**Drive → banco.** Baixa a planilha curada como XLSX (fica em `var/backups/`,
auditável) e emenda no `import_backup`, que continua mandando: **dry-run por
padrão**, `--apply` numa transação única, `--force` obrigatório em produção.

| Flag | Default | Descrição |
|------|---------|-----------|
| `--name` | `shopman-backup` | Nome na pasta do Drive, ou id de arquivo |
| `--out` | `var/backups` | Onde guardar o XLSX baixado |
| `--apply` | — | Escreve de verdade (sem isso, só relata) |
| `--only` | — | Entidades específicas |
| `--force` | — | Obrigatório para `--apply` em produção |

---

### seed

**App:** `shop`
**Arquivo:** `instances/nelson/management/commands/seed.py`

Popula o banco com dados completos da Nelson Boulangerie: catálogo, estoque,
receitas, clientes, canais, pedidos, pagamentos com `Order.data.payment.intent_ref`,
sessões abertas, alertas, POS/KDS e superuser técnico `admin`.

| Flag | Default | Descrição |
|------|---------|-----------|
| `--flush` | — | Deleta TODOS os dados antes de popular |

```bash
# Popular banco
python manage.py seed

# Resetar e popular do zero
python manage.py seed --flush
```

**Variável de ambiente:** `ADMIN_PASSWORD` — senha do superuser técnico `admin`.
Em `DEBUG=true`, se ausente, cai para `"admin"` apenas para desenvolvimento local.
Fora de DEBUG, o comando falha se `ADMIN_PASSWORD` estiver ausente ou obviamente
fraca; isso evita staging/prod público com `admin/admin`.

Depois do seed em staging, crie o dono nominal e desative o `admin` técnico:

```bash
SHOPMAN_ADMIN_PASSWORD=<senha forte> python manage.py bootstrap_admin \
  --username pablo \
  --email pablo@example.com \
  --deactivate-seed-admin
```

### configure_shop_contact

**App:** `shop`
**Arquivo:** `shopman/shop/management/commands/configure_shop_contact.py`

Configura telefone, email e WhatsApp público da loja singleton de forma
idempotente. Use depois do seed ou em pre-prod/prod para garantir que
`home.public_config.whatsapp_url` esteja projetado no storefront.

| Flag | Default | Descrição |
|------|---------|-----------|
| `--name` | `SHOPMAN_SHOP_NAME` | Nome usado se a loja ainda não existir |
| `--phone` | `SHOPMAN_SHOP_PHONE` | Telefone público em E.164 BR, com ou sem `+` |
| `--email` | `SHOPMAN_SHOP_EMAIL` | Email público da loja |
| `--whatsapp` | `SHOPMAN_SHOP_WHATSAPP` | Número WhatsApp ou URL `wa.me` / `api.whatsapp.com` |
| `--dry-run` | — | Mostra o resultado sem salvar |

```bash
python manage.py configure_shop_contact \
  --phone 554333231997 \
  --email nelson@boulangerie.com.br
```

### bootstrap_admin

**App:** `shop`
**Arquivo:** `shopman/shop/management/commands/bootstrap_admin.py`

Cria ou atualiza um superuser nominal de forma idempotente, sem depender do
`createsuperuser` interativo. Use para bootstrap de staging/pre-prod/prod.

Reexecutar com a mesma senha preserva as sessões abertas do Admin e dos apps de
operador. Informar uma senha diferente continua invalidando as sessões antigas.
A mesma regra vale para `ensure_dev_superuser` no bootstrap de desenvolvimento/staging.

| Flag | Default | Descrição |
|------|---------|-----------|
| `--username` | `SHOPMAN_ADMIN_USERNAME` | Usuário administrativo nominal |
| `--email` | `SHOPMAN_ADMIN_EMAIL` | Email do usuário administrativo |
| `--password-env` | `SHOPMAN_ADMIN_PASSWORD` | Env var que contém a senha |
| `--deactivate-seed-admin` | — | Desativa o usuário técnico `admin` criado pelo seed |

---

### export_marketing_client

**App:** `shopman.backstage`
**Arquivo:** `shopman/backstage/management/commands/export_marketing_client.py`

Regenera, pela mesma fonte, o JSON Schema da projection v2, o OpenAPI 3.1 e o cliente
TypeScript do Marketing. `--check` é somente leitura e falha se qualquer byte estiver
stale; é a forma usada pelo Runtime Gate.

```bash
python manage.py export_marketing_client          # mudança intencional de contrato
python manage.py export_marketing_client --check  # CI/revisão
```

### diagnose_marketing

**App:** `shopman.shop`
**Arquivo:** `shopman/shop/management/commands/diagnose_marketing.py`

Snapshot read-only de comprovante, outbox, destinos, tentativas, reconciliação e
alertas. O bloco `shadow` confere vínculos do grafo, hashes, directives e
agregados e inventaria o legado ainda existente. Não serializa conteúdo,
destinatário ou PII, não chama provider e não altera estado.

O bloco `lanes` dá o estado de cada plataforma neste ambiente, sem chamar adapter:
`registered`, `switched_off` (flag desligada, escolha de operação; conta os destinos
parados na fila) ou `unconfigured` (flag ligada sem integração registrada; deixa o
resultado em `WARN`).

`shadow.status=GO` significa apenas que nenhuma divergência foi encontrada no
recorte consultado. Ele não autoriza rollout, não substitui o período observado
de 7–14 dias (ou volume acordado) e não libera o descarte do legado. Para esse
último, consulte separadamente `shadow.inventory.legacy.cleanup_status`.

| Flag | Default | Descrição |
|---|---|---|
| `--receipt` | todos | Filtra por UUID técnica do comprovante |
| `--platform` | `all` | Filtra por plataforma |
| `--json` | — | Saída única copiável para incidente |

Prefira o wrapper: `make marketing-diagnose receipt=<UUID> platform=<plataforma>`.

### process_marketing_outbox

**App:** `shopman.shop`
**Arquivo:** `shopman/shop/management/commands/process_marketing_outbox.py`

Reconcilia leases e publica outboxes commitadas para directives. Fica inerte quando
`SHOPMAN_MARKETING_OUTBOX_CONSUMER_ENABLED=false`. `--force` só é aceito em
development/test; não atravessa produção.

| Flag | Default | Descrição |
|---|---|---|
| `--limit` | `100` | Máximo por ciclo, limitado a 1.000 |
| `--lease-seconds` | `60` | Lease entre 10 e 900 segundos |
| `--worker-id` | UUID local | Identidade explícita do worker |
| `--watch` | — | Executa ciclos contínuos |
| `--interval` | `2.0` | Espera entre ciclos |
| `--force` | — | Ignora somente a flag em development/test |

### process_marketing_delivery

**App:** `shopman.shop`
**Arquivo:** `shopman/shop/management/commands/process_marketing_delivery.py`

Processa destinos aprovados pelo ledger durável. Cada plataforma resolve seu próprio
adapter, sem fallback; lease, consentimento, prazo, cancelamento e freeze são
revalidados. Resultado incerto é reconciliado por lookup, nunca repetido às cegas.

Além das flags de limite/lease/worker/watch/interval/force acima, aceita
`--with-outbox` e `--with-reconciliation`. O ensaio seguro é
`make marketing-simulator`, exclusivamente com `config.settings_marketing_demo` e
adapter `SIMULATION_ONLY`.

**No deployment não há componente próprio:** o `maintenance_worker` roda uma passada por
ciclo (300 s), logo depois de `process_marketing_outbox`, com
`--worker-id maintenance_worker:marketing-delivery --limit 20 --lease-seconds 300
--with-reconciliation` e a opção interna `quiet_disabled` (flag desligada = silêncio).
Latência e motivo no contrato.

Contrato e estado de rollout:
[`marketing-surface-contract.md`](marketing-surface-contract.md).

---

## Cron Recomendado

```cron
# Liberar holds expirados (a cada 10 min)
*/10 * * * * cd /app && python manage.py release_expired_holds

# Limpar idempotency keys (diário, 3h)
0 3 * * * cd /app && python manage.py cleanup_idempotency_keys

# Limpar tokens de auth (diário, 3h)
5 3 * * * cd /app && python manage.py auth_cleanup

# Limpar eventos processados (semanal, domingo 4h)
0 4 * * 0 cd /app && python manage.py customers_cleanup

# Reconciliação defensiva de pagamentos (diário, 4h30)
30 4 * * * cd /app && python manage.py reconcile_payments --since=1d

# Auditoria financeira diária (após fechamento)
45 4 * * * cd /app && python manage.py reconcile_financial_day --require-closing

# Worker de directives (systemd/supervisor, não cron)
# python manage.py process_directives --watch
```

### bake_alpha_tradi_daily

Só no alpha (`SHOPMAN_ENVIRONMENT=staging`) e só a TRADI: a fornada diária que
o dono aprovou em 29/10/2026 para a página do produto mostrar estoque de verdade
e o Google aceitar as Listagens locais gratuitas. Roda no `maintenance_worker`;
assa 20 baguetes uma vez por dia a partir das 7h, de segunda a sábado (a chave
de idempotência é a data). O caminho é a fornada avulsa da Produção
(`apply_quick_finish`): `WorkOrder`, `production_changed` e ledger `MAKE`.
Quando a massa falta, confirma a falta exata que o guardrail mediu, com
justificativa, como o operador faz na tela.

```bash
python manage.py bake_alpha_tradi_daily            # o que o worker roda
python manage.py bake_alpha_tradi_daily --dry-run  # diz o que faria
```

### compute_product_affinity

Recalcula `shop.ProductAffinity` — o que a casa vende junto — a partir das
cestas do último ano: pedidos do Orderman e o histórico externo do B.I.
(`shop/adapters/baskets.py`). É o sinal que substituiu "o item mais popular que
não está na sacola" no adicional do carrinho e do concierge.

```bash
python manage.py compute_product_affinity                      # respeita a cadência
python manage.py compute_product_affinity --force              # recalcula agora
python manage.py compute_product_affinity --dry-run            # mostra o top 10
python manage.py compute_product_affinity --window-days 180 --min-support 3
```

| Flag | Default | O que faz |
|---|---|---|
| `--window-days` | 365 | janela de cestas lidas |
| `--half-life-days` | 120 | aos N dias uma cesta vale metade |
| `--min-support` | 5 | mínimo de cestas em comum para o par virar linha |
| `--min-interval-hours` | 20 | não recalcula se a tabela for mais nova que isto (`0` desliga) |
| `--force` | — | recalcula mesmo com a tabela fresca |

⚠️ **A cadência mora aqui, não no worker.** O `maintenance_worker` roda o ciclo
a cada 5 minutos e não tem noção de "uma vez por noite"; um ano de cestas não
cabe nisso. Quem sabe quanto custa o cálculo é o comando, e o relógio é o
`computed_at` que a própria tabela já tem — sem bookkeeping nova. Por isso ele
pode ficar no ciclo sem custo: 99% das vezes sai na primeira consulta.

Roda no fim do ciclo do `maintenance_worker`, antes do `purge_sign_in_audit`.

### propose_product_attributes

Propõe `natureza`, `sabor` e `temperatura` por SKU a partir da **coleção
primária** do produto, para o gestor revisar. É a carga inicial do registro de
atributos (`shop.AttributeDefinition`).

```bash
python manage.py propose_product_attributes --dry-run
python manage.py propose_product_attributes
python manage.py propose_product_attributes --overwrite-derived
```

⚠️ **Proposta não é curadoria.** Tudo sai com `source="derived"` e
`reviewed=False`; o gestor revisa no Admin. O que ele escreveu à mão
(`source="manual"`) **nunca** é sobrescrito — nem com `--overwrite-derived`,
que só reescreve propostas anteriores.

Mercearia é desempatada por palavra-chave: geleia, mostarda, patê e queijo são
`acompanhamento` (comem-se com o pão); café em grão e chá em lata são `outro`
(saem pela porta). Coleção que não responde a pergunta deixa o atributo em
branco — ausência de dado é ausência de dado, e "combos" não tem natureza
própria: ele herda a dos componentes.

O `seed` chama este comando no fim, depois do catálogo e das coleções. **Num
deployment já no ar, ele precisa ser rodado à mão** — sem ele o registro fica
vazio e os pareamentos de `suggestion.complement` não casam com nada.

### prepare_ifood_catalog_review

**App:** shop
**Arquivo:** `shopman/shop/management/commands/prepare_ifood_catalog_review.py`

Produz relatório JSON local com snapshot remoto completo e candidatos canônicos ainda não revisados. Exige `--snapshot` (arquivo local) e `--channel` (ref local); somente SELECT, sem HTTP ou alterações. Não confirma vínculos nem autoriza publicação. Contrato e limites: [guia de revisão](../guides/IFOOD-CATALOG-REVIEW.md).

### capture_ifood_catalog

**App:** shop
**Arquivo:** `shopman/shop/management/commands/capture_ifood_catalog.py`

Captura respostas completas e releituras do catálogo em arquivo novo privado. Exige `--merchant-id`, `--catalog-id`, `--context` e `--output`; merchant deve coincidir com a configuração. Usa OAuth canônico e somente GET de catálogo na origem oficial, sem DB ou diretivas. [Contrato, limites e fluxo de revisão](../guides/IFOOD-CATALOG-REVIEW.md).
