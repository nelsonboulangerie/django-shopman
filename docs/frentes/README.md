# Frentes

Um arquivo por frente, `DEV-AAAA-NNN.md`, com o ID do ledger (`make intake`). Formato, `tipo`,
`estado` e tarefas: §3.1 de [`ESQUEMA-CHEFE-REVISOR-EXECUTOR.md`](../plans/ESQUEMA-CHEFE-REVISOR-EXECUTOR.md).
Só o Chefe escreve aqui e muda `estado`. Trava: `scripts/check_frentes.py`; estado do dia: `make estado`.
