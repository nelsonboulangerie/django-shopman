# Django Shopman — Makefile
#
# Uso rápido:
#   make test        → roda todos os testes
#   make test-utils  → roda testes do utils
#   make admin       → valida tudo de Admin/Unfold
#   make install     → instala deps + apps em modo editável

# Python: o .venv deste checkout; numa worktree (sem .venv), o .venv da árvore
# principal — nunca o `python` do PATH, cujo pyenv pode ter editable installs de
# worktrees mortas (CLAUDE.md). Ver o bloco "Worktree" logo abaixo.
GIT_MAIN_ROOT := $(patsubst %/.git,%,$(shell git rev-parse --path-format=absolute --git-common-dir 2>/dev/null))
PYTHON := $(if $(wildcard .venv/bin/python),$(CURDIR)/.venv/bin/python,$(or $(wildcard $(GIT_MAIN_ROOT)/.venv/bin/python),python))
ADMIN_URL := $(strip $(or $(url),$(URL)))
ADMIN_SCOPE_ARGS := $(if $(ADMIN_URL),--url $(ADMIN_URL),)
COMPOSE ?= docker compose
APP_COMPOSE := $(COMPOSE) --profile app
RELEASE_COMPOSE := $(COMPOSE) --profile release
NUXT_DIR := surfaces/storefront-nuxt
PWA_SURFACE := $(if $(filter storefront,$(app)),storefront-nuxt,$(app)-nuxt)
PWA_DIR := surfaces/$(PWA_SURFACE)
SHOPMAN_PYTHONPATH := $(CURDIR):$(CURDIR)/packages/buyman:$(CURDIR)/packages/cashman:$(CURDIR)/packages/craftsman:$(CURDIR)/packages/doorman:$(CURDIR)/packages/fiscalman:$(CURDIR)/packages/guestman:$(CURDIR)/packages/offerman:$(CURDIR)/packages/orderman:$(CURDIR)/packages/payman:$(CURDIR)/packages/refs:$(CURDIR)/packages/stockman:$(CURDIR)/packages/utils:$(CURDIR)/packages/watchman:$(CURDIR)/packages/conversational-commerce

# ── Worktree: testar o código DESTA árvore ────────────────────────────────
# Os editable installs do .venv apontam para a árvore principal. Medido em
# 25/11/2026 (DEV-2026-098): numa worktree, `.venv/bin/python -c "import
# shopman.orderman"` resolvia para o checkout PRINCIPAL — `make test-orderman`
# passava testando outro código. Com a worktree à frente no PYTHONPATH, todo
# `shopman.*` e `conversational_commerce` resolvem aqui (`python3
# scripts/local_ci.py origin` prova). No checkout principal e na CI (onde o
# checkout É a raiz) nada muda.
ifneq ($(GIT_MAIN_ROOT),)
ifneq ($(realpath $(CURDIR)),$(realpath $(GIT_MAIN_ROOT)))
export PYTHONPATH := $(SHOPMAN_PYTHONPATH)$(if $(PYTHONPATH),:$(PYTHONPATH),)
endif
endif

.PHONY: ruff placar estado brief check-nuxt-public surfaces surfaces-types surfaces-lint test-surface-registry test-operator-components test-operator-ux test-operator-audit-close theme-baselines theme-baselines-accept operator-visual new-surface help install test test-refs test-utils test-watchman test-conversational-commerce test-offerman test-stockman test-craftsman test-orderman test-payman test-guestman test-doorman test-buyman test-cashman test-framework test-shop-heavy test-shop-rest test-backstage-seed test-backstage-heavy test-backstage-rest test-counter-agent test-migrations migrations-pending migrations-plan test-silent-swallow constitution-guards deploy-spec-drift deploy-spec-apply adr-governance docs-governance orchestrator-governance canonical-docs required-checks-drift marketing-capacity marketing-diagnose marketing-docs marketing-drills marketing-simulator test-runtime-preflight test-runtime load-test storefront-e2e pwa test-coverage lint omotenashi-qa omotenashi-browser-qa omotenashi-browser-ci admin-csp-gate admin admin-update admin-ui admin-ui-ci admin-ui-maturity admin-ui-strict admin-ui-surfaces admin-ui-test admin-ui-update unfold unfold-ci unfold-maturity unfold-strict unfold-surfaces unfold-update lint-unfold lint-unfold-maturity clean migrate run nuxt dev seed coverage fonts up down logs db-shell diagnose-runtime diagnose-worker diagnose-payments diagnose-webhooks diagnose-health release-readiness release-readiness-strict alpha-readiness production-readiness production-contract reconcile-financial-day audit-branches smoke-gateways smoke-gateways-sandbox deploy-env-check deploy-check deploy-build deploy-release deploy-up deploy-down deploy-logs deploy-ps collectstatic

help: ## Mostra este help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-22s\033[0m %s\n", $$1, $$2}'

# ── Setup ─────────────────────────────────────────────────────────────

install: ## Instala deps + apps da suite em modo editável
	# ⚠️ `-c constraints.txt` não é zelo: sem ele a suíte valida um conjunto e a
	# imagem sobe outro. Medido em 01/09: 40 dos 100 pinos divergiam, incluindo
	# um bump de MINOR do DRF (3.17→3.18) e três releases de Django. O próprio
	# `scripts/check_constraints.py` já dizia a regra — "o valor do pin é ser a
	# versão que a suíte viu" — e o `test-constraints` só confere COBERTURA, não
	# igualdade. Verde aqui passa a significar verde no que sobe.
	$(PYTHON) -m pip install --upgrade pip
	$(PYTHON) -m pip install -c constraints.txt "Django>=6.1,<6.2" "djangorestframework>=3.17,<4.0" "django-filter>=25.2,<27.0" \
		"drf-spectacular>=0.29,<1.0" \
		"django-csp>=4.0,<5.0" \
		"django-ratelimit>=4.1,<5.0" \
		"django-eventstream>=5.3,<6.0" \
		"django-import-export>=4.4,<5.0" \
		"django-unfold>=0.107,<0.111" \
		"daphne>=4.2,<5.0" \
		"redis>=5.1,<9.0" \
		"psycopg[binary,pool]>=3.2,<4.0" \
		"python-dotenv>=1.0,<2.0" \
		"pywebpush>=2.5,<3.0" \
		"django-storages[s3]>=1.14,<2.0" \
		"qrcode[pil]>=7.4,<9.0" \
		"locust>=2.24,<3.0" \
		"pytest-timeout>=2.3,<3.0" \
		"pytest-playwright>=0.7,<0.11" \
		"ruff>=0.15,<1.0" \
		"pytest-xdist>=3.6,<4.0" \
		phonenumbers pytest pytest-django pytest-cov
	# Instala cada app em modo editável, SOB os mesmos pinos: sem `-c` aqui o pip
	# resolve a dependência transitiva do zero (12/11/2026: o `erpbrasil.edoc` 3.3.0
	# saiu de manhã, puxou `erpbrasil-assinatura` 1.9 → `pyOpenSSL<24.3`, e o
	# backtrack tentou compilar PyYAML 6.0 do fonte; todo PR do dia ficou vermelho).
	$(PYTHON) -m pip install -c constraints.txt -e packages/refs
	$(PYTHON) -m pip install -c constraints.txt -e packages/utils
	$(PYTHON) -m pip install -c constraints.txt -e packages/watchman
	$(PYTHON) -m pip install -c constraints.txt -e packages/offerman
	$(PYTHON) -m pip install -c constraints.txt -e packages/stockman
	$(PYTHON) -m pip install -c constraints.txt -e packages/craftsman
	$(PYTHON) -m pip install -c constraints.txt -e packages/guestman
	$(PYTHON) -m pip install -c constraints.txt -e packages/doorman
	$(PYTHON) -m pip install -c constraints.txt -e packages/orderman
	$(PYTHON) -m pip install -c constraints.txt -e packages/payman
	$(PYTHON) -m pip install -c constraints.txt -e packages/buyman
	$(PYTHON) -m pip install -c constraints.txt -e packages/fiscalman
	$(PYTHON) -m pip install -c constraints.txt -e packages/cashman
	$(PYTHON) -m pip install -c constraints.txt -e packages/conversational-commerce
	$(PYTHON) -m pip install -c constraints.txt -e .
	@echo "✓ Dependências instaladas"

# ── Testes ────────────────────────────────────────────────────────────

# Os 14 pacotes independentes juntos. Existe para a matriz do CI ter um alvo só com
# tudo que é rápido — na prática ~1 min somado, contra ~12 do framework. Sem
# ele, ou o CI listava treze entradas de matriz (treze `make install`, cada um
# custando mais que o teste) ou os cores voltavam a esperar o framework.
test-cores: test-refs test-utils test-watchman test-offerman test-stockman test-craftsman test-orderman test-payman test-guestman test-doorman test-buyman test-fiscalman test-cashman test-conversational-commerce ## Todos os pacotes do Core
	@echo "✓ Cores passaram"

test: test-refs test-utils test-watchman test-offerman test-stockman test-craftsman test-orderman test-payman test-guestman test-doorman test-buyman test-fiscalman test-cashman test-conversational-commerce test-framework test-counter-agent ## Roda todos os testes
	@echo "✓ Todos os testes passaram"

# ── Por que NÃO tem `-x` (fail-fast) em nenhum alvo ───────────────────────
# O `-x` para na PRIMEIRA falha. Num repositório com uma sessão por vez isso é
# um atalho; aqui, com dezenas de worktrees em paralelo, ele é a engrenagem
# central do defeito que este projeto vive tendo: quem vê UMA falha conserta
# UM site, e o irmão idêntico no mesmo arquivo sobrevive calado.
#
# A prova está no histórico: `record_payment_reconciliation_failure` existe em
# 3 lugares e falta nos `except PaymentError: pass` de authorize e capture;
# `notification.py` tem o comentário de um conserto e dois irmãos ainda em
# `logger.debug`. 404 commits `fix(` contra 352 `feat(` em 1.527.
#
# Sem `-x`, uma rodada mostra o estrago inteiro — que é a informação de que o
# autor precisa para consertar a CLASSE em vez do site. Custa alguns minutos de
# runner e economiza o ciclo inteiro de descobrir a segunda falha depois.
# (O `fail-fast: false` da matriz do CI já seguia essa lógica; aqui o Makefile
# passa a concordar com ela.) Ver `make test-silent-swallow`.
test-refs: ## Testes do shopman.refs
	@echo "── Refs ──"
	cd packages/refs && $(PYTHON) -m pytest -q

test-utils: ## Testes do shopman.utils
	@echo "── Utils ──"
	cd packages/utils && $(PYTHON) -m pytest -q

test-watchman: ## Testes do shopman.watchman
	@echo "── Watchman ──"
	cd packages/watchman && $(PYTHON) -m pytest -q

# Pacote puro, sem Django (ADR-049). `PYTHONPATH` fixo no próprio pacote: a
# `.venv` pode ter uma instalação editável apontando para OUTRO checkout, e a
# suíte passaria testando o código errado. `-p no:django`: a `.venv` tem
# pytest-django, e carregá-lo aqui apagaria a prova de que o pacote não precisa
# de Django. A suíte bloqueia a rede (conftest do pacote).
test-conversational-commerce: ## Testes do conversational_commerce (sem Django, sem rede)
	@echo "── Conversational commerce ──"
	cd packages/conversational-commerce && PYTHONPATH="$(CURDIR)/packages/conversational-commerce" $(PYTHON) -m pytest -q -p no:django

test-offerman: ## Testes do shopman.offering
	@echo "── Offerman ──"
	cd packages/offerman && $(PYTHON) -m pytest -q

test-stockman: ## Testes do shopman.stocking
	@echo "── Stockman ──"
	cd packages/stockman && $(PYTHON) -m pytest -q

