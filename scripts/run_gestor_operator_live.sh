#!/usr/bin/env bash
# Harness AO VIVO do Gestor (#5482): um comando sobe a pilha da suíte de operador
# (surfaces/orders-nuxt/tests/operator) e a roda. É a pilha do README da pasta, seções
# "Subir a pilha" e "Rodar", sem passo à mão:
#
#   Django semeado (banco próprio, loja aberta 24 h) + worker de directives
#   relógio de teste e nota simulada (TEST_STACK_CONTROL_DIR) + impressora simulada
#   Loja, Cozinha, Produção e PDV compilados; o Gestor compilado, que a config sobe
#   Playwright: playwright.operator.config.ts, toda jornada da pasta
#
# Uso (da raiz do repositório ou da worktree):
#   scripts/run_gestor_operator_live.sh             # sobe, roda todas, derruba
#   scripts/run_gestor_operator_live.sh j3          # filtros do Playwright passam adiante
#   GESTOR_LIVE_CLOSING_IN_MINUTES=20 scripts/run_gestor_operator_live.sh l1
#                                                   # a casa fecha hoje daqui a 20 min (a L1)
#   GESTOR_LIVE_UP_ONLY=1 ...                       # só sobe a pilha e espera (Ctrl+C derruba)
#   GESTOR_LIVE_SKIP_BUILD=1 ...                    # reaproveita os .output já compilados
#
# A L1 pede a casa que fecha hoje; na pilha de 24 h ela pula e diz por quê. Por isso a CI a
# roda numa segunda pilha, com GESTOR_LIVE_CLOSING_IN_MINUTES (o `seed --closing-in-minutes`).
# O banco é APAGADO pelo seed (`--flush`). Só mata o que este script subiu.
set -euo pipefail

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
DJANGO_URL="$(url "${DJANGO_PORT}")"
STORE_URL="$(url "${STORE_PORT}")"
KDS_URL="$(url "${KDS_PORT}")"
GESTOR_URL="$(url "${GESTOR_PORT}")"
PRODUCTION_URL="$(url "${PRODUCTION_PORT}")"
POS_URL="$(url "${POS_PORT}")"

LOG_DIR="${GESTOR_LIVE_LOG_DIR:-${TMPDIR:-/tmp}/shopman-gestor-live-${DJANGO_PORT}}"
mkdir -p "${LOG_DIR}"
DJANGO_LOG="${LOG_DIR}/django.log"
CONTROL_DIR="${LOG_DIR}/controle"
rm -rf "${CONTROL_DIR}" && mkdir -p "${CONTROL_DIR}"

