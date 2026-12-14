#!/usr/bin/env bash
# Sonda de clique nas telas com parâmetro (pedido, cliente, produto do catálogo, receita),
# numa pilha que este script sobe e derruba: o backend hermético de cada app (sem Django,
# sem dado vivo), o app compilado e a sonda (`surfaces/operator-kit/scripts/click-probe.mjs`).
# Igual no computador e na CI (`.github/workflows/click-probe.yml`).
#
#   scripts/run_click_probe.sh                       # os dois apps
#   CLICK_PROBE_APPS=production scripts/run_click_probe.sh
#   CLICK_PROBE_SKIP_BUILD=1 scripts/run_click_probe.sh    # usa o build que já está em .output
#
# O build do Gestor é o da matriz visual (client-only), e o da Produção é o do e2e: quem
# vai usar o `.output` para outra coisa compila de novo. Sai com 1 se a sonda reprovar em
# algum app (tela que não abriu, alvo pulado). O relatório fica em CLICK_PROBE_OUT.
# Só mata o que este script subiu.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="${CLICK_PROBE_OUT:-${ROOT}/click-probe-out}"
APPS="${CLICK_PROBE_APPS:-orders production}"
mkdir -p "${OUT}"

PIDS=()
cleanup() {
  for pid in "${PIDS[@]:-}"; do
    [[ -n "${pid}" ]] || continue
    kill "${pid}" >/dev/null 2>&1 || true
    wait "${pid}" >/dev/null 2>&1 || true
  done
}
trap cleanup EXIT

wait_for() {
  local url="$1" what="$2" log="$3"
  for _ in $(seq 1 120); do
    if curl -s -o /dev/null "${url}" 2>/dev/null; then return 0; fi
    sleep 1
  done
  echo "── ${what} não respondeu; fim do log:" >&2
  tail -40 "${log}" >&2 || true
  exit 1
}

# probe <app> <pasta> <backend> <porta do app> <porta do backend> [VAR=valor do build e do app...]
probe() {
  local app="$1" dir="${ROOT}/surfaces/$2" mock="$3" app_port="$4" mock_port="$5"
  shift 5
  local upstream="http://127.0.0.1:${mock_port}"
  local -a app_env=("NUXT_APP_BASE_URL=/" "NUXT_DJANGO_BASE_URL=${upstream}" "NUXT_PUBLIC_DJANGO_BASE_URL=${upstream}" "$@")
  for port in "${app_port}" "${mock_port}"; do
    if lsof -nP -iTCP:"${port}" -sTCP:LISTEN -t >/dev/null 2>&1; then
      echo "Porta ${port} ocupada: outro servidor responderia no lugar desta pilha." >&2
      exit 1
    fi
  done
  if [[ "${CLICK_PROBE_SKIP_BUILD:-0}" != "1" ]]; then
    echo "── Build: ${app} ──"
    if ! (cd "${dir}" && env "${app_env[@]}" npx nuxt build) >"${OUT}/build-${app}.log" 2>&1; then
      echo "── O build de ${app} falhou; fim do log:" >&2
      tail -40 "${OUT}/build-${app}.log" >&2 || true
      return 1
    fi
  fi
  (cd "${dir}" && MOCK_PORT="${mock_port}" MOCK_SCENARIO=populated node "${mock}") >"${OUT}/backend-${app}.log" 2>&1 &
  PIDS+=("$!")
  (cd "${dir}" && env "${app_env[@]}" HOST=127.0.0.1 PORT="${app_port}" node .output/server/index.mjs) >"${OUT}/app-${app}.log" 2>&1 &
  PIDS+=("$!")
  wait_for "${upstream}/" "Backend hermético de ${app}" "${OUT}/backend-${app}.log"
  wait_for "http://127.0.0.1:${app_port}/" "App ${app}" "${OUT}/app-${app}.log"
  echo "── Sonda: ${app} ──"
  (cd "${ROOT}/surfaces/operator-kit" && OUT="${OUT}" node scripts/click-probe.mjs "${app}" "http://127.0.0.1:${app_port}")
}

failed=0
for app in ${APPS}; do
  case "${app}" in
    orders)
      probe orders orders-nuxt tests/visual/mockBackend.mjs "${CLICK_PROBE_ORDERS_PORT:-3294}" "${CLICK_PROBE_ORDERS_BACKEND_PORT:-28794}" \
        ORDERS_VISUAL_CLIENT_ONLY=1 || failed=1 ;;
    production)
      # A exceção do e2e da Produção: só o harness fala com upstream HTTP local.
      probe production production-nuxt tests/e2e/mockBackend.mjs "${CLICK_PROBE_PRODUCTION_PORT:-3295}" "${CLICK_PROBE_PRODUCTION_BACKEND_PORT:-28795}" \
        SHOPMAN_ENVIRONMENT=test SHOPMAN_ALLOW_INSECURE_TEST_UPSTREAM=1 || failed=1 ;;
    *)
      echo "app desconhecido: ${app} (orders, production)" >&2
      exit 2 ;;
  esac
done
exit "${failed}"