test-craftsman: ## Testes do shopman.crafting
	@echo "── Craftsman ──"
	cd packages/craftsman && $(PYTHON) -m pytest -q

test-orderman: ## Testes do shopman.orderman
	@echo "── Orderman ──"
	cd packages/orderman && $(PYTHON) -m pytest -q

test-payman: ## Testes do shopman.payments
	@echo "── Payman ──"
	cd packages/payman && $(PYTHON) -m pytest -q

test-guestman: ## Testes do shopman.customers
	@echo "── Guestman ──"
	cd packages/guestman && $(PYTHON) -m pytest -q

test-doorman: ## Testes do shopman.auth
	@echo "── Doorman ──"
	cd packages/doorman && $(PYTHON) -m pytest -q

test-buyman: ## Testes do shopman.buyman (compras)
	@echo "── Buyman ──"
	cd packages/buyman && $(PYTHON) -m pytest -q

test-fiscalman: ## Testes do shopman.fiscalman (fiscal)
	@echo "── Fiscalman ──"
	cd packages/fiscalman && $(PYTHON) -m pytest -q

test-cashman: ## Testes do shopman.cashman (caixa: terminal, turno, livro)
	@echo "── Cashman ──"
	cd packages/cashman && $(PYTHON) -m pytest -q

test-framework: test-shop test-storefront test-backstage ## Testes do framework (orquestração)
	@echo "✓ Framework passou"

# Os três apps separados existem para a MATRIZ do CI: rodavam em série num alvo
# só, e o relógio era a soma. Em paralelo o gate passa a esperar só o backstage.
#
# ⚠️ O backstage é o gargalo do CI inteiro, e a medição diz exatamente onde.
# Rodada 33054774968: o passo de pytest levou 19min04s contra 4min do segundo
# colocado. Rodando local com `--durations=50` (922s, 2.278 testes) o perfil é
# brutalmente desigual:
#
#   * 14 testes  → 569s (61,7% do relógio). TODOS chamam o `seed`.
#   * 2.264 testes → 353s (0,156s cada). Perfeitamente saudáveis.
#   * o 15º mais lento cai para 4,8s — o penhasco é vertical.
#
# Não é suíte lenta: são 14 chamadas de `seed` (dois anos de histórico, 25s a
# 75s cada) empilhadas em série. O custo fixo NÃO é culpado — criar o banco e
# aplicar as migrações inteiras custa 4,3s, e a coleta dos 2.278 testes, 1,1s.
# Por isso `--no-migrations`/`--reuse-db` foram descartados: economizariam
# segundos e comprariam risco (a garantia de que o grafo aplica num banco zerado
# é do `make test-migrations`, não daqui).
#
# O que sobra é distribuir o trabalho: `-n auto` (pytest-xdist) dá um banco de
# teste por worker e espalha os 14 pesados. No CI (runner dedicado, 4 vCPU) o
# passo de pytest caiu de 19min04s para 8min00s — 2,38x. Local (4P+4E), 922s
# → 451s.
#
# Determinismo: três rodadas seguidas em paralelo deram o MESMO resultado da
# rodada em série (2.256 passed, 22 skipped, 24 subtests). Nenhum teste
# dependente de ordem apareceu — o `shopman/conftest.py` já isola o estado de
# processo que vazava entre testes, e worker em processo separado ajuda em vez
# de atrapalhar. ⚠️ O relógio LOCAL não serve de medida: a máquina de dev roda
# várias sessões juntas e a mesma configuração deu 451s, 1181s e 1830s nas três
# rodadas, com resultado idêntico. Para medir, use o CI.
# ⚠️ `--dist loadfile` foi MEDIDO e é pior (690s): prende os 4 testes de
# `test_nelson_seed_operational.py` no mesmo worker e o arquivo vira o caminho
# crítico. A distribuição por teste (padrão do `-n`) é a que equilibra.
#
# 🔭 Próximo ganho, se um dia doer de novo: os testes que só LEEM o catálogo
# semeado (`test_manual_labels_match_piece_weight`, `test_apply_product_
# measurements_matches_seed`, `test_seed_forecast_history`) poderiam dividir UM
# seed em vez de pagar um cada. Os de `--flush`/idempotência não podem — semear
# do zero é literalmente o que eles provam.
test-shop: ## Orquestrador
	@echo "── Shop ──"
	$(PYTHON) -m pytest shopman/shop/tests -q -n auto

# ── Shard do shop ─────────────────────────────────────────────────────────
# Mesmo desenho do backstage logo abaixo, pelo mesmo motivo: com o backstage
# fatiado, o `test-shop` virou o caminho crítico do Runtime Gate. Na fila de
# merge de 30/09 o job levou 18min12s (#1280) e 20min00s (#1279), contra
# 17min30s e 19min18s do `Backstage rest`, o segundo colocado.
#
# Critério da divisão: TEMPO por arquivo, medido. Uma rodada local inteira com
# `--junitxml` (30/09, 10.569 testes) somou ~1.336s de teste, sem contar a
# criação do banco de cada worker. Não há penhasco como no backstage: o arquivo
# mais pesado vale 93s (7%). Os 15 abaixo, os mais pesados em ordem, somam ~672s
# e ficam num shard; os outros 452 arquivos somam ~662s e ficam no outro. São
# seeds completos, migrações revertidas e reaplicadas, varreduras do repositório
# e a leva de estresse da sugestão.
#
# Conferido por coleta: 420 + 10.149 = 10.569, exatamente o que o alvo inteiro
# coleta, sem id repetido. Relógio local (30/09, uma rodada por vez, duas
# rodadas): `heavy` 161s e 167s, `rest` 176s e 180s. Uma rodada anterior, com a
# máquina mais carregada, deu 402s para o `heavy` — o aviso do backstage vale
# aqui também.
#
# ⚠️ Arquivo novo cai no `rest` por construção. Se um dia o `rest` voltar a ser
# o caminho crítico, meça de novo (a mesma rodada com `--junitxml`) e mova os
# pesados para cá; olhe o CI para o relógio, não a máquina local.
#
# ⚠️ A mesma garantia de união e disjunção do backstage: um alvo é `<lista>`, o
# outro é `<tudo> --ignore=<lista>`. Arquivo renomeado ou apagado sem sair da
# lista reprova ALTO no shard `heavy` (`pytest caminho/que/nao/existe.py` é erro).
#
# O `test-shop` acima continua rodando TUDO numa invocação só, para `make test`
# e para quem roda local. Os dois alvos abaixo existem para a matriz do CI.
SHOP_HEAVY_TESTS := \
	shopman/shop/tests/test_admin.py \
	shopman/shop/tests/test_apply_grocery_catalog.py \
	shopman/shop/tests/test_apply_product_brands.py \
	shopman/shop/tests/test_deploy_component_selection.py \
	shopman/shop/tests/test_external_adapter_debug_gate.py \
	shopman/shop/tests/test_import_boundaries.py \
	shopman/shop/tests/test_marketing_approval.py \
	shopman/shop/tests/test_marketing_delivery_aggregate.py \
	shopman/shop/tests/test_marketing_delivery_attempts.py \
	shopman/shop/tests/test_marketing_delivery_recovery.py \
	shopman/shop/tests/test_marketing_outbox.py \
	shopman/shop/tests/test_pos_cash_ledger.py \
	shopman/shop/tests/test_seed_rule_configs.py \
	shopman/shop/tests/test_setup_operators.py \
	shopman/shop/tests/test_suggestion_stress.py

test-shop-heavy: ## Shop — os 15 arquivos mais pesados (shard do CI)
	@echo "── Shop (arquivos pesados) ──"
	$(PYTHON) -m pytest $(SHOP_HEAVY_TESTS) -q -n auto

test-shop-rest: ## Shop — todo o resto (todas as partes juntas)
	@echo "── Shop (resto) ──"
	$(PYTHON) -m pytest shopman/shop/tests -q -n auto $(addprefix --ignore=,$(SHOP_HEAVY_TESTS))

# ── shop rest partido por PESO MEDIDO (DEV-2026-098) ───────────────────────
# Com o backstage partido (seed/rest), a vigia de tempo apontou na primeira
# leitura (25/11) o `Shop rest` como o novo patamar do Runtime Gate: 12,3 min
# p50 na fila, acima do teto de 12 de scripts/ci-time-budget.json. Mesmo
# mecanismo do backstage, logo abaixo: scripts/test_shards.py parte o `rest`
# pelos pesos de scripts/test-shard-weights.json (recursivo: o shop tem testes
# em subpastas). A CI roda `rest-1..N`; o `test-shop-rest` inteiro segue local.
# Mudar o número de partes: aqui E na matriz `tests-shop-shards` do
# runtime-gate.yml E no COVERAGE_SHARDS do Coverage Gate (teste confere).
SHOP_REST_PARTS := 2

test-shop-rest-%: ## Shop rest, parte K de SHOP_REST_PARTS (CI): make test-shop-rest-1
	@echo "── Shop (resto) parte $*/$(SHOP_REST_PARTS) ──"
	@files="$$(python3 scripts/test_shards.py --part $*/$(SHOP_REST_PARTS) shopman/shop/tests $(addprefix --exclude ,$(SHOP_HEAVY_TESTS)))" && \
		test -n "$$files" && $(PYTHON) -m pytest $$files -q -n auto

test-storefront: ## Loja (API headless)
	@echo "── Storefront ──"
	$(PYTHON) -m pytest shopman/storefront/tests -q -n auto

test-backstage: ## Operador (POS, KDS, produção, caixa, B.I.)
	@echo "── Backstage ──"
	$(PYTHON) -m pytest shopman/backstage/tests -q -n auto

# ── Shard do backstage ────────────────────────────────────────────────────
# O `-n auto` acima resolveu o RISCO — o step estourando o teto do job, que já
# expulsou PR inocente da fila (#361). Não resolveu o RELÓGIO. Medindo três
# rodadas da fila de merge em 29/08, o JOB `test-backstage` (install + step)
# levou 12min26s, 12min55s e 12min42s. O segundo colocado, `test-shop`, levou
# 4min25s, 5min26s e 5min06s. O gate inteiro espera o backstage e mais ninguém —
# e os ~200-300 testes que os nove WPs da auditoria vão somar entram todos aqui.
#
# A mesma medição que denunciou os 14 testes de `seed` desenha a divisão: são
# exatamente 7 ARQUIVOS, e eles valem 62% do relógio. Um shard leva os 7, o
# outro leva os outros 159.
#
# ⚠️ A lista mora numa variável SÓ. Um alvo é `<lista>`, o outro é
# `<tudo> --ignore=<lista>` — então união e disjunção são por construção, e
# nenhum arquivo pode cair fora dos dois. Conferido por coleta: 16 + 2417 =
# 2433, que é exatamente o que o alvo inteiro coleta. Erro de digitação também
# não passa calado: `pytest caminho/que/nao/existe.py` é ERRO (o `--ignore` do
# outro alvo é que seria no-op), e o shard nomeado reprova alto.
#
# ⚠️ Para conferir o EQUILÍBRIO dos dois shards, olhe o CI — nunca o relógio
# local. O comentário acima já registra por quê: a mesma configuração deu 451s,
# 1181s e 1830s em três rodadas nesta máquina, com resultado idêntico.
#
# ⚠️ Cada shard continua com o `-n auto` padrão, que distribui por TESTE.
# `--dist loadfile` já foi medido e é pior (ver acima): prenderia os 4 testes de
# `test_nelson_seed_operational.py` no mesmo worker.
#
# O `test-backstage` acima continua rodando TUDO numa invocação só — é o que
# `make test` e o desenvolvedor local querem. Os alvos abaixo (hoje três:
# seed, heavy e rest) existem para a matriz do CI, onde os jobs correm em
# paralelo de verdade.
BACKSTAGE_SEED_TESTS := \
	shopman/backstage/tests/test_apply_product_measurements_matches_seed.py \
	shopman/backstage/tests/test_manual_labels_match_piece_weight.py \
	shopman/backstage/tests/test_nelson_seed_operational.py \
	shopman/backstage/tests/test_refresh_seed_dates.py \
	shopman/backstage/tests/test_refresh_seed_dates_na_virada.py \
	shopman/backstage/tests/test_seed_flush_keeps_alias_curation.py \
	shopman/backstage/tests/test_seed_flush_keeps_terminal_config.py \
	shopman/backstage/tests/test_seed_forecast_history.py

