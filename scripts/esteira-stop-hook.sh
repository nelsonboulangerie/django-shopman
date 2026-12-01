#!/usr/bin/env bash
#
# esteira-stop-hook.sh — a sessão NÃO encerra com trabalho dormente.
#
# Hook de `Stop` do Claude Code (registrado em ~/.claude/settings.json com o
# mesmo padrão do guard-paralelo: o wrapper procura este arquivo na raiz do repo
# e, se não existir, libera). Roda quando o Claude termina o turno.
#
# Por que existe: em 16/09/2026 o Pablo mediu 150 worktrees, dezenas de branches
# com 10 a 77 commits sem PR e decisões aprovadas que nunca viraram código no ar.
# A regra "aprovado = commit + push + PR + fila" já estava escrita e era ignorada.
# Regra sem trava é lembrete. Isto é a trava.
#
# O que bloqueia (só na worktree DESTA sessão, nunca no checkout principal):
#   - arquivo não commitado          → commit por arquivo nomeado
#   - commit não empurrado           → git push -u origin <branch>
#   - delta real sem PR              → gh pr create (draft + "WIP:" se parcial)
#   - PR verde fora da fila          → make ready pr=<N> (preflight verde do HEAD; DEV-2026-098)
#   - PR vermelho / em conflito      → conserte, ou nomeie a causa no relatório
#   - PR mergeado e branch com delta → PR de seguimento
#   - PR sem a seção "Ficou de fora"  → issue `ficou-de-fora` por item, ou "nada"
#
# Bloqueia UMA vez por turno (stop_hook_active): a segunda tentativa passa, para
# que "estou esperando a palavra do Pablo sobre X" continue sendo uma saída
# legítima — desde que dita, e com o trabalho já publicado.
#
# Contrato: stdin JSON {cwd, stop_hook_active, ...}; exit 2 + stderr = bloqueia
# e mostra o texto ao Claude. https://code.claude.com/docs/en/hooks
#
# Tempo (DEV-2026-118): o Claude Code mata o hook aos 60 s e, morto, ele não
# confere nada ("A hook didn't answer in time"). Medido em 01/12/2026: 147 Stops
# mortos em 16 dias, mediana 64 s; o `git fetch` sozinho leva 4 a 6 s com a
# máquina calma (2,8 s de ssh + 2,7 s de conferência de conectividade). Por isso:
#   - o fetch do origin/main é UM para todas as sessões: o ref é compartilhado
#     entre as worktrees, e quem buscou há menos de FETCH_TTL segundos já serviu;
#   - toda chamada de rede tem teto (`com_teto`), e as conferências locais
#     (arquivo sujo, commit não empurrado) rodam antes e não dependem dela.

set -uo pipefail
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"

payload="$(cat)"
[ "$(printf '%s' "${payload}" | jq -r '.stop_hook_active // false')" = "true" ] && exit 0
cwd="$(printf '%s' "${payload}" | jq -r '.cwd // empty')"
[ -n "${cwd}" ] || cwd="${PWD}"

git -C "${cwd}" rev-parse --git-dir >/dev/null 2>&1 || exit 0

# Checkout principal é chão compartilhado: o que está sujo ali pode ser de outra
# sessão. O guard-paralelo já cuida da escrita lá. Aqui só a worktree própria.
gd="$(git -C "${cwd}" rev-parse --absolute-git-dir 2>/dev/null)" || exit 0
gc="$(cd "${cwd}" 2>/dev/null && cd "$(git rev-parse --git-common-dir 2>/dev/null)" 2>/dev/null && pwd)" || exit 0
[ "${gd}" = "${gc}" ] && exit 0

branch="$(git -C "${cwd}" branch --show-current 2>/dev/null)"
[ -n "${branch}" ] || exit 0
[ "${branch}" = "main" ] && exit 0

# Artefato de dev que não é trabalho: não conta como "sujo". Casa em qualquer
# subpasta (o .nuxtrc mora em surfaces/<app>/).
NOISE='^.. (.*/)?(\.nuxtrc|\.alpha-tmp/|\.claude/|\.codex/|\.local-tests/|\.artifacts/|\.orders-lab/|output/|\.env|\.env\.local)$'
pend=""

dirty="$(git -C "${cwd}" status --porcelain 2>/dev/null | grep -Ev "${NOISE}" | grep -c . || true)"
[ "${dirty}" -gt 0 ] && pend+="  - ${dirty} arquivo(s) não commitados (git status --short)\n"

