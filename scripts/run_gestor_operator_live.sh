#!/usr/bin/env bash
# Harness AO VIVO do Gestor (#5482): um comando sobe a pilha da suíte de operador
# (surfaces/orders-nuxt/tests/operator, README "Subir a pilha" e "Rodar") e a roda: Django
# semeado (loja 24 h) e worker, relógio de teste, nota e impressora simuladas; loja, Cozinha,
# Produção e PDV compilados; o Gestor compilado, que o playwright.operator.config.ts sobe.
#   scripts/run_gestor_operator_live.sh          # toda jornada da pasta; argumentos filtram
#   GESTOR_LIVE_CLOSING_IN_MINUTES=30 ... l1     # a casa fecha hoje daqui a 30 min (a L1,
#                                                # que pula na pilha de 24 h)
#   GESTOR_LIVE_UP_ONLY=1 ... / GESTOR_LIVE_SKIP_BUILD=1 ...   # só sobe / reusa os .output
#   GESTOR_LIVE_SUITE=production-nuxt ... jp1    # a suíte de operador da Produção na mesma
#                                                # pilha (a J-P1, #5074); quem sobe a Produção
#                                                # é a suíte, na porta da pilha
# O seed APAGA o banco (`--flush`). Só mata o que este script subiu.
set -euo pipefail

# A suíte que roda: a do Gestor (padrão) ou a da Produção. As duas sobem o app delas pelo
# playwright.operator.config.ts; a pilha em volta é a mesma.
SUITE="${GESTOR_LIVE_SUITE:-orders-nuxt}"
case "${SUITE}" in
  orders-nuxt | production-nuxt) ;;
  *) echo "GESTOR_LIVE_SUITE=${SUITE} não existe: use orders-nuxt (o padrão) ou production-nuxt." >&2; exit 1 ;;
esac

REPO="$(git rev-parse --show-toplevel)"
cd "${REPO}"
# Numa worktree o `.venv` mora na árvore principal (o diretório do .git comum).
MAIN_ROOT="$(cd "$(git rev-parse --git-common-dir)/.." && pwd)"
PYTHON_BIN="${PYTHON:-${MAIN_ROOT}/.venv/bin/python}"

# ── A pilha: portas e banco próprios (as do README da suíte) ───────────────────
DJANGO_PORT="${GESTOR_LIVE_DJANGO_PORT:-8062}"
STORE_PORT="${GESTOR_LIVE_STORE_PORT:-3180}"
KDS_PORT="${GESTOR_LIVE_KDS_PORT:-3183}"
GESTOR_PORT="${GESTOR_LIVE_GESTOR_PORT:-3184}"
PRODUCTION_PORT="${GESTOR_LIVE_PRODUCTION_PORT:-3185}"
POS_PORT="${GESTOR_LIVE_POS_PORT:-3186}"
DB_NAME="${GESTOR_LIVE_DB:-shopman_gestor_live}"

url() { echo "http://127.0.0.1:$1"; }
DJANGO_URL="$(url "${DJANGO_PORT}")" STORE_URL="$(url "${STORE_PORT}")" KDS_URL="$(url "${KDS_PORT}")"
GESTOR_URL="$(url "${GESTOR_PORT}")" PRODUCTION_URL="$(url "${PRODUCTION_PORT}")" POS_URL="$(url "${POS_PORT}")"
LOG_DIR="${GESTOR_LIVE_LOG_DIR:-${TMPDIR:-/tmp}/shopman-gestor-live-${DJANGO_PORT}}"
mkdir -p "${LOG_DIR}"
DJANGO_LOG="${LOG_DIR}/django.log"
CONTROL_DIR="${LOG_DIR}/controle"
rm -rf "${CONTROL_DIR}" && mkdir -p "${CONTROL_DIR}"