test-backstage-seed: ## Backstage — só os testes que semeiam o banco (todas as partes juntas)
	@echo "── Backstage (semeia o banco) ──"
	$(PYTHON) -m pytest $(BACKSTAGE_SEED_TESTS) -q -n auto

# ── seed e rest partidos por PESO MEDIDO (DEV-2026-098) ────────────────────
# Benchmark de 25/11 (evidence/ci-dx-098/): com 8 vCPU o passo de teste do
# `seed` acelerou 1,95x e o do `rest` 1,47x; os outros jobs quase nada. Dois
# runners grátis de 4 vCPU somam os 8 de um pago: partir esses dois shards dá o
# mesmo ganho sem custo. A CI roda `seed-1..N` e `rest-1..N` (matriz do
# runtime-gate.yml); `test-backstage-seed`/`-rest` inteiros seguem para uso local.
#
# A partição é do `scripts/test_shards.py`: LPT guloso pelos segundos de
# `scripts/test-shard-weights.json`, determinístico, união e disjunção por
# construção, arquivo novo entra com o peso mediano, parte vazia é ERRO (pytest
# sem argumento rodaria outra suíte). `scripts/check_test_cost.py` (`make
# test-cost`) reprova shard desequilibrado (> 1,25x), peso de arquivo morto e
# teste que chama o seed completo fora do `seed`/`heavy`. A vigia agendada
# (ci-time-watch.yml) compara o relógio real com scripts/ci-time-budget.json.
# Mudar o número de partes: aqui E na matriz do runtime-gate.yml e na lista do
# Coverage Gate (scripts/tests/test_local_ci.py confere que os três concordam).
BACKSTAGE_SEED_PARTS := 2
BACKSTAGE_REST_PARTS := 2
SHARD_SPLIT = python3 scripts/test_shards.py

test-backstage-seed-%: ## Backstage seed, parte K de BACKSTAGE_SEED_PARTS (CI): make test-backstage-seed-1
	@echo "── Backstage (semeia o banco) parte $*/$(BACKSTAGE_SEED_PARTS) ──"
	@files="$$($(SHARD_SPLIT) --part $*/$(BACKSTAGE_SEED_PARTS) $(BACKSTAGE_SEED_TESTS))" && test -n "$$files" && \
		$(PYTHON) -m pytest $$files -q -n auto

# ── Terceiro shard do backstage: os pesados do `rest` ─────────────────────
# Em 06/11/2026 o `rest` estourou o teto de 30 min do step: o job 127686511444
# (PR #2143) terminou "10225 passed ... in 1792.68s (0:29:52)" e morreu no
# timeout, e o 127687615016 (fila do #2154) morreu antes de terminar. Tirou o
# #2154 da fila e derrubaria todo PR que entrasse nela.
#
# Critério: TEMPO por arquivo, medido (o mesmo do shop). Uma rodada local do
# `rest` inteiro com `--junitxml` (06/11, 426 arquivos fora os 7 do seed) somou
# ~1.832s de teste. Os 24 arquivos abaixo, os mais pesados em ordem, somam
# ~919s (50,2%); os outros 402 somam ~913s. Não há penhasco: o mais pesado
# (`test_admin_smoke`, 218 testes) vale 109s, 6%.
#
# ⚠️ Arquivo novo cai no `rest` por construção, que é o shard que cresce. Se
# ele voltar a encostar no teto, meça de novo (a mesma rodada com
# `--junitxml`) e mova os pesados para cá; olhe o CI para o relógio.
#
# ⚠️ União e disjunção continuam por construção: o `heavy` é `<lista>`, o
# `rest` é `<tudo> --ignore=<seed> --ignore=<heavy>`. Arquivo renomeado ou
# apagado sem sair da lista reprova ALTO no `heavy`.
BACKSTAGE_HEAVY_TESTS := \
	shopman/backstage/tests/test_a11y_keyboard.py \
	shopman/backstage/tests/test_admin_merge_undo.py \
	shopman/backstage/tests/test_admin_renders_with_rows.py \
	shopman/backstage/tests/test_admin_smoke.py \
	shopman/backstage/tests/test_api_catalog_surface.py \
	shopman/backstage/tests/test_api_client_pwa_update.py \
	shopman/backstage/tests/test_api_customers.py \
	shopman/backstage/tests/test_api_marketing_surface.py \
	shopman/backstage/tests/test_api_notifications.py \
	shopman/backstage/tests/test_api_production_surface.py \
	shopman/backstage/tests/test_api_purchase_count.py \
	shopman/backstage/tests/test_bi_forecast.py \
	shopman/backstage/tests/test_catalog_product_components.py \
	shopman/backstage/tests/test_cenarios_de_bi_aproveitamento.py \
	shopman/backstage/tests/test_certificate_expiry.py \
	shopman/backstage/tests/test_ficha_feita_na_hora.py \
	shopman/backstage/tests/test_import_batch_migration.py \
	shopman/backstage/tests/test_massa_de_cada_peca.py \
	shopman/backstage/tests/test_pos_headless_surface_contract.py \
	shopman/backstage/tests/test_saved_views.py \
	shopman/backstage/tests/test_seed_bootstrap_recipe_book.py \
	shopman/backstage/tests/test_seed_liquid_base_unit.py \
	shopman/backstage/tests/test_seed_preparation_shelf_life.py \
	shopman/backstage/tests/test_seed_sem_futuro.py

test-backstage-heavy: ## Backstage — os 24 arquivos mais pesados fora do seed (todas as partes juntas)
	@echo "── Backstage (arquivos pesados) ──"
	$(PYTHON) -m pytest $(BACKSTAGE_HEAVY_TESTS) -q -n auto

# 25/11 (DEV-2026-098): com seed/rest do backstage e rest do shop partidos, o
# `heavy` virou o job mais longo do Runtime Gate (12,6 min, run 45688139461).
# Mesmo mecanismo: partido por peso medido; a CI roda heavy-1..N.
BACKSTAGE_HEAVY_PARTS := 2

test-backstage-heavy-%: ## Backstage heavy, parte K de BACKSTAGE_HEAVY_PARTS (CI): make test-backstage-heavy-1
	@echo "── Backstage (arquivos pesados) parte $*/$(BACKSTAGE_HEAVY_PARTS) ──"
	@files="$$($(SHARD_SPLIT) --part $*/$(BACKSTAGE_HEAVY_PARTS) $(BACKSTAGE_HEAVY_TESTS))" && test -n "$$files" && \
		$(PYTHON) -m pytest $$files -q -n auto

test-backstage-rest: ## Backstage — todo o resto (todas as partes juntas)
	@echo "── Backstage (resto) ──"
	$(PYTHON) -m pytest shopman/backstage/tests -q -n auto $(addprefix --ignore=,$(BACKSTAGE_SEED_TESTS) $(BACKSTAGE_HEAVY_TESTS))

test-backstage-rest-%: ## Backstage rest, parte K de BACKSTAGE_REST_PARTS (CI): make test-backstage-rest-1
	@echo "── Backstage (resto) parte $*/$(BACKSTAGE_REST_PARTS) ──"
	@files="$$($(SHARD_SPLIT) --part $*/$(BACKSTAGE_REST_PARTS) shopman/backstage/tests $(addprefix --exclude ,$(BACKSTAGE_SEED_TESTS) $(BACKSTAGE_HEAVY_TESTS)))" && \
		test -n "$$files" && $(PYTHON) -m pytest $$files -q -n auto

test-cost: ## Gate: seed completo contado, quem semeia no shard certo, shards partidos completos e equilibrados
	python3 scripts/check_test_cost.py

shard-weights: ## Re-mede os pesos dos shards com o junit de filas verdes (a mediana de vários): make shard-weights run="<id> <id> <id>"
	@test -n "$(run)" || (echo 'uso: make shard-weights run="<ids de runs verdes do Runtime Gate no merge_group>"' >&2; exit 2)
	@dir="$$(mktemp -d)" && for id in $(run); do gh run download $$id --pattern 'junit-*' -D "$$dir/$$id" || exit 1; done && \
		python3 scripts/test_shards.py --measure "$$dir"/*/*/*.xml && python3 scripts/check_test_cost.py

print-%: ## Imprime uma variável do Makefile (as travas leem as listas daqui: uma fonte só)
	@echo $($*)

# O agente do balcão vive fora de `shopman/` (é programa de OUTRA máquina), então
# ficava de fora da suíte — justo o processo que roda sozinho no balcão, sem
# ninguém olhando. Os testes dele travam os cinco bytes do ESC/POS, o `-o raw`
# que impede o CUPS de imprimir o comando, e a recusa de quem não tem token.
test-counter-agent: ## Testes do agente do balcão (tools/pos-counter-agent)
	@echo "── Agente do balcão ──"
	$(PYTHON) -m pytest tools/pos-counter-agent -q

test-migrations: ## Gate de migrations: nada sem migration + schema limpo do zero + grafo consistente
	@echo "── Migrations gate ──"
	$(PYTHON) scripts/check_migrations.py $(if $(json),--json,)

migrations-pending: ## O que o próximo deploy VAI migrar no banco de DATABASE_URL, e o que ali é destrutivo (leitura)
	@test -n "$$DATABASE_URL" || { \
	  echo "DATABASE_URL não definida — este alvo lê o banco do alpha/produção, não o local." >&2; \
	  echo "Pegue a connection string no painel da DigitalOcean (Databases → Connection details)" >&2; \
	  echo "e rode: DATABASE_URL='postgresql://...' make migrations-pending" >&2; \
	  echo "Procedimento completo: docs/runbooks/backup-e-restore.md" >&2; \
	  exit 1; }
	@echo "── Migrações pendentes ──"
	$(PYTHON) manage.py migration_safety --report $(if $(json),--json,)

migrations-plan: ## O plano INTEIRO (aplicadas + pendentes) do banco de DATABASE_URL — leitura crua do Django
	@test -n "$$DATABASE_URL" || { echo "DATABASE_URL não definida (ver 'make migrations-pending')." >&2; exit 1; }
	$(PYTHON) manage.py showmigrations --plan

marketing-capacity: ## Gate local isolado: 200k candidatos + 20k targets, sem provider
	@echo "── Marketing capacity 2× (banco de teste descartável; sem provider) ──"
	SHOPMAN_RUN_MARKETING_CAPACITY=1 DATABASE_URL='' DJANGO_SETTINGS_MODULE=config.settings_test \
	PYTHONPATH="$(CURDIR):$(CURDIR)/packages/buyman:$(CURDIR)/packages/cashman:$(CURDIR)/packages/craftsman:$(CURDIR)/packages/doorman:$(CURDIR)/packages/fiscalman:$(CURDIR)/packages/guestman:$(CURDIR)/packages/offerman:$(CURDIR)/packages/orderman:$(CURDIR)/packages/payman:$(CURDIR)/packages/refs:$(CURDIR)/packages/stockman:$(CURDIR)/packages/utils" \
	$(PYTHON) -m pytest shopman/shop/tests/test_marketing_capacity.py -q -s --durations=3 \
		--log-disable=shopman.operational

