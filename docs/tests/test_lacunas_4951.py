"""Aceite do reparo das lacunas da auditoria #4951 na ficha DEV-2026-1044.

A auditoria do PR #4950 mediu as lacunas abaixo no `main` `27490bc5f`:

1. A ficha DEV-2026-298 afirma cobrir cada classe inválida, mas a reprodução da
   auditoria procurava `total_q = 1.5` e não via o `12.5` que o teste já cobre.
2. Nenhuma prova da ficha DEV-2026-1044 executa o Vitest de
   `usePosOfflineSales.report.test.ts`; o arquivo poderia quebrar na coleta ou
   afirmar outra coisa e todas as provas continuariam verdes.
3. O `test_lacuna_1` de `docs/tests/test_lacunas_4753.py` confere que o peso existe,
   mas não que ele parece medido.
4. A prova de peso da ficha DEV-2026-1044 mede só
   `test_pos_fila_de_outro_dispositivo.py`; o peso de `test_pos_offline_queue.py`
   não tem fonte.

No main de antes este aceite falha por `AssertionError`: a ficha 1044 não tem
prova executável do Vitest nem medição do peso da fila, e o aceite antigo não
confere o valor. No PR, ele lê a ficha histórica, o teste do servidor e o aceite
antigo; não toca banco, rede nem browser.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
NOVA = RAIZ / "docs/frentes/DEV-2026-1115.md"
HISTORICA = RAIZ / "docs/frentes/DEV-2026-1044.md"
ACEITE_ANTIGO = RAIZ / "docs/tests/test_lacunas_4753.py"
SERVIDOR = RAIZ / "shopman/backstage/tests/test_pos_offline_queue.py"
REPORT = RAIZ / "surfaces/pos-nuxt/tests/composables/usePosOfflineSales.report.test.ts"
LEDGER = RAIZ / "docs/coordination/commitments/DEV-2026-1115.json"
ACEITE = "docs/tests/test_lacunas_4951.py"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _prosa(caminho: Path) -> str:
    return " ".join(_texto(caminho).split())


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _prova(comando_contem: str) -> dict:
    provas = _cabecalho(_texto(HISTORICA)).get("provas") or []
    achadas = [prova for prova in provas if comando_contem in prova["comando"]]
    assert achadas, f"nenhuma prova da ficha 1044 contém {comando_contem!r}"
    return achadas[0]


def test_lacuna_1_as_classes_invalidas_tem_trava_no_teste_do_servidor():
    servidor = _texto(SERVIDOR)
    assert re.search(r"id\s*=\s*\d+", servidor), "o teste do servidor não cobre id numérico"
    assert re.search(r"total_q\s*=\s*\d+\.\d+", servidor), "o teste do servidor não cobre total_q decimal"
    plano = _prosa(HISTORICA)
    assert "`id` numérico" in plano, "o plano da ficha 1044 não nomeia id numérico"
    assert "`total_q` booleano, negativo e decimal" in plano, (
        "o plano da ficha 1044 não nomeia total_q decimal"
    )


def test_lacuna_2_e_3_a_ficha_1044_executa_o_vitest():
    prova = _prova("vitest run tests/composables/usePosOfflineSales.report.test.ts")
    assert "if [ -d surfaces/pos-nuxt/node_modules ]" in prova["comando"], (
        "a prova não decide entre executar e prender o hash"
    )
    assert hashlib.sha256(REPORT.read_bytes()).hexdigest() in prova["comando"], (
        "o fallback sem dependências não prende o hash do arquivo do Vitest"
    )
    assert "hashlib.sha256" in prova["comando"], "o fallback não confere o hash"
    assert 'it("na volta da conexão' in _texto(REPORT), "o caso da volta não é teste executável"
    assert 'it("no relógio de 30 s' in _texto(REPORT), "o caso do relógio não é teste executável"


def test_comentario_1_o_aceite_4753_confere_o_peso_da_fila():
    texto = _texto(ACEITE_ANTIGO)
    bloco = texto[texto.index("def test_lacuna_1_"):texto.index("def test_lacuna_2_")]
    assert "SERVIDOR_REL" in bloco, "a lacuna 1 do aceite antigo não lê a constante da fila"
    assert "10 <= pesos[SERVIDOR_REL] <= 90" in bloco, (
        "a lacuna 1 só confere que o peso existe, não que parece medido"
    )
    assert 'SERVIDOR_REL = "shopman/backstage/tests/test_pos_offline_queue.py"' in texto, (
        "o aceite antigo não declara a constante da fila"
    )


def test_comentario_4_o_peso_da_fila_tem_medicao_na_ficha():
    prova = _prova("--weights")
    assert "test_pos_offline_queue.py" in prova["comando"], "a prova não mede a fila do PDV"
    assert "test_shards.py --measure" in prova["comando"], "a prova não usa a medição dos shards"
    assert "--junitxml" in prova["comando"], "a prova não mede pelo JUnit"
    assert "--weights" in prova["comando"], (
        "a prova gravaria no registro versionado em vez de medir numa cópia"
    )
    assert "assert 10 <= real <= 90" in prova["comando"], "a prova não confere o valor medido"


def test_a_frente_o_aceite_e_o_compromisso_estao_registrados():
    cabecalho = _cabecalho(_texto(NOVA))
    assert cabecalho["id"] == "DEV-2026-1115"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["aceite"] == [ACEITE]
    assert len(cabecalho["tarefas"]) == 1
    tarefa = cabecalho["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    for caminho in (
        ACEITE,
        "docs/frentes/DEV-2026-1115.md",
        "docs/frentes/DEV-2026-1044.md",
        "docs/tests/test_lacunas_4753.py",
        "docs/coordination/commitments/DEV-2026-1115.json",
    ):
        assert caminho in tarefa["pode_tocar"], f"{caminho} fora do pode_tocar"
    compromisso = json.loads(_texto(LEDGER))
    assert compromisso["estado"] == "FEITO", "o compromisso da frente não está FEITO"
    assert compromisso["prova"] != "-", "o compromisso FEITO está sem prova"