# ── Python: a worktree e cada packages/* na frente do .venv ────────────────────
PY_PATH="${REPO}"
for pkg in "${REPO}"/packages/*/; do PY_PATH="${PY_PATH}:${pkg%/}"; done
# psycopg descompassado do psycopg-binary: o mesmo contorno de scripts/run_pos_e2e_live.sh.
read -r PSYCOPG_V BINARY_V < <("${PYTHON_BIN}" - <<'PY'
import importlib.metadata as m
def v(name):
    try:
        return m.version(name)
    except m.PackageNotFoundError:
        return "-"
print(v("psycopg"), v("psycopg-binary"))
PY
)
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
export SHOPMAN_OTP_DELIVERY_CHAIN=console   # código de entrada só no log, que a suíte lê
export SHOPMAN_STOREFRONT_BASE_URL="${STORE_URL}" SHOPMAN_KDS_BASE_URL="${KDS_URL}" SHOPMAN_ORDERS_BASE_URL="${GESTOR_URL}"
export SHOPMAN_PRODUCTION_BASE_URL="${PRODUCTION_URL}" SHOPMAN_POS_BASE_URL="${POS_URL}"
export CSRF_TRUSTED_ORIGINS="${STORE_URL},${KDS_URL},${GESTOR_URL},${PRODUCTION_URL},${POS_URL}"
unset REDIS_URL
export TEST_STACK_CONTROL_DIR="${CONTROL_DIR}"
export SHOPMAN_FISCAL_ADAPTER=shopman.shop.adapters.fiscal_simulated.SimulatedFiscalBackend
# A política de emissão do alpha (README): o pagamento eletrônico emite, com ou sem CPF (F2).
export SHOPMAN_FISCAL_EMISSION_RESOLVER='shopman.shop.fiscal_resolvers.on_request_or_tax_id,shopman.shop.fiscal_resolvers.eletronic_payment,shopman.shop.fiscal_resolvers.deferred_settlement,shopman.shop.fiscal_resolvers.on_requested_receipt,shopman.shop.fiscal_resolvers.intermediated_sale'

manage() { "${PYTHON_BIN}" manage.py "$@"; }

PIDS=()
cleanup() {
  for pid in "${PIDS[@]:-}"; do
    [[ -n "${pid}" ]] || continue
    kill "${pid}" >/dev/null 2>&1 || true
    wait "${pid}" >/dev/null 2>&1 || true
  done
}

wait_for() {
  local url="$1" pid="$2" label="$3" log="$4"
  for _ in $(seq 1 180); do
    if curl -fsS -o /dev/null "${url}" 2>/dev/null; then return 0; fi
    if ! kill -0 "${pid}" >/dev/null 2>&1; then
      echo "${label} encerrou antes de ficar pronto. Log (${log}):" >&2
      tail -80 "${log}" >&2 || true
      return 1
    fi
    sleep 1
  done
  echo "${label} não ficou pronto em ${url}. Log (${log}):" >&2
  tail -80 "${log}" >&2 || true
  return 1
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
if ! psql -lqt | cut -d'|' -f1 | grep -qw "${DB_NAME}"; then
  echo "── Criando o banco ${DB_NAME}"
  createdb "${DB_NAME}"
fi
echo "── migrate"
manage migrate --noinput >"${LOG_DIR}/migrate.log" 2>&1 || { tail -40 "${LOG_DIR}/migrate.log" >&2; exit 1; }
# A casa abre todo dia, o dia inteiro: é o único efeito do SHOPMAN_STAGING_AUTOPILOT no seed.
# A variável vale SÓ para o seed: o runserver e o worker sobem sem ela, senão o piloto
# automático daria os passos que a jornada quer ver o Caixa dar.
SEED_ARGS=(--flush)
if [[ -n "${GESTOR_LIVE_CLOSING_IN_MINUTES:-}" ]]; then
  SEED_ARGS+=(--closing-in-minutes "${GESTOR_LIVE_CLOSING_IN_MINUTES}")
  echo "── seed (a casa fecha hoje daqui a ${GESTOR_LIVE_CLOSING_IN_MINUTES} min; os outros dias, 24 h)"
else
  echo "── seed (loja aberta 24 h; o elenco de setup_operators vem junto)"
fi
SHOPMAN_STAGING_AUTOPILOT=true manage seed "${SEED_ARGS[@]}" >"${LOG_DIR}/seed.log" 2>&1 || { tail -40 "${LOG_DIR}/seed.log" >&2; exit 1; }

# A impressora simulada do balcão (README, passo 5; só a F3 a pede): a credencial do relay
# sai pelo comando do pareamento real e o seed a apaga, então se emite a cada seed. O
# segredo vai só para o ambiente da suíte, nunca para o log.
PRINT_BEARER="$(manage issue_print_agent_credential --terminal pdv-main --label "Impressora simulada da pilha" 2>/dev/null \
  | sed -n 's/^bearer=//p')"
[[ -n "${PRINT_BEARER}" ]] || { echo "A credencial da impressora simulada não saiu (issue_print_agent_credential)." >&2; exit 1; }

# ── Sobe tudo ──────────────────────────────────────────────────────────────────
trap cleanup EXIT INT TERM

manage runserver --noreload "127.0.0.1:${DJANGO_PORT}" >"${DJANGO_LOG}" 2>&1 &
PIDS+=($!)
DJANGO_PID=$!
manage process_directives --watch >"${LOG_DIR}/worker.log" 2>&1 &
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
serve production-nuxt "${PRODUCTION_PORT}" "Produção" NUXT_SHOPMAN_ENVIRONMENT=test SHOPMAN_ALLOW_INSECURE_TEST_UPSTREAM=1

export OPERATOR_DJANGO_URL="${DJANGO_URL}" OPERATOR_STORE_URL="${STORE_URL}" OPERATOR_KITCHEN_URL="${KDS_URL}"
export OPERATOR_PRODUCTION_URL="${PRODUCTION_URL}" OPERATOR_POS_URL="${POS_URL}"
export OPERATOR_DJANGO_LOG="${DJANGO_LOG}" OPERATOR_CONTROL_DIR="${CONTROL_DIR}" OPERATOR_GESTOR_PORT="${GESTOR_PORT}"
export OPERATOR_PRINT_AGENT_BEARER="${PRINT_BEARER}"

cat <<EOF
── Pilha de pé (banco ${DB_NAME}; logs em ${LOG_DIR})
   Django ${DJANGO_URL} · Loja ${STORE_URL} · Cozinha ${KDS_URL}
   Produção ${PRODUCTION_URL} · PDV ${POS_URL} · Gestor ${GESTOR_URL} (a suíte o sobe)
EOF

if [[ "${GESTOR_LIVE_UP_ONLY:-}" == "1" ]]; then
  echo "── GESTOR_LIVE_UP_ONLY=1: a pilha fica de pé até Ctrl+C."
  wait
  exit 0
fi

# ── Playwright: sem filtro, toda jornada da pasta ──────────────────────────────
cd surfaces/orders-nuxt
npx playwright test -c playwright.operator.config.ts "$@"
