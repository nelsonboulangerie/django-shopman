#!/bin/bash
# Lançador da conferência semanal do CEST (DEV-2026-1619). A tarefa agendada chama a cópia instalada dele:
#     ~/Dev/Claude/.chefe-trabalho/conferencia-cest/rodar.sh
# Ele põe de pé uma worktree temporária do origin/main, roda o scripts/conferir_cest.py DAQUELA árvore e a remove
# no fim, também quando falha: o código que roda é sempre o do main, por mais atrás que esteja o checkout principal.
# Mudou aqui, copie de novo para lá. Opções (--seco) passam adiante. CONFERENCIA_RAIZ troca o repositório no teste.
RAIZ="${CONFERENCIA_RAIZ:-$HOME/Dev/Claude/django-shopman}"
REGISTRO="$(dirname "$RAIZ")/.chefe-trabalho/conferencia-cest/registro.jsonl"
COPIA="$RAIZ/.claude/worktrees/conferencia-cest"

falhou() {
  echo "{\"at\": \"$(date +%Y-%m-%dT%H:%M:%S%z)\", \"result\": \"falhou\", \"reason\": \"lançador: $1\"}" | tee -a "$REGISTRO"
  exit 1
}
remove() {
  [ -e "$COPIA" ] || return 0
  erro="$(git -C "$RAIZ" worktree remove --force "$COPIA" 2>&1)" ||
    falhou "a worktree temporária não saiu de $COPIA: $(echo "$erro" | tr '\n"\\' "  /")"
}

mkdir -p "$(dirname "$REGISTRO")"
git -C "$RAIZ" fetch -q origin main || falhou "o git fetch do origin/main falhou"
remove  # sobra de uma volta que morreu no meio; o nome é só dele
trap remove EXIT
git -C "$RAIZ" worktree add -q --detach "$COPIA" origin/main || falhou "não deu para criar a worktree temporária"
cd "$COPIA" || falhou "a worktree temporária sumiu"
PYTHONPATH="$(make -s --no-print-directory pythonpath)" || falhou "o make pythonpath falhou"
export PYTHONPATH
"$RAIZ/.venv/bin/python" scripts/conferir_cest.py --registro "$REGISTRO" "$@"
saida=$?
[ $saida -ne 3 ] || exit 1  # falhou e já gravou o motivo
[ $saida -eq 0 ] || falhou "o conferir_cest.py morreu sem gravar o motivo (saída $saida)"
