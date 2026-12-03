#!/usr/bin/env bash
# Pilha local descartável do cliente fantasma (spec §6, fase 1; DEV-2026-165).
#
#   scripts/fantasma/pilha.sh subir    # cópia do origin/main, seed, Django e loja compilada
#   FANTASMA_HORARIO=24h pilha.sh subir  # como antes: loja aberta 24 h, sem feriados
#   scripts/fantasma/pilha.sh estado   # o que está de pé
#   scripts/fantasma/pilha.sh descer   # mata só os PIDs gravados, remove a cópia e o banco
#
# Nunca toca no alpha nem em produção: banco SQLite que mora DENTRO da cópia descartável,
# ambiente limpo de DATABASE_URL e de chaves de serviço externo, e os mesmos serviços falsos
# da madrugada (`journeys-nightly.yml`): Stripe, ManyChat e mapas do harness E2E.
# Tudo mora em ~/.shopman-fantasma (FANTASMA_HOME); a ferramenta só mata o que ela subiu.
set -Eeuo pipefail

HOME_DIR="${FANTASMA_HOME:-${HOME}/.shopman-fantasma}"
WT="${HOME_DIR}/wt"
PIDS_FILE="${HOME_DIR}/pids"
LOGS="${HOME_DIR}/logs"
DJANGO_PORT=8765
STORE_PORT=3765
# Serviços falsos do harness, em portas próprias do fantasma.
STRIPE_PORT=8766
MANYCHAT_PORT=8767
MAPS_PORT=8768
# O checkout principal dá a .venv; o node_modules da loja vem de `npm ci` na cópia.
MAIN="${FANTASMA_MAIN:-/Users/pablovalentini/Dev/Claude/django-shopman}"
PYTHON_BIN="${MAIN}/.venv/bin/python"

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
STORE_URL="http://127.0.0.1:${STORE_PORT}"
DJANGO_URL="http://127.0.0.1:${DJANGO_PORT}"

responde() { # url -> 0 se 200 ou 302
  curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$1" 2>/dev/null | grep -qE '^(200|302)$'
}

esperar() { # url nome log
  for _ in $(seq 1 120); do
    responde "$1" && return 0
    sleep 1
  done
  echo "$2 não respondeu; fim do log:" >&2
  tail -40 "$3" >&2 || true
  return 1
}

vivo() { kill -0 "$1" >/dev/null 2>&1; }

descer() {
  if [[ -f "${PIDS_FILE}" ]]; then
    while read -r pid nome; do
      [[ -n "${pid}" ]] || continue
      if vivo "${pid}"; then
        # O filho do npx/node pode ter ficado: o PID gravado é o do processo que subimos.
        kill "${pid}" >/dev/null 2>&1 || true
        for _ in 1 2 3 4 5 6 7 8 9 10; do vivo "${pid}" || break; sleep 0.5; done
        vivo "${pid}" && kill -9 "${pid}" >/dev/null 2>&1 || true
        echo "parou ${nome} (${pid})"
      fi
    done <"${PIDS_FILE}"
    rm -f "${PIDS_FILE}"
  fi
  if [[ -d "${WT}" ]]; then
    git -C "${REPO}" worktree remove --force "${WT}" >/dev/null 2>&1 || rm -rf "${WT}"
    git -C "${REPO}" worktree prune
    echo "removeu a cópia ${WT} e o banco dela"
  fi
  rm -rf "${LOGS}" "${HOME_DIR}/otp"
  echo "descida concluída"
}

estado() {
  local de_pe=0
  echo "home: ${HOME_DIR}"
  if [[ -f "${PIDS_FILE}" ]]; then
    while read -r pid nome; do
      [[ -n "${pid}" ]] || continue
      if vivo "${pid}"; then echo "de pé    ${nome} (${pid})"; de_pe=$((de_pe + 1)); else echo "caído    ${nome} (${pid})"; fi
    done <"${PIDS_FILE}"
  else
    echo "sem arquivo de PIDs"
  fi
  [[ -d "${WT}" ]] && echo "cópia    ${WT}" || echo "sem cópia"
  responde "${DJANGO_URL}/health/live/" && echo "Django   ${DJANGO_URL} responde" || echo "Django   ${DJANGO_URL} não responde"
  responde "${STORE_URL}/" && echo "Loja     ${STORE_URL} responde" || echo "Loja     ${STORE_URL} não responde"
  [[ "${de_pe}" -gt 0 ]]
}

