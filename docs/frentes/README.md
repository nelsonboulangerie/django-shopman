# Frentes

Um arquivo por frente, `DEV-AAAA-NNN.md`, com o ID do ledger (`make intake`). Formato, `tipo`,
`estado` e tarefas: §3.1 de [`ESQUEMA-CHEFE-REVISOR-EXECUTOR.md`](../plans/ESQUEMA-CHEFE-REVISOR-EXECUTOR.md).
Só o Chefe escreve aqui e muda `estado`. Trava: `scripts/check_frentes.py`; estado do dia: `make estado`.

## Convenções lidas pelas travas e pelo `make brief`

- **`pode_tocar` (T3).** Lista de padrões de caminho relativo à raiz do repositório. `*` não
  atravessa `/`; `**` atravessa diretórios; `?` é um caractere que não é `/`; padrão sem
  curinga casa o arquivo exato. Todo arquivo do PR tem de casar algum padrão da tarefa.
- **`teto_linhas` (T3).** Linhas adicionadas do PR (`git diff --numstat`), padrão 600. Não contam
  lockfile, `*.min.*`, binário nem os contratos que o repositório regenera por comando
  (`ARQUIVOS_GERADOS` em `scripts/check_commitments.py`).
- **`## Notas por tarefa`.** Um bloco por tarefa, abrindo com `### Tarefa <n>` (ex.: `### Tarefa 2`)
  e indo até o próximo `###`. O `make brief frente=<id> tarefa=<n>` imprime só o bloco da tarefa.
- **`make brief`.** Lê a frente e imprime a jornada (`## Jornada ...`), o `## Pronto é`, as notas da
  tarefa, o `pode_tocar`, o `teto_linhas`, o `aceite`, as regras do
  `.claude/agents/executor.md` e as convenções vivas.
- **`trilho` (DEV-2026-308).** `"rapido"` (só até a tag `go-live-v1`): reparo de uma tarefa, ficha FECHADA no próprio
  PR do aceite e do código, prova vermelho-verde na CI. Sem o campo, o rito. Regra inteira: §3.8 do esquema.