marketing-diagnose: ## Snapshot Marketing read-only/sem PII (receipt=UUID platform=... opcionais)
	DJANGO_SETTINGS_MODULE="$${DJANGO_SETTINGS_MODULE:-config.settings_test}" PYTHONPATH="$(SHOPMAN_PYTHONPATH)" $(PYTHON) manage.py diagnose_marketing --json $(if $(receipt),--receipt $(receipt),) $(if $(platform),--platform $(platform),)

# ⚠️ Este alvo exige o `.venv` — e recusa rodar sem ele em vez de cair no `python`
# global. O artefato gerado depende da VERSÃO do pydantic (2.13 publica docstring de
# dataclass como `description`; 2.12 não), então um interpretador fora do
# `constraints.txt` escreve um contrato que o gate do CI recusa, sem erro nenhum na
# hora. Numa worktree, onde não há `.venv`, era exatamente o que acontecia.
marketing-client: ## Regera contrato, OpenAPI e cliente TS do Marketing (check=1 só confere)
	@[ -x "$(PYTHON)" ] || { echo "marketing-client precisa do .venv (make install) ou de PYTHON=<caminho do venv>"; exit 1; }
	DATABASE_URL='' DJANGO_SETTINGS_MODULE=config.settings_test PYTHONPATH="$(SHOPMAN_PYTHONPATH)" \
	$(PYTHON) manage.py export_marketing_client $(if $(check),--check,)

marketing-docs: ## Confere docs, rotas e probes de deploy do Marketing contra o HEAD
	$(PYTHON) scripts/check_marketing_docs.py

marketing-drills: ## Oito drills sintéticos locais; zero provider/escrita externa
	DATABASE_URL='' DJANGO_SETTINGS_MODULE=config.settings_test PYTHONPATH="$(SHOPMAN_PYTHONPATH)" $(PYTHON) -m pytest -q \
		shopman/shop/tests/test_marketing_outbox.py::test_stale_lease_is_observably_requeued_and_reclaimable \
		shopman/shop/tests/test_marketing_delivery_recovery.py::test_retry_queues_only_retryable_and_replay_changes_nothing_twice \
		shopman/shop/tests/test_marketing_delivery_recovery.py::test_lookup_outage_is_sanitized_and_safely_requeued \
		shopman/shop/tests/test_delivery_readiness.py::test_direct_message_transport_probe_failure_is_unknown \
		shopman/shop/tests/test_marketing_delivery_worker.py::test_revocation_after_fanout_suppresses_before_claim_and_provider \
		shopman/shop/tests/test_marketing_url_policy.py::test_external_redirect_and_tracking_link_shapes_fail_closed \
		shopman/shop/tests/test_marketing_transitions.py::test_cancel_now_wins_all_pending_lanes_and_is_idempotent \
		shopman/shop/tests/test_marketing_outbox.py::test_force_cannot_bypass_safe_flag_in_production \
		shopman/shop/tests/test_marketing_runbooks.py
	cd surfaces/operator-kit && npm test -- tests/healthProbe.test.ts

marketing-simulator: ## Worker E2E local: outbox + ledger + recibo simulado; zero rede
	DATABASE_URL='' DJANGO_SETTINGS_MODULE=config.settings_marketing_demo PYTHONPATH="$(SHOPMAN_PYTHONPATH)" $(PYTHON) manage.py process_marketing_delivery --watch --with-outbox --with-reconciliation

test-constraints: ## Gate de pins: o constraints.txt cobre tudo que a imagem instala?
	@echo "── Constraints gate ──"
	$(PYTHON) scripts/check_constraints.py

# Irmão do `test-constraints`, do lado Nuxt: lá o risco é a imagem instalar o
# que a suíte não viu; aqui é cada superfície instalar uma versão diferente da
# vizinha. Confere FAIXA (package.json) e LOCK (package-lock.json), porque o
# `npm ci` do CI e do deploy instala o lock — em 19/09/2026 o `@nuxt/test-utils`
# tinha faixa idêntica nos dez apps e três versões travadas diferentes.
test-surface-versions: ## Gate: mesma versão dos pacotes compartilhados nas 10 superfícies
	@echo "── Versões das superfícies ──"
	$(PYTHON) scripts/check_surface_versions.py

# Todo lugar que enumera superfícies (Dependabot, gate, SURFACES, grupos, Dockerfile,
# specs da DO, CSRF de dev, Central, identidade, docs) concorda com
# surfaces/registry.json. Falha com o arquivo que diverge.
test-surface-registry: ## Gate: todo lugar concorda com surfaces/registry.json
	@echo "── Registro de superfícies ──"
	$(PYTHON) scripts/check_surface_registry.py

# A chave pública do Nuxt só escuta a env do mesmo nome; sem ela no serviço, o
# bundle serve o fallback de dev (incidente de 28/08/2026). A #5091 deixou a regra
# com trava (DEV-2026-1157); o spec do alpha é o alvo.
check-nuxt-public: ## Gate: toda chave de runtimeConfig.public tem env NUXT_PUBLIC_* no spec do alpha
	@echo "── Nuxt public envs × spec do alpha ──"
	$(PYTHON) scripts/check_nuxt_public_envs.py

# Cobertura do WP-UX-8: toda tela de operador está no ledger, e a dívida de
# componentes locais/imports diretos pode cair, mas nunca aumentar durante a
# migração para o operator-kit.
test-operator-components: ## Gate: ledger e teto de componentes dos oito apps de operador
	@echo "── Componentes canônicos das superfícies ──"
	$(PYTHON) scripts/check_operator_component_ledger.py

test-operator-ux: test-operator-components ## Gates transversais do Operator Kit
	@echo "── Atalhos globais do operador ──"
	$(PYTHON) scripts/check_operator_shortcuts.py
	@echo "── Layouts e tokens canônicos do operador ──"
	$(PYTHON) scripts/check_operator_layout_guardrails.py
	@echo "── Tema compartilhado do kit × baselines consumidoras ──"
	$(PYTHON) scripts/check_theme_baseline_contract.py

# O tema do kit é herdado por extends: as baselines de Marketing e POS dependem
# dele. Este gate não regenera nada — ele reprova quando o tema muda sem que o
# aceite (e as baselines) sejam regerados no mesmo PR. Ver
# docs/reference/operator-visual-baselines.md.
theme-baselines: ## Gate: tema compartilhado do kit casado com o aceite das baselines consumidoras
	@echo "── Tema compartilhado do operator-kit × baselines ──"
	$(PYTHON) scripts/check_theme_baseline_contract.py

# ⚠️ Regravar o aceite NÃO regenera baseline. Só rode depois de regerar as
# baselines afetadas no MESMO PR e de o dono ter revisado o antes/depois;
# owner é obrigatório e fica registrado no contrato.
theme-baselines-accept: ## Regrava o aceite do tema (SÓ após regenerar e revisar as baselines; owner=<quem aceitou>)
	@test -n "$(owner)" || (echo 'uso: make theme-baselines-accept owner="<quem aceitou>"' >&2; exit 2)
	$(PYTHON) scripts/check_theme_baseline_contract.py --accept --owner="$(owner)"

test-operator-audit-close: ## Gate de fechamento: reprova pending, tela não visitada e captura ausente
	$(PYTHON) scripts/check_operator_component_ledger.py --require-complete

operator-visual: ## Matriz incremental: make operator-visual app=x route=/x scenario=y viewports=desktop-common
	@test -n "$(app)" || (echo 'uso: make operator-visual app=<id|operator-kit> [route=/x] [scenario=y] [viewports=a,b] [plan=1] [update=1]' >&2; exit 2)
	$(PYTHON) scripts/run_operator_visual.py --app "$(app)" \
		$(if $(route),--route "$(route)") $(if $(scenario),--scenario "$(scenario)") \
		$(if $(viewports),--viewports "$(viewports)") $(if $(plan),--plan) $(if $(update),--update-snapshots)

# Cria um app de operador em surfaces/ a partir do molde e o registra em todos os
# lugares que a trava acima confere. O subdomínio é argumento: hostname é do dono.
new-surface: ## Novo app de operador: make new-surface name=x label="X" role=x-management path=/x group=operator-office perm=app.codename color=#RRGGBB symbol=lucide:nome
	@test -n "$(name)" -a -n "$(label)" -a -n "$(role)" -a -n "$(path)" -a -n "$(group)" -a -n "$(perm)" -a -n "$(color)" -a -n "$(symbol)" || \
		(echo 'uso: make new-surface name=<id> label="<Rótulo>" role=<trabalho-persona> path=</caminho em sistema.> group=<operator-floor|operator-office> perm=<app.codename> color=<#RRGGBB> symbol=<lucide:nome> [article=o|a|as] [dry=1]' >&2; exit 2)
	$(PYTHON) scripts/new_surface.py --name "$(name)" --label "$(label)" --role "$(role)" --path "$(path)" \
		--group "$(group)" --perm "$(perm)" --color "$(color)" --symbol "$(symbol)" \
		$(if $(article),--article "$(article)") $(if $(dry),--dry-run)

# Gate da meia-correção: arquivo que grita numa linha e se cala na irmã.
# Escopo = só o que o PR toca (diff contra o main). `all=1` varre o repositório
# inteiro — é assim que o inventário da dívida é regerado.
test-silent-swallow: ## Gate da meia-correção: relato alto + engolimento mudo no MESMO arquivo
	@echo "── Gate da meia-correção ──"
	$(PYTHON) scripts/check_silent_swallow.py $(if $(all),--all,) $(if $(json),--json,)
	$(PYTHON) scripts/check_surface_default_return.py

# Guardas da Constituição (C2, C3, C5, C6, C7, C10, C11, ADR-025) + o mapa de guardas.
# AST, sem Django, contra scripts/constitution-baseline.json: crescer reprova, entrada
# obsoleta reprova. `strict=1` mostra o estado bruto, sem baseline. Ver docs/reference/guard-map.md.
constitution-guards: ## Gate: cláusulas pétreas da Constituição + mapa de guardas completo
	@echo "── Guardas da Constituição ──"
	$(PYTHON) scripts/constitution_guards.py $(if $(strict),--strict,)
	PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 $(PYTHON) -m pytest -p no:django -W ignore::pytest.PytestConfigWarning scripts/tests/test_constitution_guards.py -q

ai-port: ## Gate: nenhuma chamada a modelo fora da porta de IA (ID3A)
	$(PYTHON) scripts/check_ai_port.py
	PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 $(PYTHON) -m pytest -p no:django -W ignore::pytest.PytestConfigWarning scripts/tests/test_check_ai_port.py -q

experiments: ## Gate: experimento vencido (anotação nas superfícies ou regra semeada) reprova (R4, OC-20)
	$(PYTHON) scripts/check_experiments.py
	PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 $(PYTHON) -m pytest -p no:django -W ignore::pytest.PytestConfigWarning scripts/tests/test_check_experiments.py -q

test-workflow-budgets: ## Gate: teto do job cabe a espera declarada do job (alpha-smoke)
	$(PYTHON) scripts/check_workflow_budgets.py
	$(PYTHON) -m pytest shopman/shop/tests/test_workflow_budget_gate.py shopman/shop/tests/test_checkout_conexao_parada.py -q

# Gate do deploy que não esquece componente. O defeito de 17/09/2026: run
# cancelado no meio da leva + detecção contra o commit ANTERIOR = imagem do PDV
# não construída por run nenhum, com tudo verde.
test-deploy-selection: ## Gate: a seleção de componentes do deploy não deixa ninguém para trás
	@echo "── Seleção de componentes do Deploy Images ──"
	$(PYTHON) -m pytest shopman/shop/tests/test_deploy_component_selection.py -q