# Teto de rede: SIGALRM atravessa o exec e mata o comando no prazo (macOS não
# tem `timeout`). Estourou = conta como falha de rede, e a rede nunca bloqueia.
com_teto() { perl -e 'alarm shift; exec @ARGV or exit 127' "$@"; }
FETCH_TTL="${SHOPMAN_STOP_FETCH_TTL:-300}"
stamp="$(git -C "${cwd}" rev-parse --git-common-dir 2>/dev/null)"
case "${stamp}" in /*) ;; *) stamp="${cwd}/${stamp}" ;; esac
stamp="${stamp}/shopman-stop-fetch.stamp"
if ! perl -e 'my @s = stat shift; exit(@s && time - $s[9] < shift ? 0 : 1)' "${stamp}" "${FETCH_TTL}"; then
  com_teto 20 git -C "${cwd}" fetch --quiet origin main 2>/dev/null && touch "${stamp}" 2>/dev/null
fi
git -C "${cwd}" rev-parse --verify --quiet origin/main >/dev/null || exit 0
ahead="$(git -C "${cwd}" rev-list --count origin/main..HEAD 2>/dev/null || echo 0)"

if up="$(git -C "${cwd}" rev-parse --abbrev-ref '@{u}' 2>/dev/null)"; then
  n="$(git -C "${cwd}" rev-list --count "${up}..HEAD" 2>/dev/null || echo 0)"
  [ "${n}" -gt 0 ] && pend+="  - ${n} commit(s) não empurrados (git push)\n"
elif [ "${ahead}" -gt 0 ]; then
  pend+="  - branch nunca empurrada, ${ahead} commit(s) só nesta máquina (git push -u origin ${branch})\n"
fi

if [ "${ahead}" -gt 0 ] && command -v gh >/dev/null 2>&1; then
  pr="$(com_teto 15 gh pr list --head "${branch}" --state all --limit 5 \
    --json number,state,isDraft,mergeStateStatus,autoMergeRequest,statusCheckRollup \
    --jq '(map(select(.state=="OPEN"))[0]) // (map(select(.state=="MERGED"))[0]) // .[0] // empty' 2>/dev/null || true)"
  if [ -z "${pr}" ]; then
    base_tree="$(git -C "${cwd}" rev-parse 'origin/main^{tree}')"
    merged_tree="$(git -C "${cwd}" merge-tree --write-tree origin/main HEAD 2>/dev/null | head -1 || true)"
    if [ "${merged_tree}" != "${base_tree}" ]; then
      pend+="  - ${ahead} commit(s) à frente do main e NENHUM PR (gh pr create; parcial = --draft com 'WIP:' no título)\n"
    fi
  else
    prn="$(printf '%s' "${pr}" | jq -r .number)"
    state="$(printf '%s' "${pr}" | jq -r .state)"
    draft="$(printf '%s' "${pr}" | jq -r .isDraft)"
    mss="$(printf '%s' "${pr}" | jq -r '.mergeStateStatus // ""')"
    queued="$(printf '%s' "${pr}" | jq -r '.autoMergeRequest != null')"
    fail="$(printf '%s' "${pr}" | jq -r '[.statusCheckRollup[]? | select(.conclusion=="FAILURE")] | length')"
    case "${state}" in
      OPEN)
        # O que o PR deixou de fora precisa estar em issue (check "Ficou de fora
        # declarado"). Pergunta aqui para a sessão saber antes do CI reprovar.
        top="$(git -C "${cwd}" rev-parse --show-toplevel 2>/dev/null)"
        if [ "${draft}" != "true" ] && [ -f "${top}/scripts/check_ficou_de_fora.py" ] && \
          ! com_teto 15 python3 "${top}/scripts/check_ficou_de_fora.py" --pr "${prn}" >/dev/null 2>&1; then
          pend+="  - PR #${prn} não declara o que ficou de fora: issue com label ficou-de-fora para cada item + seção '## Ficou de fora' (ou 'nada') no corpo (python3 scripts/check_ficou_de_fora.py --pr ${prn})\n"
        fi
        if [ "${draft}" != "true" ]; then
          if [ "${mss}" = "DIRTY" ]; then
            pend+="  - PR #${prn} em CONFLITO com o main (merge do main no branch, resolva, push)\n"
          elif [ "${fail}" -gt 0 ]; then
            pend+="  - PR #${prn} VERMELHO: ${fail} check(s) reprovados — conserte, ou nomeie a causa e o próximo passo no relatório\n"
          elif [ "${queued}" != "true" ] && { [ "${mss}" = "CLEAN" ] || [ "${mss}" = "BEHIND" ] || [ "${mss}" = "UNSTABLE" ]; }; then
            pend+="  - PR #${prn} verde e FORA DA FILA (make preflight && make ready pr=${prn} — enfileira o HEAD com prova local; a fila é dona)\n"
          fi
        fi ;;
      MERGED)
        base_tree="$(git -C "${cwd}" rev-parse 'origin/main^{tree}')"
        merged_tree="$(git -C "${cwd}" merge-tree --write-tree origin/main HEAD 2>/dev/null | head -1 || true)"
        [ "${merged_tree}" != "${base_tree}" ] && \
          pend+="  - PR #${prn} já mergeado, mas o branch tem commits além dele — PR de seguimento em branch novo\n" ;;
    esac
  fi
fi

[ -n "${pend}" ] || exit 0

{
  echo "ESTEIRA: a sessão não encerra com trabalho dormente. Pendente em ${branch}:"
  printf '%b' "${pend}"
  echo
  echo "Regra da casa (CLAUDE.md, 'A ESTEIRA'): aprovado = commit → push → PR → make preflight → make ready pr=<N>, no mesmo turno."
  echo "Versionamento reverte; trabalho parado na worktree é invisível para o Pablo e para as outras sessões."
  echo "Faça agora: commit por ARQUIVO nomeado, push, PR (draft 'WIP:' se parcial), enfileire se verde."
  echo "Se está bloqueado por decisão que só o Pablo pode tomar: publique o que existe, escreva a pergunta"
  echo "no relatório final com o número do PR, e encerre — a segunda tentativa de parar passa."
} >&2
exit 2
