#!/usr/bin/env bash
# Comparação A/B supervisionada (OC-23; plano da Etapa II omnicanal §9.6, docs/guides/comparacao-ab-supervisionada.md).
#
# As jornadas essenciais do §5.1 (surfaces/storefront-nuxt/tests/e2e/journeys) rodam duas
# vezes na pilha das jornadas (scripts/run_storefront_journeys.sh), uma por versão:
#
#   A: seed `qa` + experimento `prova-e2e` com a coorte internal = CLI-005 (a cliente da
#      jornada, CLI-003, fica FORA e o servidor decide "a");
#   B: o mesmo seed + o mesmo experimento com a coorte internal = CLI-003 (ela fica DENTRO
#      e o servidor decide "b").
#
# Mesmo seed, mesma cliente, mesmas jornadas; só a allow-list muda, e quem decide a versão
# é o servidor (D1), nunca a URL. A regra é gravada antes de o Django subir (sem Redis o
# cache das regras é por processo). Depois das duas rodadas, o relatório
# (surfaces/storefront-nuxt/scripts/experience-compare-report.mjs) junta as capturas, o
# axe, X9, X11 e a diferença do shell (X13) em <saída>/relatorio.html e relatorio.md.
#
# São duas cenas, cada uma nas versões A e B:
#   aberta   as sete jornadas, na pilha da loja aberta 24 h, saída em <saída>;
#   fechada  só a 03-encomenda-outro-dia, na pilha da casa que fecha, saída em <saída>/fechada.
# Na cena fechada, o seed fecha a casa um minuto depois do instante fixo e o `clock` é
# regravado no instante mais dois minutos antes de o Django subir: A e B veem a mesma loja
# fechada no mesmo instante (#3575).
#
#   DATABASE_URL=postgres://localhost:5432/<banco só de jornada> scripts/run_experience_compare.sh
#   ... scripts/run_experience_compare.sh 02-retirada-hoje   # filtro do Playwright na cena aberta
#
# Os experimentos ligados são o de prova do harness e TODOS os que a loja anota com
# `EXPERIMENT(<ref>)` (surfaces/storefront-nuxt/app), com a mesma coorte: a rodada B vê
# toda a versão B que existe no código (OC-33 B2 em diante), sem lista à mão para
# envelhecer. EXPERIENCE_REFS="ref1,ref2" restringe.
#
# O relógio é fixo: as duas rodadas sobem com o MESMO instante no servidor e no navegador,
# gravado em `clock` na pasta de controle (TEST_STACK_CONTROL_DIR, config/test_clock.py).
# EXPERIENCE_NOW escolhe o instante da cena aberta (padrão hoje às 10:00 na casa); rodar à
# noite não muda o que se compara (#3574).
#
# A cena fechada precisa caber no mesmo dia local: se EXPERIENCE_NOW mais 2 min passar da
# meia-noite, a comparação recusa o instante antes de qualquer rodada (o seed recusaria o
# fechamento e as cenas abertas já teriam rodado à toa).
#
# A pilha usa as portas JOURNEYS_*_PORT do run_storefront_journeys.sh. Rode sob a trava de
# prévia da máquina: `lockf /tmp/shopman-previa.lock make experience-compare`.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"
PYTHON_BIN="${PYTHON:-${ROOT}/.venv/bin/python}"
STORE_DIR="${ROOT}/surfaces/storefront-nuxt"
OUT="${EXPERIENCE_OUT:-${STORE_DIR}/test-results/experience-compare}"
: "${DATABASE_URL:?DATABASE_URL de um banco só de jornada (o seed o apaga, duas vezes)}"

EXPERIENCE_NOW="${EXPERIENCE_NOW:-$(TZ=America/Sao_Paulo date +%Y-%m-%d)T10:00:00-03:00}"
if [[ ! "${EXPERIENCE_NOW}" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(:[0-9]{2})?(Z|[+-][0-9]{2}:[0-9]{2})$ ]] \
  || ! "${PYTHON_BIN}" -c 'import sys; from datetime import datetime; datetime.fromisoformat(sys.argv[1])' "${EXPERIENCE_NOW}" 2>/dev/null; then
  echo "EXPERIENCE_NOW inválido: '${EXPERIENCE_NOW}'. Use um instante ISO 8601 com fuso, ex.: 2026-12-09T10:00:00-03:00." >&2
  exit 2
fi
EXPERIENCE_CLOSED_NOW="$("${PYTHON_BIN}" -c 'import sys; from datetime import datetime, timedelta; print((datetime.fromisoformat(sys.argv[1]) + timedelta(minutes=2)).isoformat())' "${EXPERIENCE_NOW}")" || {
  echo "EXPERIENCE_NOW inválido: '${EXPERIENCE_NOW}' não vira o instante da cena fechada." >&2
  exit 2
}
if ! "${PYTHON_BIN}" -c '
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

