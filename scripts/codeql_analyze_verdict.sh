#!/usr/bin/env bash
# Veredito do passo Analyze do CodeQL (DEV-2026-127).
#
# A fila desmonta o grupo `gh-readonly-queue/*` no meio da análise (outro PR sai, o grupo
# é refeito); o `analyze` então morre com "ref ... not found". Isso não é achado nem
# falha da análise: o grupo morto é refeito pela fila de qualquer forma. Falha com o ref
# AINDA existindo, ou ref que não é de grupo da fila, continua reprovando.
#
# uso: codeql_analyze_verdict.sh <outcome do analyze> <evento> <ref>
set -u
outcome="${1:?outcome}"; event="${2:?evento}"; ref="${3:?ref}"
[ "$outcome" = "failure" ] || exit 0
if [ "$event" = "merge_group" ]; then
  git ls-remote --exit-code origin "$ref" >/dev/null 2>&1
  # 2 = "o ref não existe no remoto" (qualquer outro código é erro real, e reprova)
  if [ $? -eq 2 ]; then
    echo "::notice::grupo da fila desmontado durante o CodeQL ($ref não existe mais); a fila refaz o grupo"
    exit 0
  fi
fi
echo "::error::CodeQL Analyze falhou com o ref presente: falha real"
exit 1
