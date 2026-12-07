# A linha de frentes, brief e revisor na fila (DEV-2026-227, #4208)

Medidas que a ficha [DEV-2026-227](../../../frentes/DEV-2026-227.md) cita, guardadas para que as provas dela as leiam
sem rede. São evidência, não ordens.

| Arquivo | De onde vem |
|---|---|
| `fila-antes.txt` | Uma linha por run verde da fila de 07/12 (15:24 a 16:21 UTC): o id do run e do job Quality e a linha de resumo do pytest da linha das frentes, do brief e do revisor, copiada do log com o carimbo de tempo. No grupo do passo "Canonical go-live docs have no drift" (`Run .venv/bin/python scripts/check_adr_governance.py`), é o penúltimo resumo `passed ... in` (o último é a linha do `test_constituicao_no_revisor.py`). |
| `pr4204-duracoes.txt` | O bloco `--durations=30` e o resumo da mesma linha no PR #4204 (só medida, fechado sem merge; run 47769131428, job 146461235907). |
| `local-antes-*.txt`, `local-depois-*.txt` | Saída do pytest, em série, sem xdist, na máquina local, sem as linhas de progresso: o `test_revisor.py` e o `test_revisor_validar_cedo.py` no `main` de 07/12 (antes) e com o `prototipo.patch` aplicado (depois). |
| `prototipo.patch` | O protótipo da cópia guardada que deu os números de depois. A tarefa 1 da ficha implementa o Contrato dela, que acrescenta os testes novos. |

Confere-se com rede, run a run: `J=$(gh run view <run> --json jobs --jq '.jobs[]|select(.name|test("^Quality"))|.databaseId')`
e `gh api --allow-escape-sequences repos/nelsonboulangerie/django-shopman/actions/jobs/$J/logs`.