subir() {
  if [[ -f "${PIDS_FILE}" || -d "${WT}" ]]; then
    echo "Já existe uma pilha (ou resto dela). Rode 'descer' antes." >&2
    exit 1
  fi
  for port in "${DJANGO_PORT}" "${STORE_PORT}" "${STRIPE_PORT}" "${MANYCHAT_PORT}" "${MAPS_PORT}"; do
    if lsof -nP -iTCP:"${port}" -sTCP:LISTEN -t >/dev/null 2>&1; then
      echo "Porta ${port} ocupada: outro servidor responderia no lugar da pilha." >&2
      exit 1
    fi
  done
  [[ -x "${PYTHON_BIN}" ]] || { echo "Sem ${PYTHON_BIN}" >&2; exit 1; }
  mkdir -p "${HOME_DIR}" "${LOGS}" "${HOME_DIR}/otp"
  chmod 700 "${HOME_DIR}"
  : >"${PIDS_FILE}"
  trap 'echo "subida falhou; fim dos logs:" >&2; for l in "${LOGS}"/*.log; do echo "── ${l}" >&2; tail -15 "${l}" >&2; done; descer >&2' ERR

  echo "── cópia do origin/main ──"
  git -C "${REPO}" fetch origin main --quiet
  git -C "${REPO}" worktree add --detach "${WT}" origin/main --quiet
  git -C "${WT}" log -1 --format='commit %h %s'

  # Como o Makefile: a cópia e cada pacote do Core na frente, para o código ser o da cópia e não o do checkout principal.
  local pypath="${WT}"
  for pkg in "${WT}"/packages/*/; do pypath="${pypath}:${pkg%/}"; done

  # Ambiente limpo: nada que aponte para alpha, produção ou serviço externo real.
  local limpo=(env -i HOME="${HOME}" PATH="${PATH}" LANG="${LANG:-en_US.UTF-8}"
    DJANGO_DEBUG=true DJANGO_ALLOWED_HOSTS='*'
    DJANGO_SECRET_KEY=fantasma-local-descartavel-0123456789
    SHOPMAN_E2E_OTP_FILE="${HOME_DIR}/otp/code"
    DOORMAN_MESSAGE_SENDER_CLASS=shopman.shop.tests.e2e.otp_sender.E2EFileSender
    SHOPMAN_OTP_DELIVERY_CHAIN=
    SHOPMAN_E2E_STRIPE_API_BASE="http://127.0.0.1:${STRIPE_PORT}"
    STRIPE_SECRET_KEY=sk_test_e2e_fake_local_only
    STRIPE_PUBLISHABLE_KEY=pk_test_e2e_fake_local_only
    STRIPE_WEBHOOK_SECRET=whsec_e2e_fake_local_only
    MANYCHAT_API_BASE="http://127.0.0.1:${MANYCHAT_PORT}/fb"
    SHOPMAN_E2E_MAPS_API_BASE="http://127.0.0.1:${MAPS_PORT}"
    SHOPMAN_STOREFRONT_BASE_URL="${STORE_URL}"
    CSRF_TRUSTED_ORIGINS="${STORE_URL}"
    SHOPMAN_PRIVACY_RECEIPT_HMAC_KEY=fantasma-local-only-privacy-receipt-key-0123456789
    PYTHONPATH="${pypath}")
  # Sem DATABASE_URL o settings cai no SQLite de `<cópia>/db.sqlite3`: o banco morre com a cópia.

  echo "── dependências e build da loja ──"
  (cd "${WT}/surfaces/storefront-nuxt" && npm ci --prefer-offline --no-audit --no-fund) >"${LOGS}/npm-ci.log" 2>&1
  (cd "${WT}/surfaces/storefront-nuxt" && "${limpo[@]}" npx nuxt build) >"${LOGS}/build-loja.log" 2>&1

  cd "${WT}"
  # O seed só abre a loja 24 h e zera os feriados com o piloto automático de staging ligado
  # (`_staging_autopilot_enabled`). Sem a chave, grava o horário real da Nelson e os feriados.
  local piloto=()
  if [[ "${FANTASMA_HORARIO:-real}" == "24h" ]]; then
    piloto=(SHOPMAN_STAGING_AUTOPILOT=true SHOPMAN_STAGING_AUTOPILOT_CHANNELS=nenhum-canal)
    echo "── migrate e seed (loja aberta 24 h, como na madrugada) ──"
  else
    echo "── migrate e seed (horário real da loja) ──"
  fi
  "${limpo[@]}" "${PYTHON_BIN}" manage.py migrate --noinput >"${LOGS}/migrate.log" 2>&1
  "${limpo[@]}" ${piloto[@]+"${piloto[@]}"} \
    "${PYTHON_BIN}" manage.py seed --flush --profile qa >"${LOGS}/seed.log" 2>&1

  echo "── processos ──"
  local py_e2e=("${limpo[@]}" DJANGO_SETTINGS_MODULE=shopman.shop.tests.e2e.settings_e2e)
  sobe() { # nome comando...
    local nome="$1"; shift
    nohup "$@" >"${LOGS}/${nome}.log" 2>&1 &
    echo "$! ${nome}" >>"${PIDS_FILE}"
  }
  sobe stripe "${limpo[@]}" "${PYTHON_BIN}" -m shopman.shop.tests.e2e.fake_stripe --port "${STRIPE_PORT}" \
    --webhook-url "${DJANGO_URL}/api/webhooks/stripe/" --webhook-secret whsec_e2e_fake_local_only
  sobe manychat "${limpo[@]}" "${PYTHON_BIN}" -m shopman.shop.tests.e2e.fake_manychat --port "${MANYCHAT_PORT}"
  sobe maps "${limpo[@]}" "${PYTHON_BIN}" -m shopman.shop.tests.e2e.fake_maps --port "${MAPS_PORT}"
  sobe django "${py_e2e[@]}" "${PYTHON_BIN}" manage.py runserver "127.0.0.1:${DJANGO_PORT}" --noreload
  sobe worker "${py_e2e[@]}" "${PYTHON_BIN}" manage.py process_directives --watch
  sobe loja "${limpo[@]}" HOST=127.0.0.1 PORT="${STORE_PORT}" NUXT_DJANGO_BASE_URL="${DJANGO_URL}" \
    node "${WT}/surfaces/storefront-nuxt/.output/server/index.mjs"

  esperar "${DJANGO_URL}/health/live/" "Django" "${LOGS}/django.log"
  esperar "${STORE_URL}/" "Loja" "${LOGS}/loja.log"
  trap - ERR
  echo "Pilha de pé: loja ${STORE_URL}  Django ${DJANGO_URL}  (logs em ${LOGS})"
}

case "${1:-}" in
  subir) subir ;;
  descer) descer ;;
  estado) estado ;;
  *) echo "uso: $0 subir|descer|estado" >&2; exit 2 ;;
esac