fuso = ZoneInfo("America/Sao_Paulo")
aberta = datetime.fromisoformat(sys.argv[1]).astimezone(fuso)
fechada = datetime.fromisoformat(sys.argv[2]).astimezone(fuso)
sys.exit(0 if fechada.date() == aberta.date() else 1)
' "${EXPERIENCE_NOW}" "${EXPERIENCE_CLOSED_NOW}"; then
  echo "EXPERIENCE_NOW inválido: '${EXPERIENCE_NOW}' deixaria a cena fechada depois da meia-noite. Use um instante mais cedo no mesmo dia." >&2
  exit 2
fi

if [[ -z "${EXPERIENCE_REFS:-}" ]]; then
  EXPERIENCE_REFS="$(
    { echo prova-e2e; grep -rhoE 'EXPERIMENT\([a-z0-9_-]+\)' "${STORE_DIR}/app" | sed -E 's/EXPERIMENT\((.*)\)/\1/'; } \
      | awk '!seen[$0]++' | paste -sd, -
  )"
fi
export EXPERIENCE_REFS
EXPERIMENT_ARGS=""
for ref in ${EXPERIENCE_REFS//,/ }; do EXPERIMENT_ARGS+=" --experiment ${ref}"; done
echo "── Experimentos: ${EXPERIENCE_REFS} ──"

rm -rf "${OUT}/a" "${OUT}/b" "${OUT}/fechada" "${OUT}/relatorio.html" "${OUT}/relatorio.md"
mkdir -p "${OUT}"
CONTROL="$(mkdir -p "${OUT}/controle" && cd "${OUT}/controle" && pwd)"
export EXPERIENCE_NOW TEST_STACK_CONTROL_DIR="${CONTROL}"
echo "── Relógio: ${EXPERIENCE_NOW} na cena aberta; ${EXPERIENCE_CLOSED_NOW} na fechada (servidor e navegador) ──"

if [[ "${EXPERIENCE_SKIP_BUILD:-0}" != "1" ]]; then
  echo "── Build da loja (uma vez, para as duas cenas) ──"
  (cd "${STORE_DIR}" && npx nuxt build) >"${OUT}/build-loja.log" 2>&1
fi

status=0
roda_pilha () {
  local cena="$1" variant="$2" saida="$3" instante="$4" depois="$5"
  shift 5
  printf '%s' "${instante}" > "${CONTROL}/clock"
  EXPERIENCE_SCENE="${cena}" \
  EXPERIENCE_VARIANT="${variant}" \
  EXPERIENCE_OUT="${saida}" \
  JOURNEYS_PLAYWRIGHT_CONFIG=playwright.experience.config.ts \
  JOURNEYS_SKIP_BUILD=1 \
  JOURNEYS_WITH_GESTOR=0 \
  JOURNEYS_AFTER_SEED="${depois}" \
    bash "${ROOT}/scripts/run_storefront_journeys.sh" "$@" || status=1
}

for cena in aberta fechada; do
  if [[ "${cena}" == "fechada" ]]; then
    scene_out="${OUT}/fechada"
    scene_now="${EXPERIENCE_CLOSED_NOW}"
    export JOURNEYS_STORE_CLOSED=1
    export JOURNEYS_CLOSING_IN_MINUTES=1
  else
    scene_out="${OUT}"
    scene_now="${EXPERIENCE_NOW}"
    unset JOURNEYS_STORE_CLOSED JOURNEYS_CLOSING_IN_MINUTES JOURNEY_STORE_CLOSED
  fi
  echo "── Cena ${cena}: instante ${scene_now} ──"
  for variant in a b; do
    if [[ "${variant}" == "a" ]]; then cohort="CLI-005"; else cohort="CLI-003"; fi
    if [[ "${cena}" == "fechada" ]]; then
      depois="'${PYTHON_BIN}' -m shopman.shop.tests.e2e.seed_experience --cohort ${cohort}${EXPERIMENT_ARGS} && printf '%s' '${scene_now}' > '${CONTROL}/clock'"
      echo "── Rodada ${cena} $(echo "${variant}" | tr a-z A-Z): coorte internal = ${cohort}, cliente da jornada = CLI-003 ──"
      roda_pilha "${cena}" "${variant}" "${scene_out}" "${EXPERIENCE_NOW}" "${depois}" "03-encomenda-outro-dia"
    else
      depois="printf '%s' '${scene_now}' > '${CONTROL}/clock' && '${PYTHON_BIN}' -m shopman.shop.tests.e2e.seed_experience --cohort ${cohort}${EXPERIMENT_ARGS}"
      echo "── Rodada ${cena} $(echo "${variant}" | tr a-z A-Z): coorte internal = ${cohort}, cliente da jornada = CLI-003 ──"
      roda_pilha "${cena}" "${variant}" "${scene_out}" "${EXPERIENCE_NOW}" "${depois}" "$@"
    fi
  done
  echo "── Relatório (${cena}) ──"
  node "${STORE_DIR}/scripts/experience-compare-report.mjs" "${scene_out}"
done

exit "${status}"