# ⚠️ NÃO é alvo de CI por si só (o job `drift` do Deploy Images é quem roda isto
# no ar, com a credencial do workflow). Aqui serve de conferência de MÃO:
# "o que está publicado é o que o main pede?". Exige DO_TOKEN.
deploy-drift: ## Confere o registry contra o main — quem ficou para trás? (leitura)
	@echo "── Componentes para trás no registry ──"
	$(PYTHON) scripts/check_registry_drift.py

# ⚠️ NÃO é alvo de CI: exige credencial da DigitalOcean, que a CI não tem (nem
# deve ter). É conferência de MÃO, obrigatória antes de qualquer `apps update`.
deploy-spec-drift: ## Confere o spec versionado contra o app VIVO (leitura; ANTES de apps update; context=<ctx do doctl que lê databases>)
	@echo "── Drift do spec do App Platform ──"
	$(PYTHON) scripts/check_do_spec_drift.py $(if $(spec),--spec $(spec),) $(if $(context),--context $(context),)

deploy-spec-apply: ## O ÚNICO caminho do apps update: parte do vivo e mantém os segredos (context=<ctx> app=<id>; aplica só com yes=1)
	$(PYTHON) scripts/do_spec_apply.py --context $(context) --app $(app) $(if $(spec),--spec $(spec),) $(if $(yes),--yes,)

adr-governance: ## Gate: número, status e índice canônicos das ADRs
	@echo "── ADR governance ──"
	$(PYTHON) scripts/check_adr_governance.py

docs-governance: ## Gate: links vivos, teto histórico, índice completo de planos e dado de negócio fora de docs
	@echo "── Documentation governance ──"
	$(PYTHON) scripts/check_docs_governance.py
	PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 $(PYTHON) -m pytest -p no:django scripts/tests/test_check_docs_governance.py -q
	$(PYTHON) scripts/check_business_data_in_docs.py

orchestrator-governance: ## Gate: inventário físico e unidades semânticas do orquestrador
	PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 $(PYTHON) -m pytest -p no:django -W ignore::pytest.PytestConfigWarning scripts/tests/test_check_orchestrator_units.py scripts/tests/test_promotion_minimum_policy.py scripts/tests/test_promotion_eligibility_policy.py -q

.PHONY: test-instance-descriptors test-instance-contracts experiments
test-instance-contracts: ## Gate: soberania, composição e evolução de Instância
	@echo "── Contratos de Instância ──"
	DATABASE_URL='' DJANGO_SETTINGS_MODULE=config.settings_test PYTHONPATH="$(SHOPMAN_PYTHONPATH)" \
		$(READINESS_PYTHON) -m pytest \
			config/tests/test_instance_sovereignty.py \
			config/tests/test_instance_composition.py \
			config/tests/test_instance_evolution.py -q

test-instance-descriptors: test-instance-contracts ## Gate: schema, ownership e descritores de Instância
	@echo "── Descritores de Instância ──"
	$(PYTHON) scripts/check_instance_descriptors.py
	PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 $(PYTHON) -m pytest -p no:django scripts/tests/test_check_instance_descriptors.py -q
	DATABASE_URL='' DJANGO_SETTINGS_MODULE=config.settings_test PYTHONPATH="$(SHOPMAN_PYTHONPATH)" \
		$(READINESS_PYTHON) -m pytest config/tests/test_instance_descriptors.py -q

canonical-docs: adr-governance docs-governance orchestrator-governance test-instance-descriptors ## Gate: verdade canônica de go-live acompanha código, workflows e tag ADR-015
	@echo "── Canonical go-live documentation ──"
	$(PYTHON) scripts/check_canonical_docs.py

# Leitura via `gh api`: o espelho .github/required-status-checks.json contra a
# branch protection viva de main. O gate offline (no Quality) só sabe que cada nome
# do espelho tem job; espelho que ENCOLHEU ou ficou velho só aparece aqui.
required-checks-drift: ## Confere os checks obrigatórios versionados contra a branch protection VIVA de main (leitura; precisa de gh)
	@echo "── Checks obrigatórios de main: espelho × vivo ──"
	$(PYTHON) scripts/check_canonical_docs.py --live-required-checks

test-runtime-preflight: ## Falha se PostgreSQL/Redis reais não estiverem configurados
	@echo "── Runtime preflight: PostgreSQL + Redis ──"
	$(PYTHON) scripts/check_runtime_gate.py

test-runtime: test-runtime-preflight ## Stress de segurança/confiabilidade em PostgreSQL + Redis, sem skips
	@echo "── Runtime security/reliability tests ──"
	$(PYTHON) scripts/run_runtime_tests.py
	@echo "✓ Runtime security/reliability gate passou"