# ── Python: a worktree e cada packages/* na frente do .venv ────────────────────
PY_PATH="${REPO}"
for pkg in "${REPO}"/packages/*/; do PY_PATH="${PY_PATH}:${pkg%/}"; done
# psycopg descompassado do psycopg-binary: o mesmo contorno de scripts/run_pos_e2e_live.sh.
read -r PSYCOPG_V BINARY_V < <("${PYTHON_BIN}" -c 'import importlib.metadata as m
v = lambda n: m.version(n) if any(d.metadata["Name"].lower() == n for d in m.distributions()) else "-"
print(v("psycopg"), v("psycopg-binary"))')
if [[ "${BINARY_V}" != "-" && "${PSYCOPG_V}" != "${BINARY_V}" ]]; then
  SHIM="${XDG_CACHE_HOME:-${HOME}/.cache}/shopman-e2e/psycopg-${BINARY_V}"
  [[ -d "${SHIM}/psycopg" ]] || "${PYTHON_BIN}" -m pip install -q --no-deps --target "${SHIM}" "psycopg==${BINARY_V}"
  PY_PATH="${SHIM}:${PY_PATH}"
fi
export PYTHONPATH="${PY_PATH}${PYTHONPATH:+:${PYTHONPATH}}"

# ── Ambiente do Django (README, passo 1) ───────────────────────────────────────
export DATABASE_URL="postgres://localhost:5432/${DB_NAME}"
export DJANGO_DEBUG=true DJANGO_ALLOWED_HOSTS='*'
export DJANGO_SECRET_KEY="${DJANGO_SECRET_KEY:-dev-local-gestor-live-harness-1234567890}"
export DATABASE_CONN_MAX_AGE=0
# O código de entrada sai num arquivo, como o SMS da cliente (o log o redige, #3736).
export SHOPMAN_OTP_DELIVERY_CHAIN="" SHOPMAN_E2E_OTP_FILE="${LOG_DIR}/codigo"
export DOORMAN_MESSAGE_SENDER_CLASS=shopman.shop.tests.e2e.otp_sender.E2EFileSender
export SHOPMAN_STOREFRONT_BASE_URL="${STORE_URL}" SHOPMAN_KDS_BASE_URL="${KDS_URL}" SHOPMAN_ORDERS_BASE_URL="${GESTOR_URL}"
export SHOPMAN_PRODUCTION_BASE_URL="${PRODUCTION_URL}" SHOPMAN_POS_BASE_URL="${POS_URL}"
export CSRF_TRUSTED_ORIGINS="${STORE_URL},${KDS_URL},${GESTOR_URL},${PRODUCTION_URL},${POS_URL}"
# As telas se conhecem: o PDV abre as Entregas do Gestor, e o Gestor devolve ao PDV (E2, #6407).
export NUXT_PUBLIC_ORDERS_URL="${GESTOR_URL}/" NUXT_PUBLIC_POS_URL="${POS_URL}/"
unset REDIS_URL
export TEST_STACK_CONTROL_DIR="${CONTROL_DIR}"
# A central de entregas simulada (ensaio X4 e X10): o alpha tem a TaOn ligada, e com ela o cartão
# Pronto oferece "Chamar entregador". OPERATOR_TAON=0 sobe a pilha sem central nenhuma.
export OPERATOR_TAON="${OPERATOR_TAON:-0}"
if [[ "${OPERATOR_TAON}" == 1 ]]; then
  export SHOPMAN_COURIER_ADAPTER=shopman.shop.adapters.courier_mock MACHINE_COMPANY_NAME=TaOn
  export MACHINE_WEBHOOK_TOKEN=e2e-courier-token MACHINE_API_KEY=e2e-courier-key
fi
export SHOPMAN_FISCAL_ADAPTER=shopman.shop.adapters.fiscal_simulated.SimulatedFiscalBackend
# A política de emissão do alpha (README): o pagamento eletrônico emite, com ou sem CPF (F2).
export SHOPMAN_FISCAL_EMISSION_RESOLVER='shopman.shop.fiscal_resolvers.on_request_or_tax_id,shopman.shop.fiscal_resolvers.eletronic_payment,shopman.shop.fiscal_resolvers.deferred_settlement,shopman.shop.fiscal_resolvers.on_requested_receipt,shopman.shop.fiscal_resolvers.intermediated_sale'

manage() { "${PYTHON_BIN}" manage.py "$@"; }

PIDS=()
cleanup() { for pid in "${PIDS[@]:-}"; do [[ -z "${pid}" ]] || { kill "${pid}" || true; wait "${pid}" || true; } >/dev/null 2>&1; done; }
wait_for() {  # url pid nome log: espera responder; se o processo morre ou o prazo acaba, mostra o log
  for _ in $(seq 1 180); do
    curl -fsS -o /dev/null "$1" 2>/dev/null && return 0
    kill -0 "$2" >/dev/null 2>&1 || break
    sleep 1
  done
  echo "$3 não ficou pronto em $1. Log ($4):" >&2; tail -80 "$4" >&2 || true; return 1
}

for port in "${DJANGO_PORT}" "${STORE_PORT}" "${KDS_PORT}" "${GESTOR_PORT}" "${PRODUCTION_PORT}" "${POS_PORT}"; do
  if lsof -nP -iTCP:"${port}" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "A porta ${port} já está ocupada (lsof -nP -iTCP:${port} -sTCP:LISTEN). Derrube a pilha anterior ou escolha outra porta." >&2
    exit 1
  fi
done

# ── Compilados (README, passos 3 e 4) ──────────────────────────────────────────
# Build de produção, não `nuxt dev`: o dev recarrega sozinho e derruba jornada longa. Antes
# do seed: na pilha da casa que fecha, o relógio até o fechamento começa a contar no seed.
APPS=(storefront-nuxt kds-nuxt production-nuxt pos-nuxt orders-nuxt)
for app in operator-kit "${APPS[@]}"; do
  if [[ ! -d "surfaces/${app}/node_modules" ]]; then
    echo "── npm ci em surfaces/${app}"
    (cd "surfaces/${app}" && npm ci --no-audit --no-fund --loglevel=error)
  fi
done
if [[ "${GESTOR_LIVE_SKIP_BUILD:-}" != "1" ]]; then
  for app in "${APPS[@]}"; do
    echo "── nuxt build ${app} (log em ${LOG_DIR}/build-${app}.log)"
    # A Produção liga o envelope estrito de produção: compila como `local` (README).
    build_env=()
    [[ "${app}" == production-nuxt ]] && build_env=(NUXT_DJANGO_BASE_URL="${DJANGO_URL}" NUXT_SHOPMAN_ENVIRONMENT=local)
    (cd "surfaces/${app}" && env ${build_env[@]+"${build_env[@]}"} npx nuxt build) \
      >"${LOG_DIR}/build-${app}.log" 2>&1 || { tail -60 "${LOG_DIR}/build-${app}.log" >&2; exit 1; }
  done
fi
for app in "${APPS[@]}"; do
  [[ -f "surfaces/${app}/.output/server/index.mjs" ]] || { echo "surfaces/${app} sem .output: rode sem GESTOR_LIVE_SKIP_BUILD." >&2; exit 1; }
done

# ── Banco, migrate, seed (README, passo 2) ─────────────────────────────────────
psql -lqt | cut -d'|' -f1 | grep -qw "${DB_NAME}" || createdb "${DB_NAME}"
# O dia da rodada (DEV-2026-1455): seed, jornadas e L1 contam o mesmo "hoje", longe do fim
# dele. À noite o relógio de teste adianta 8 h (config/test_clock.run_start); `clock-base` é
# o relógio da rodada, a que toda jornada volta (support/clock.ts). GESTOR_LIVE_STARTS_AT
# finge a hora real do começo (ISO com fuso), para reproduzir a rodada da noite na CI.
STACK_START="$("${PYTHON_BIN}" -m config.test_clock ${GESTOR_LIVE_STARTS_AT:+"${GESTOR_LIVE_STARTS_AT}"})"
if [[ -n "${STACK_START}" ]]; then
  printf '%s' "${STACK_START}" >"${CONTROL_DIR}/clock-base"
  cp -p "${CONTROL_DIR}/clock-base" "${CONTROL_DIR}/clock"
  echo "── relógio da rodada: começa em ${STACK_START}"
fi
echo "── migrate"
manage migrate --noinput >"${LOG_DIR}/migrate.log" 2>&1 || { tail -40 "${LOG_DIR}/migrate.log" >&2; exit 1; }
# SHOPMAN_STAGING_AUTOPILOT abre a casa 24 h no seed, e SÓ no seed: no runserver e no worker o
# piloto automático daria os passos que a jornada quer ver o Caixa dar.
SEED_ARGS=(--flush)
if [[ -n "${GESTOR_LIVE_CLOSING_IN_MINUTES:-}" ]]; then
  SEED_ARGS+=(--closing-in-minutes "${GESTOR_LIVE_CLOSING_IN_MINUTES}")
  echo "── seed (a casa fecha hoje daqui a ${GESTOR_LIVE_CLOSING_IN_MINUTES} min; os outros dias, 24 h)"
else
  echo "── seed (loja aberta 24 h; o elenco de setup_operators vem junto)"
fi
SHOPMAN_STAGING_AUTOPILOT=true manage seed "${SEED_ARGS[@]}" >"${LOG_DIR}/seed.log" 2>&1 || { tail -40 "${LOG_DIR}/seed.log" >&2; exit 1; }

# A impressora simulada (README, passo 5; a F3): a credencial do relay sai pelo comando do
# pareamento real, a cada seed; o segredo vai só para o ambiente da suíte, nunca para o log.
PRINT_BEARER="$(manage issue_print_agent_credential --terminal pdv-main --label "Impressora simulada da pilha" 2>/dev/null \
  | sed -n 's/^bearer=//p')"
[[ -n "${PRINT_BEARER}" ]] || { echo "A credencial da impressora simulada não saiu (issue_print_agent_credential)." >&2; exit 1; }

# O agente do balcão das jornadas do ensaio (o programa da impressora e da gaveta, que o navegador
# acha na loopback): quem responde é a jornada (support/counter.ts). O terminal só precisa do
# token que o Admin gera ao salvar; sem ele, o PDV diz "Gaveta não configurada".
manage shell -c "
from shopman.cashman.models import Terminal
t = Terminal.objects.get(ref='pdv-main')
hardware = dict((t.metadata or {}).get('hardware') or {})
hardware['cash_drawer'] = {**(hardware.get('cash_drawer') or {}), 'token': 'agente-simulado'}
t.metadata = {**(t.metadata or {}), 'hardware': hardware, 'auto_lock_seconds': 900}
t.save(update_fields=['metadata'])
"

# ── Sobe tudo ──────────────────────────────────────────────────────────────────
trap cleanup EXIT INT TERM

# O python direto, não a função `manage`: o `kill` do fim acerta o processo, não um subshell.
"${PYTHON_BIN}" manage.py runserver --noreload "127.0.0.1:${DJANGO_PORT}" >"${DJANGO_LOG}" 2>&1 &
PIDS+=($!)
DJANGO_PID=$!
"${PYTHON_BIN}" manage.py process_directives --watch >"${LOG_DIR}/worker.log" 2>&1 &
PIDS+=($!)
wait_for "${DJANGO_URL}/health/live/" "${DJANGO_PID}" "Django" "${DJANGO_LOG}"

serve() {
  local app="$1" port="$2" label="$3"
  shift 3
  env "$@" HOST=127.0.0.1 PORT="${port}" NUXT_DJANGO_BASE_URL="${DJANGO_URL}" NUXT_PUBLIC_DJANGO_BASE_URL="${DJANGO_URL}" \
    node "surfaces/${app}/.output/server/index.mjs" >"${LOG_DIR}/${app}.log" 2>&1 &
  PIDS+=($!)
  wait_for "$(url "${port}")/" "$!" "${label}" "${LOG_DIR}/${app}.log"
}
serve storefront-nuxt "${STORE_PORT}" "Loja"
serve kds-nuxt "${KDS_PORT}" "Cozinha"
serve pos-nuxt "${POS_PORT}" "PDV"
# A exceção declarada de teste da Produção (README): o envelope estrito aceita o Django local.
# Na suíte da Produção quem a sobe é a suíte, na mesma porta, com a mesma exceção.
if [[ "${SUITE}" == production-nuxt ]]; then
  export OPERATOR_PRODUCTION_PORT="${PRODUCTION_PORT}"
else
  serve production-nuxt "${PRODUCTION_PORT}" "Produção" NUXT_SHOPMAN_ENVIRONMENT=test SHOPMAN_ALLOW_INSECURE_TEST_UPSTREAM=1
fi

export OPERATOR_DJANGO_URL="${DJANGO_URL}" OPERATOR_STORE_URL="${STORE_URL}" OPERATOR_KITCHEN_URL="${KDS_URL}"
export OPERATOR_PRODUCTION_URL="${PRODUCTION_URL}" OPERATOR_POS_URL="${POS_URL}"
export OPERATOR_OTP_FILE="${SHOPMAN_E2E_OTP_FILE}" OPERATOR_CONTROL_DIR="${CONTROL_DIR}" OPERATOR_GESTOR_PORT="${GESTOR_PORT}"
export OPERATOR_PRINT_AGENT_BEARER="${PRINT_BEARER}"

echo "── Pilha de pé (banco ${DB_NAME}; logs em ${LOG_DIR}): Django ${DJANGO_URL}; a suíte ${SUITE} sobe o app dela"

[[ "${GESTOR_LIVE_UP_ONLY:-}" != "1" ]] || { echo "── GESTOR_LIVE_UP_ONLY=1: a pilha fica de pé até Ctrl+C."; wait; exit 0; }

# ── Playwright: sem filtro, toda jornada da pasta ──────────────────────────────
cd "surfaces/${SUITE}"
npx playwright test -c playwright.operator.config.ts "$@"