load-test: ## Locust headless contra a API Django rodando (HOST=http://127.0.0.1:8001 USERS=100 RATE=10 TIME=60s)
	$(PYTHON) -m locust -f shopman/shop/tests/load/locustfile.py --host=$(or $(HOST),http://127.0.0.1:8001) --headless -u $(or $(USERS),100) -r $(or $(RATE),10) --run-time $(or $(TIME),60s)

storefront-e2e: $(NUXT_DIR)/node_modules/.package-lock.json ## E2E Playwright: seed + Django:8001 + loja Nuxt:3100 + fluxos cliente/operador (port/nuxt_port; args extras via args=)
	PYTHON="$(PYTHON)" \
		SHOPMAN_E2E_PORT="$(or $(port),$(PORT),8001)" \
		SHOPMAN_E2E_NUXT_PORT="$(or $(nuxt_port),3100)" \
		bash scripts/run_storefront_e2e.sh $(args)

storefront-journeys: ## Jornadas da cliente numa pilha própria (seed qa, Django, worker, proxy lento, loja e Gestor compilados); DATABASE_URL de um banco SÓ de jornada; filtro via args= (ex.: args="j7 --grep J7")
	PYTHON="$(PYTHON)" bash scripts/run_storefront_journeys.sh $(args)

experience-compare: ## Comparação A/B supervisionada (OC-23): as jornadas do §5.1 para A e B na pilha das jornadas, versão decidida pelo servidor; relatório em surfaces/storefront-nuxt/test-results/experience-compare/; DATABASE_URL de um banco SÓ de jornada
	PYTHON="$(PYTHON)" bash scripts/run_experience_compare.sh $(args)

pwa: ## PWA opt-in (app=storefront|pos|hub|orders|kds|production|marketing|purchase|bi)
	@test -n "$(app)" || (echo "uso: make pwa app=<surface opt-in>" >&2; exit 2)
	@test -d "$(PWA_DIR)" || (echo "surface desconhecida: $(app)" >&2; exit 2)
	@if [ "$(app)" != "storefront" ]; then cd surfaces/operator-kit && npm ci; fi
	cd $(PWA_DIR) && npm ci
	@if [ "$(app)" = "production" ]; then \
		cd $(PWA_DIR) && SHOPMAN_ENVIRONMENT=build NUXT_DJANGO_BASE_URL=https://django-upstream.invalid npm run build; \
	else \
		cd $(PWA_DIR) && npm run build; \
	fi
	node tools/pwa-gate/check.mjs --app=$(app)
	@if [ -f "$(PWA_DIR)/tests/e2e/pwa.spec.ts" ]; then cd $(PWA_DIR) && npx playwright test tests/e2e/pwa.spec.ts; fi

test-coverage: ## Cobertura do Backstage com gate de 75%
	@echo "── Backstage coverage ──"
	$(PYTHON) -m coverage run --source=shopman/backstage -m pytest shopman/backstage/tests -q
	$(PYTHON) -m coverage report --include="shopman/backstage/*" --fail-under=75

# ── Frontend (Nuxt) ──────────────────────────────────────────────────
# npm é invisível — tudo via make. node_modules instala sob demanda.

$(NUXT_DIR)/node_modules/.package-lock.json: $(NUXT_DIR)/package.json $(NUXT_DIR)/package-lock.json
	@echo "── Instalando dependências Nuxt ──"
	cd $(NUXT_DIR) && npm install --silent
	@echo "✓ node_modules Nuxt pronto"

nuxt: $(NUXT_DIR)/node_modules/.package-lock.json ## Sobe Nuxt storefront (127.0.0.1:3000)
	@echo "── Nuxt storefront: http://127.0.0.1:3000 ──"
	cd $(NUXT_DIR) && npm run dev

fonts: ## Baixa fontes WOFF2 para self-hosting (Inter + Playfair Display)
	@echo "── Baixando fontes ──"
	@mkdir -p shopman/shop/static/storefront/fonts
	@cd shopman/shop/static/storefront/fonts && \
		curl -sLO "https://fonts.gstatic.com/s/inter/v18/UcCO3FwrK3iLTeHuS_nVMrMxCp50SjIw2boKoduKmMEVuLyfMZhrib2Bg-4.woff2" && mv UcCO3FwrK3iLTeHuS_nVMrMxCp50SjIw2boKoduKmMEVuLyfMZhrib2Bg-4.woff2 inter-latin-400.woff2 && \
		curl -sLO "https://fonts.gstatic.com/s/inter/v18/UcCO3FwrK3iLTeHuS_nVMrMxCp50SjIw2boKoduKmMEVuI6fMZhrib2Bg-4.woff2" && mv UcCO3FwrK3iLTeHuS_nVMrMxCp50SjIw2boKoduKmMEVuI6fMZhrib2Bg-4.woff2 inter-latin-500.woff2 && \
		curl -sLO "https://fonts.gstatic.com/s/inter/v18/UcCO3FwrK3iLTeHuS_nVMrMxCp50SjIw2boKoduKmMEVuGKYMZhrib2Bg-4.woff2" && mv UcCO3FwrK3iLTeHuS_nVMrMxCp50SjIw2boKoduKmMEVuGKYMZhrib2Bg-4.woff2 inter-latin-600.woff2 && \
		curl -sLO "https://fonts.gstatic.com/s/inter/v18/UcCO3FwrK3iLTeHuS_nVMrMxCp50SjIw2boKoduKmMEVuFuYMZhrib2Bg-4.woff2" && mv UcCO3FwrK3iLTeHuS_nVMrMxCp50SjIw2boKoduKmMEVuFuYMZhrib2Bg-4.woff2 inter-latin-700.woff2 && \
		curl -sLO "https://fonts.gstatic.com/s/playfairdisplay/v37/nuFvD-vYSZviVYUb_rj3ij__anPXJzDwcbmjWBN2PKdFvUDQZNLo_U2r.woff2" && mv nuFvD-vYSZviVYUb_rj3ij__anPXJzDwcbmjWBN2PKdFvUDQZNLo_U2r.woff2 playfair-display-latin-400.woff2 && \
		curl -sLO "https://fonts.gstatic.com/s/playfairdisplay/v37/nuFvD-vYSZviVYUb_rj3ij__anPXJzDwcbmjWBN2PKdFvXzWZNLo_U2r.woff2" && mv nuFvD-vYSZviVYUb_rj3ij__anPXJzDwcbmjWBN2PKdFvXzWZNLo_U2r.woff2 playfair-display-latin-600.woff2 && \
		curl -sLO "https://fonts.gstatic.com/s/playfairdisplay/v37/nuFvD-vYSZviVYUb_rj3ij__anPXJzDwcbmjWBN2PKdFvUXWZNLo_U2r.woff2" && mv nuFvD-vYSZviVYUb_rj3ij__anPXJzDwcbmjWBN2PKdFvUXWZNLo_U2r.woff2 playfair-display-latin-700.woff2 && \
		curl -sLO "https://fonts.gstatic.com/s/playfairdisplay/v37/nuFRD-vYSZviVYUb_rj3ij__anPXDTnCjmHKM4nYO7KN_qiTbtbK-F2rA0s.woff2" && mv nuFRD-vYSZviVYUb_rj3ij__anPXDTnCjmHKM4nYO7KN_qiTbtbK-F2rA0s.woff2 playfair-display-latin-400-italic.woff2 && \
		curl -sLO "https://fonts.gstatic.com/s/playfairdisplay/v37/nuFRD-vYSZviVYUb_rj3ij__anPXDTnCjmHKM4nYO7KN_giUbtbK-F2rA0s.woff2" && mv nuFRD-vYSZviVYUb_rj3ij__anPXDTnCjmHKM4nYO7KN_giUbtbK-F2rA0s.woff2 playfair-display-latin-600-italic.woff2
	@echo "✓ Fontes baixadas"
	@ls -la shopman/shop/static/storefront/fonts/*.woff2 2>/dev/null | wc -l | xargs -I{} echo "  {} arquivos woff2"

# ── Infra (Docker: Postgres + Redis) ──────────────────────────────────

up: ## Sobe Postgres + Redis via docker compose (aguarda healthcheck)
	$(COMPOSE) up -d postgres redis
	@echo "Aguardando Postgres..."
	@until $(COMPOSE) exec -T postgres sh -c 'pg_isready -U "$${POSTGRES_USER:-shopman}" -d "$${POSTGRES_DB:-shopman}"' >/dev/null 2>&1; do sleep 1; done
	@echo "✓ Postgres + Redis prontos"

down: ## Para Postgres + Redis
	$(COMPOSE) down

logs: ## Stream dos logs dos services
	$(COMPOSE) logs -f

db-shell: ## psql no Postgres do docker
	$(COMPOSE) exec postgres sh -c 'psql -U "$${POSTGRES_USER:-shopman}" -d "$${POSTGRES_DB:-shopman}"'

# ── Diagnóstico operacional ─────────────────────────────────────────
#
# ⚠️ LOCAIS. `diagnose-*` mede o banco, o cache e os settings do PROCESSO que roda
# o make: o `.env` desta máquina (ou o `DATABASE_URL` exportado). Não fala com o
# app vivo, e o script não está na imagem (o Dockerfile não copia `scripts/`).
# Com `target=1` o alvo NÃO executa nada: imprime o equivalente no app vivo
# (`shopman-nelson`, contexto `context=`, padrão `shopman-do-app-admin`).
# Ver docs/runbooks/directive-worker-parado.md e vizinhos.
LIVE_APP_ID := 40b86e35-bafe-4a1a-a1b0-e124d3d9fd0f
LIVE_CONTEXT = $(or $(context),shopman-do-app-admin)
LIVE_API_URL := https://api.boulangerie.com.br
LIVE_DOCTL = doctl --context $(LIVE_CONTEXT) apps
LIVE_HEADER = ── equivalente no app VIVO shopman-nelson (só impresso: NADA foi executado) ──
LIVE_DIRECT_DB = DJANGO_DEBUG=true DATABASE_URL="<conexão DIRETA, porta 25060, banco shopman; NUNCA o pool 25061>"

diagnose-runtime: ## [LOCAL] DB, Redis/cache, migrations e SSE do .env desta máquina (target=1 imprime o equivalente no vivo)
ifdef target
	@printf '%s\n' '$(LIVE_HEADER)' \
	  'curl -s $(LIVE_API_URL)/health/ready/      # database, cache, migrations, queue' \
	  'curl -s $(LIVE_API_URL)/health/database/' \
	  '$(LIVE_DOCTL) logs $(LIVE_APP_ID) web-operator --type run --tail 200'
else
	$(PYTHON) scripts/diagnose_operational.py runtime
endif

diagnose-worker: ## [LOCAL] backlog, retries, stuck e failures de directives (target=1 imprime o equivalente no vivo)
ifdef target
	@printf '%s\n' '$(LIVE_HEADER)' \
	  'curl -s $(LIVE_API_URL)/health/ready/      # checks.queue: queue_lag quando o worker parou' \
	  '$(LIVE_DOCTL) logs $(LIVE_APP_ID) directive-worker --type run --tail 200' \
	  '$(LIVE_DOCTL) logs $(LIVE_APP_ID) directive-worker --type run_restarted --tail 200' \
	  '# diagnóstico completo, só leitura, desta máquina contra o banco vivo:' \
	  '$(LIVE_DIRECT_DB) make diagnose-worker'
else
	$(PYTHON) scripts/diagnose_operational.py worker
endif

diagnose-payments: ## [LOCAL] divergências entre pedidos, intents e transações (target=1 imprime o equivalente no vivo)
ifdef target
	@printf '%s\n' '$(LIVE_HEADER)' \
	  '$(LIVE_DOCTL) console $(LIVE_APP_ID) web-operator' \
	  '  python manage.py reconcile_payments --since=4h --dry-run      # leitura' \
	  '  python manage.py reconcile_financial_day --dry-run            # leitura' \
	  '# sem --dry-run muda o vivo: só com a palavra do incident commander (Pablo)' \
	  '$(LIVE_DIRECT_DB) make diagnose-payments    # só leitura, desta máquina'
else
	$(PYTHON) scripts/diagnose_operational.py payments
endif

diagnose-webhooks: ## [LOCAL] idempotência, falhas e alertas de webhooks (target=1 imprime o equivalente no vivo)
ifdef target
	@printf '%s\n' '$(LIVE_HEADER)' \
	  '$(LIVE_DOCTL) logs $(LIVE_APP_ID) web-operator --type run --tail 500 | grep -i webhook' \
	  '$(LIVE_DOCTL) logs $(LIVE_APP_ID) ifood-poll-worker --type run --tail 200' \
	  '$(LIVE_DIRECT_DB) make diagnose-webhooks    # só leitura, desta máquina'
else
	$(PYTHON) scripts/diagnose_operational.py webhooks
endif

diagnose-health: ## [LOCAL] health/readiness, checks Django e configuração crítica (target=1 imprime o equivalente no vivo)
ifdef target
	@printf '%s\n' '$(LIVE_HEADER)' \
	  'make production-readiness target=1 context=$(LIVE_CONTEXT)    # spec vivo + /health/ + /ready/' \
	  'make deploy-spec-drift context=$(LIVE_CONTEXT)' \
	  'curl -s $(LIVE_API_URL)/health/ready/'
else
	$(PYTHON) scripts/diagnose_operational.py health
endif

audit-branches: ## Lista branches remotos à frente do main e separa entregues de ⚠️ não mergeados
	@bash scripts/audit-branches.sh

dormentes: ## Ronda: SÓ o que está dormindo (PR parado, saiu da fila, worktree esquecida, ficou-de-fora, compromisso vencido) ou 'ok'
	@$(PYTHON) scripts/dormentes.py

limpeza: ## Limpeza segura do disco local, só o que se regenera: make limpeza ensaio=1 só lista (ensaio=0 roda de verdade)
	@$(PYTHON) scripts/limpeza.py $(if $(filter-out 0,$(ensaio)),--ensaio)

inflight: ## O que está em voo e o que está DORMINDO: worktrees sujas, branches sem PR, PRs verdes fora da fila
	@bash scripts/inflight.sh

estado: ## Estado do Chefe: o CHEFE.md, as frentes por tipo e estado contra o limite, as travas e os PRs abertos com Compromisso/Tarefa
	@$(PYTHON) scripts/check_frentes.py --painel
	@$(PYTHON) scripts/vigia_maquina.py $(if $(notificar),--notificar)

brief: ## Brief do executor gerado da frente: make brief frente=DEV-AAAA-NNN tarefa=N (jornada, pronto é, notas, pode_tocar, teto, aceite, regras)
	@git fetch -q origin main || { echo "Brief: sem acesso ao origin para buscar o main"; exit 1; }
	@$(PYTHON) scripts/brief.py --frente "$(frente)" --tarefa "$(tarefa)"

# A esteira do Chefe (DEV-2026-189): cada variável dada vira a opção de mesmo nome; o código de saída diz o desfecho.
ESTEIRA_OPCOES = $(if $(pr),--pr "$(pr)") $(if $(max),--max "$(max)") $(if $(apos),--apos "$(apos)") \
	$(if $(sem_preflight),--sem-preflight "$(sem_preflight)") $(if $(corpo_novo),--corpo-novo) $(if $(frente),--frente "$(frente)")
.PHONY: vigia fila revisa-e-enfileira fecha
vigia: ## Espera o PR com prazo e diz o desfecho: make vigia pr=N [max=120]
	@python3 scripts/esteira.py $@ $(ESTEIRA_OPCOES)
fila: ## make ready e vigia, religando o auto-merge: make fila pr=N [max=120] [sem_preflight="motivo"] [apos=M|DEV-AAAA-NNN]
	@python3 scripts/esteira.py $@ $(ESTEIRA_OPCOES)
revisa-e-enfileira: ## Corpo, revisor, preflight e fila: make revisa-e-enfileira pr=N [apos=...] [max=120] [sem_preflight="motivo"] [corpo_novo=1]
	@python3 scripts/esteira.py $@ $(ESTEIRA_OPCOES)
fecha: ## Fecha a ficha depois do merge e do deploy: make fecha frente=DEV-AAAA-NNN pr=N [max=180]
	@python3 scripts/esteira.py $@ $(ESTEIRA_OPCOES)

pythonpath: ; @echo "$(SHOPMAN_PYTHONPATH)" ## O PYTHONPATH do make test (o revisor.py o lê para medir o aceite pendente)

placar: ## Placar do esquema Chefe/Revisor/Executor (M1, M2, M4, M5, M7) lido do origin/main; grava docs/coordination/placar/AAAA-Wnn.json
	@$(PYTHON) scripts/placar.py --gh $(if $(ref),--ref $(ref)) $(if $(data),--data $(data))

# ── Local primeiro: o que a CI vai reprovar, visto antes do push ──────────
# DEV-2026-098, plano em docs/plans/CI-DX-LOCAL-FIRST-PLAN.md. Mesma
# classificação de escopo da CI (scripts/ci_scope.py) e os MESMOS passos dos
# workflows, lidos do YAML (scripts/local_ci.py). Trava de máquina: duas
# worktrees não disputam os 8 núcleos; SQLite em memória por worker (como o job
# de testes da CI) isola o banco. A evidência é chaveada pelo hash da ÁRVORE
# testada, e o `ready` só enfileira o HEAD cuja árvore tem preflight verde.
# O que só a CI executa sai listado como remoto, nunca como verde.
.PHONY: check-fast check-impact preflight ci-local ready varredura ci-plan venv-sync ci-baseline test-cost shard-weights

check-fast: ## Iteração: pinos, origem dos imports, ruff e testes do que mudou (+ unit do app Nuxt tocado)
	@python3 scripts/local_ci.py run fast

check-impact: ## Paridade com o PR: o que o pull_request vai rodar para este diff
	@python3 scripts/local_ci.py run impact

preflight: ## Antes de promover: impacto + o pesado da fila que o diff alcança; grava a evidência do `ready`
	@python3 scripts/local_ci.py run preflight

ci-local: ## Tudo o que é executável nesta máquina, como diff de infraestrutura (lista o que só a CI roda)
	@python3 scripts/local_ci.py run full

ci-plan: ## Mostra o que cada nível rodaria (level=fast|impact|preflight|full), sem rodar
	@python3 scripts/local_ci.py plan $(or $(level),preflight)

ready: ## Enfileira com prova: make ready pr=<N> [sem_preflight="motivo"]; exige árvore limpa, push e preflight verde do HEAD; roda sozinho o ruff, a varredura, os guardrails das superfícies tocadas e o corpo e o teto do PR
	@test -n "$(pr)" || (echo 'uso: make ready pr=<N> [sem_preflight="motivo"]' >&2; exit 2)
	@python3 scripts/local_ci.py ready $(pr) $(if $(sem_preflight),--sem-preflight "$(sem_preflight)",) $(if $(dry_run),--dry-run,)

# Os testes que só leem o repositório (AST, grep, arquivo), sem banco (DEV-2026-1580): o `make ready` roda
# este alvo antes de enfileirar. Os arquivos saem do `git grep` do marcador, para a coleta não importar a
# suíte inteira; o `pytest -m` filtra dentro deles. Teste marcado que pede banco reprova e diz qual
# (shopman/conftest.py).
varredura: ## Testes que varrem o repositório (pytest -m varredura, sem banco); o `make ready` roda antes de enfileirar
	@DATABASE_URL='' REDIS_URL='' $(PYTHON) -m pytest -m varredura -q -p no:cacheprovider -n auto --dist worksteal \
		$$(git grep -l 'mark\.varredura' -- 'shopman/**test_*.py' 'config/**test_*.py')

venv-sync: ## Alinha a .venv compartilhada ao constraints.txt (só os pinos divergentes, com trava de máquina)
	@python3 scripts/local_ci.py pins --fix

ci-baseline: ## Baseline da CI na API do GitHub (since=YYYY-MM-DD until=YYYY-MM-DD; leitura)
	@python3 scripts/ci_baseline.py $(if $(since),--since $(since),) $(if $(until),--until $(until),) --cache $(or $(cache),.ci-baseline)

# ── Compromissos: o que o repo deve, com dono, prazo e prova ──────────
# O ledger é um arquivo por entrada em docs/coordination/commitments/
# (DEV-AAAA-NNN.json): dois PRs nunca tocam o mesmo arquivo, e o merge de um não
# deixa o outro CONFLICTING. `intake` registra a fala do dono ANTES do primeiro
# edit e devolve o ID que o PR cita; o ID pula os que estão em PR aberto, branch
# local ou worktree, e é RESERVADO no remoto (`refs/compromissos/<id>`, push atômico):
# dois intakes simultâneos nunca recebem o mesmo. Sem rede o intake falha em vez de
# chutar (offline=1 força, sem reserva).
# `commitments` mostra o que venceu, incluindo as decisões legadas de
# DECISIONS.md; `commitments-index` imprime a tabela legível (gerada, nunca
# commitada).
dono ?= Engenharia
tipo ?= solicitacao
origem ?= chat
gatilho ?= -

.PHONY: commitments commitments-index intake commitments-pr

commitments: ## O que o repo deve: ledger válido, vencidos e decisões legadas (issues=1 inclui issues com label; não falha por vencido)
	@echo "── Compromissos ──"
	$(PYTHON) scripts/check_commitments.py --no-fail-overdue $(if $(issues),--with-issues,)

commitments-index: ## Tabela legível de todas as entradas do ledger (gerada na hora, não se commita)
	@$(PYTHON) scripts/check_commitments.py --format table

intake: ## Registra a fala do dono e devolve o ID: make intake q="..." [dono=...] [tipo=...] [offline=1]
	@test -n "$(q)" || (echo 'uso: make intake q="<fala literal do dono>" [dono="Engenharia"] [tipo=solicitacao] [revisar_em=YYYY-MM-DD] [offline=1]' >&2; exit 2)
	$(PYTHON) scripts/check_commitments.py --add --quote "$(q)" --dono "$(dono)" --tipo "$(tipo)" --origem "$(origem)" --gatilho "$(gatilho)" $(if $(revisar_em),--revisar-em "$(revisar_em)",) $(if $(offline),--offline,)

commitments-pr: ## Gate de nascimento: make commitments-pr body=<arquivo> [created=YYYY-MM-DD] [author=login]
	@test -n "$(body)" || (echo 'uso: make commitments-pr body=<arquivo>' >&2; exit 2)
	$(PYTHON) scripts/check_commitments.py --pr-body "$(body)" $(if $(created),--pr-created "$(created)",) $(if $(author),--author "$(author)",)

# Prontidão: roda igual no checkout principal, numa worktree e na CI.
# - Python: o .venv deste checkout; numa worktree (sem .venv), o .venv da árvore
#   principal, com o código DESTA árvore à frente no PYTHONPATH (os editable
#   installs do .venv apontam para a árvore principal).
# - Sem .env e sem DJANGO_SECRET_KEY (worktree), a medição LOCAL roda no perfil
#   de desenvolvimento com chave descartável: o settings recusa subir fora de
#   DEBUG sem segredo, e aqui não há segredo a medir. A CI exporta os dela e o
#   teste `[ -z ]` preserva o que vier do ambiente.
# - Banco: o do .env ou o SQLite da árvore; numa worktree nova rode antes
#   `make migrate seed`, senão os checks de migração e de seed reprovam (é a
#   medição honesta de um banco vazio).
# O ALVO (app vivo) se mede com `make production-readiness target=1`, que não lê
# nada local: ver scripts/release_readiness_target.py.
READINESS_PYTHON := $(if $(wildcard .venv/bin/python),$(CURDIR)/.venv/bin/python,$(or $(wildcard $(GIT_MAIN_ROOT)/.venv/bin/python),python))
READINESS_RUN = if [ ! -f .env ] && [ -z "$${DJANGO_SECRET_KEY:-}" ]; then \
	export DJANGO_DEBUG=true DJANGO_SECRET_KEY=local-readiness-not-a-secret; \
	echo "(sem .env nem DJANGO_SECRET_KEY: medição local em perfil de desenvolvimento)"; \
	fi; PYTHONPATH="$(SHOPMAN_PYTHONPATH)" $(READINESS_PYTHON) scripts/check_release_readiness.py
READINESS_ARGS = $(if $(json),--json,) $(if $(read_only),--read-only,) $(if $(manual_qa),--manual-qa-evidence=$(manual_qa),) $(if $(preprod_url),--preprod-url=$(preprod_url),)
READINESS_TARGET_ARGS = --target $(if $(json),--json,) $(if $(app),--target-app=$(app),) $(if $(target_spec),--target-spec=$(target_spec),) $(if $(target_url),--target-url=$(target_url),) $(if $(context),--doctl-context=$(context),) $(if $(baseline),--target-baseline=$(baseline),) $(if $(canais),--target-canais=$(canais),)

release-readiness: ## Consolida prontidao local e bloqueios externos de piloto/release
	@$(READINESS_RUN) $(if $(profile),--profile=$(profile),) $(READINESS_ARGS)

release-readiness-strict: ## Igual ao release-readiness, mas falha em bloqueios externos
	@$(READINESS_RUN) --strict-external $(if $(profile),--profile=$(profile),) $(READINESS_ARGS)

alpha-readiness: ## Gate para alpha tecnico publicavel: aceita mocks explicitos, bloqueia externos relevantes
	@$(READINESS_RUN) --profile=alpha --strict-external $(READINESS_ARGS)

production-readiness: ## Gate final de go-live (target=1 lê o app VIVO: spec via doctl + /health/ /ready/; context=<ctx do doctl>; baseline=<spec de antes> prova a troca dos segredos; canais=pdv,ifood quando o iFood abrir)
	@$(if $(target),PYTHONPATH="$(SHOPMAN_PYTHONPATH)" $(READINESS_PYTHON) scripts/check_release_readiness.py $(READINESS_TARGET_ARGS),$(READINESS_RUN) --profile=production --strict-external $(READINESS_ARGS))

production-contract: ## Contrato hermético de produção com credenciais sintéticas e rede bloqueada
	$(PYTHON) scripts/check_production_contract.py

reconcile-financial-day: ## Reconcilia pedidos, intents, transacoes e fechamento (date=YYYY-MM-DD dry_run=1)
	$(PYTHON) manage.py reconcile_financial_day $(if $(date),--date=$(date),) $(if $(dry_run),--dry-run,) $(if $(require_closing),--require-closing,)

smoke-gateways: ## Smoke local EFI/Stripe/iFood com rollback e matriz de sandbox
	$(PYTHON) manage.py smoke_gateways $(if $(json),--json,)

smoke-gateways-sandbox: ## Exige credenciais sandbox/staging para smoke externo
	$(PYTHON) manage.py smoke_gateways --sandbox-only --require-sandbox $(if $(json),--json,)

.PHONY: taon-probe
taon-probe: ## Sonda da TaOn, só leitura por padrão (homolog=1 pergunta as credenciais de homologação no terminal; args='--ride <id>')
	@PYTHON_BIN="$(READINESS_PYTHON)" PYTHONPATH="$(SHOPMAN_PYTHONPATH)" bash scripts/taon_probe.sh $(if $(homolog),--homolog,) $(args)

omotenashi-qa: ## Matriz manual QA mobile/tablet/desktop baseada no seed (strict=1 json=1)
	$(PYTHON) manage.py omotenashi_qa $(if $(strict),--strict,) $(if $(json),--json,)

omotenashi-browser-qa: ## Navega a matriz Omotenashi em Chrome headless (servidor local precisa estar rodando)
	PYTHON="$(PYTHON)" node scripts/run_omotenashi_browser_qa.mjs $(if $(strict),--strict,) $(if $(base_url),--base-url=$(base_url),) $(if $(matrix),--matrix=$(matrix),) $(if $(screenshots),--screenshots-dir=$(screenshots),) $(if $(report),--report=$(report),)

omotenashi-browser-ci: $(NUXT_DIR)/node_modules/.package-lock.json ## Gate local/CI: seed + Django + loja Nuxt + QA browser Omotenashi (port=8001 nuxt_port=3100)
	PYTHON="$(PYTHON)" \
		SHOPMAN_QA_PORT="$(or $(port),$(PORT),8001)" \
		SHOPMAN_QA_NUXT_PORT="$(or $(nuxt_port),3100)" \
		bash scripts/run_omotenashi_browser_ci.sh

admin-csp-gate: ## Gate local/CI: Admin com DEBUG=false + Playwright caçando violação de CSP (port=8001; exige DATABASE_URL e REDIS_URL)
	PYTHON="$(PYTHON)" \
		SHOPMAN_CSP_PORT="$(or $(port),$(PORT),8001)" \
		bash scripts/run_admin_csp_gate.sh $(args)

# ── Deploy wrappers LOCAIS (Docker fica encapsulado aqui) ───────────
#
# ⚠️ LOCAIS. `deploy-*` builda e sobe a pilha no docker DESTA máquina (compose,
# com o `.env` local). Não fala com a DigitalOcean: `make deploy-up` no meio de um
# incidente NÃO reinicia o app vivo, e `make deploy-logs`/`deploy-ps` mostram os
# containers locais. O deploy do app vivo é `push no main` (Deploy Images cria UM
# deployment). Com `target=1` o alvo NÃO executa nada: imprime o equivalente no
# app vivo e diz quem age. Ver docs/guides/deploy.md e docs/runbooks/.

deploy-env-check: ## [LOCAL docker] Falha se o .env desta máquina ainda estiver em modo dev
ifdef target
	@printf '%s\n' '$(LIVE_HEADER)' \
	  'make production-readiness target=1 context=$(LIVE_CONTEXT)    # lê o env efetivo de cada componente do spec vivo'
else
	@test -f .env || (echo "Crie .env a partir de .env.example antes do deploy." >&2; exit 1)
	@! grep -Eiq '^DJANGO_DEBUG=(true|1|yes)$$' .env || (echo "DJANGO_DEBUG precisa ser false para deploy." >&2; exit 1)
	@! grep -Eq '^DJANGO_SECRET_KEY=(change-me-in-production|dev-secret-key-not-for-production)$$' .env || (echo "DJANGO_SECRET_KEY precisa ser um segredo forte para deploy." >&2; exit 1)
	@! grep -Eq '^DJANGO_ALLOWED_HOSTS=\*$$' .env || (echo "DJANGO_ALLOWED_HOSTS precisa ser explicito para deploy." >&2; exit 1)
	@echo "✓ .env de deploy passou nos guardrails locais"
endif

deploy-check: $(if $(target),,deploy-env-check) ## [LOCAL docker] Preflight de deploy com o .env desta máquina (target=1 imprime o equivalente no vivo)
ifdef target
	@printf '%s\n' '$(LIVE_HEADER)' \
	  '# no vivo, o job release de cada deployment já roda check --deploy, migration_safety e migrate' \
	  '$(LIVE_DOCTL) logs $(LIVE_APP_ID) release --type deploy --tail 200' \
	  'make production-readiness target=1 context=$(LIVE_CONTEXT)'
else
	$(PYTHON) manage.py check --deploy
	$(PYTHON) manage.py makemigrations --check --dry-run
	$(PYTHON) manage.py collectstatic --noinput --dry-run -v 0
	@echo "✓ Deploy preflight passou"
endif

deploy-build: $(if $(target),,deploy-env-check) ## [LOCAL docker] Builda a imagem app/worker via compose profile desta máquina
ifdef target
	@printf '%s\n' '$(LIVE_HEADER)' \
	  '# a imagem do vivo nasce no GitHub Actions (workflow Deploy Images), nunca nesta máquina' \
	  'gh run list --workflow "Deploy Images" --limit 5'
else
	$(APP_COMPOSE) build web directive-worker
endif

deploy-release: $(if $(target),,deploy-env-check) ## [LOCAL docker] check --deploy, migrations e collectstatic em container one-shot desta máquina
ifdef target
	@printf '%s\n' '$(LIVE_HEADER)' \
	  '$(LIVE_DOCTL) logs $(LIVE_APP_ID) release --type deploy --tail 200' \
	  '$(LIVE_DOCTL) list-deployments $(LIVE_APP_ID)'
else
	$(COMPOSE) up -d postgres redis
	@echo "Aguardando Postgres..."
	@until $(COMPOSE) exec -T postgres sh -c 'pg_isready -U "$${POSTGRES_USER:-shopman}" -d "$${POSTGRES_DB:-shopman}"' >/dev/null 2>&1; do sleep 1; done
	$(RELEASE_COMPOSE) build release
	$(RELEASE_COMPOSE) run --rm release
	@echo "✓ Release checks/migrations/static concluídos"
endif

deploy-up: $(if $(target),,deploy-build deploy-release) ## [LOCAL docker] Sobe web + worker NESTA máquina, não reinicia o vivo (target=1 imprime o restart no vivo e quem age)
ifdef target
	@printf '%s\n' '$(LIVE_HEADER)' \
	  '# reiniciar o vivo MUDA o ambiente: quem age é o incident commander (Pablo),' \
	  '# ou um agente com a palavra dele dada no momento, para este restart.' \
	  '# Painel: App Platform > shopman-nelson > componente (ex.: directive-worker) > Actions > Restart' \
	  '$(LIVE_DOCTL) restart $(LIVE_APP_ID) --components directive-worker' \
	  '# depois, conferir: $(LIVE_DOCTL) logs $(LIVE_APP_ID) directive-worker --type run --tail 100'
else
	$(APP_COMPOSE) up -d web directive-worker
	@echo "✓ Shopman app rodando em http://localhost:$${PORT:-8000}"
endif

deploy-down: ## [LOCAL docker] Para app, worker, Postgres e Redis desta máquina
ifdef target
	@printf '%s\n' '$(LIVE_HEADER)' \
	  '# não há equivalente: o app vivo não se derruba por comando.' \
	  '# Fechar a loja ou parar um componente é decisão do dono (go-live-cutover.md, Dia D · dados).'
else
	$(COMPOSE) down
endif

deploy-logs: ## [LOCAL docker] Logs dos containers desta máquina (target=1 imprime o doctl apps logs do vivo)
ifdef target
	@printf '%s\n' '$(LIVE_HEADER)' \
	  '$(LIVE_DOCTL) logs $(LIVE_APP_ID) web-operator --type run --tail 200' \
	  '$(LIVE_DOCTL) logs $(LIVE_APP_ID) web-storefront --type run --tail 200' \
	  '$(LIVE_DOCTL) logs $(LIVE_APP_ID) directive-worker --type run --tail 200' \
	  '$(LIVE_DOCTL) logs $(LIVE_APP_ID) maintenance-worker --type run --tail 200' \
	  '$(LIVE_DOCTL) logs $(LIVE_APP_ID) ifood-poll-worker --type run --tail 200' \
	  '# acompanhar ao vivo: acrescente -f; reinício recente: --type run_restarted'
else
	$(APP_COMPOSE) logs -f web directive-worker
endif

deploy-ps: ## [LOCAL docker] Status dos containers desta máquina (target=1 imprime o estado do app vivo)
ifdef target
	@printf '%s\n' '$(LIVE_HEADER)' \
	  '$(LIVE_DOCTL) get $(LIVE_APP_ID)                 # fase e deployment ativo' \
	  '$(LIVE_DOCTL) list-deployments $(LIVE_APP_ID)' \
	  'curl -s $(LIVE_API_URL)/health/ready/'
else
	$(APP_COMPOSE) ps
endif

# ── Server ────────────────────────────────────────────────────────────

migrate: ## Cria/atualiza banco de dados
	$(PYTHON) manage.py migrate
	@echo "✓ Migrações aplicadas"

collectstatic: ## Coleta estáticos para STATIC_ROOT
	$(PYTHON) manage.py collectstatic --noinput
	@echo "✓ Static coletado"

run: ## Sobe servidor + tunnel + directive worker (0.0.0.0:8000)
	lsof -ti:8000 | xargs kill -9 2>/dev/null || true
	killall cloudflared 2>/dev/null || true
	killall ngrok 2>/dev/null || true
	$(PYTHON) manage.py process_directives --watch &
	cloudflared tunnel --url http://localhost:8000 2>&1 | tee .tunnel.log &
	@sleep 3
	@grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' .tunnel.log | head -1 || echo "⚠ Tunnel URL not yet available — check .tunnel.log"
	$(PYTHON) manage.py runserver 0.0.0.0:8000

dev: ## Dev: ngrok + directive worker + server (0.0.0.0:8000)
	@echo "── Dev mode: ngrok + directive worker + Django server ──"
	@echo "  Ctrl+C para parar tudo."
	$(PYTHON) manage.py process_directives --watch &
	ngrok http 8000 --domain=lathlike-thelma-undiaphanously.ngrok-free.dev > /dev/null &
	$(PYTHON) manage.py runserver 0.0.0.0:8000

seed: ## Popula banco com dados demo do deployment (flush + recria)
	$(PYTHON) manage.py seed --flush
	@echo "✓ Seed completo"

# ── Qualidade ─────────────────────────────────────────────────────────

coverage: ## Roda testes do framework com cobertura
	@echo "── Coverage ──"
	$(PYTHON) -m pytest --cov --cov-report=term-missing --cov-report=html:htmlcov -q
	@echo "✓ Relatório HTML em htmlcov/index.html"

# O alcance do ruff é um só (DEV-2026-1601): o job `Quality + deploy contract`, o `make lint` e o
# `make ready` chamam este alvo. Caminho novo ou recorte entra em RUFF_ALVOS, nunca em quem chama.
RUFF_ALVOS := .

ruff: ## Ruff nos mesmos caminhos que a CI cobra
	$(PYTHON) -m ruff check $(RUFF_ALVOS)

lint: ruff admin ## Ruff + Admin/Unfold

# Superfícies Nuxt: tipos + vitest, app por app.
#
# `make test` e `make lint` são Python — ficavam VERDES com a superfície
# quebrada. Foi assim que um `emit('confirmed')` renomeado sem querer para
# `emit('accepted')` sobreviveu: o listener continuou `@confirmed`, o passo de
# endereço do checkout parou de avançar sozinho, e nada acusou.
#
# Um app por vez, sem `-` no comando: o primeiro que quebrar para a linha.
SURFACES := storefront-nuxt hub-nuxt pos-nuxt kds-nuxt orders-nuxt production-nuxt purchase-nuxt marketing-nuxt bi-nuxt kitchensink-nuxt status-nuxt

surfaces: ## Superfícies Nuxt: typecheck + vitest de todos os apps
	@for app in $(SURFACES); do \
		echo "── $$app"; \
		(cd surfaces/$$app && npm run typecheck --silent && npx vitest run --reporter=dot) || exit 1; \
	done
	@echo "── operator-kit"
	@cd surfaces/operator-kit && npx vitest run --reporter=dot
	@echo "── operator-router (grupos de operador, ADR-030)"
	@cd surfaces/operator-router && npm test --silent
	@echo "✓ Superfícies"

surfaces-types: ## Só os tipos (rápido) — pega import morto e contrato divergente
	@for app in $(SURFACES); do \
		echo "── $$app"; \
		(cd surfaces/$$app && npm run typecheck --silent) || exit 1; \
	done
	@echo "✓ Tipos das superfícies"

# O operator-kit e o operator-router entram NOMEADOS aqui. `eslint .` roda do
# diretório de cada app e nunca alcança `../operator-kit`: o layer ditava a base
# de lint dos nove apps e era o único código de surfaces que jamais via ESLint.
# O operator-router é Node puro, fora da matriz do Nuxt, e segue a mesma regra.
surfaces-lint: ## ESLint de todas as superfícies + do layer operator-kit e do roteador
	@for app in $(SURFACES) operator-kit operator-router; do \
		echo "── $$app"; \
		(cd surfaces/$$app && npm run lint --silent) || exit 1; \
	done
	@echo "✓ Lint das superfícies"

admin: ## Admin: valida tudo de Admin/Unfold
	$(PYTHON) scripts/check_admin_surface_boundary.py
	$(PYTHON) scripts/check_unfold_canonical.py --maturity $(ADMIN_SCOPE_ARGS)
ifneq ($(ADMIN_URL),)
	@echo "✓ Admin canônico ($(ADMIN_URL))"
else
	$(PYTHON) -m pytest shopman/backstage/tests/test_admin_surface_boundary.py shopman/backstage/tests/test_unfold_canonical_templates.py shopman/backstage/tests/test_admin_operational_integration.py shopman/backstage/tests/test_admin_smoke.py -q
	@echo "✓ Admin canônico"
endif

admin-update:
	$(PYTHON) scripts/snapshot_unfold_reference.py
	$(PYTHON) scripts/check_unfold_canonical.py

admin-ui: admin

admin-ui-surfaces:
	$(PYTHON) scripts/check_unfold_canonical.py --surfaces

admin-ui-maturity:
	$(PYTHON) scripts/check_unfold_canonical.py --maturity

admin-ui-strict: admin-ui-maturity

admin-ui-test: admin

admin-ui-ci: admin

admin-ui-update: admin-update

unfold: admin

unfold-ci: admin

unfold-maturity: admin-ui-maturity

unfold-strict: admin-ui-strict

unfold-surfaces: admin-ui-surfaces

unfold-update: admin-update

lint-unfold: admin

lint-unfold-maturity: admin-ui-maturity

clean: ## Remove caches
	find . \( -path ./.git -o -path ./.venv -o -path ./node_modules \) -prune -o -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . \( -path ./.git -o -path ./.venv -o -path ./node_modules \) -prune -o -type f -name "*.pyc" -delete 2>/dev/null || true
	find . \( -path ./.git -o -path ./.venv -o -path ./node_modules \) -prune -o -type d \( -name ".pytest_cache" -o -name ".ruff_cache" -o -name "*.egg-info" \) -exec rm -rf {} + 2>/dev/null || true
	find . \( -path ./.git -o -path ./.venv -o -path ./node_modules \) -prune -o -type f -name ".DS_Store" -delete 2>/dev/null || true
	@echo "✓ Caches limpos"
