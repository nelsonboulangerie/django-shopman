"""Aceite do reparo da lacuna da auditoria #4475 na ficha fechada DEV-2026-264.

A auditoria do PR #4467 abriu a #4475 com uma lacuna: o corpo da ficha fechada DEV-2026-264 cita as
provas 10 a 16, mas o cabeçalho carrega nove provas. As provas 10 a 14 continuam executáveis no
`main`; as provas 15 e 16 mediam o `main` antes da tarefa 2 e viraram retrato histórico na versão
`9d54f51a3`, que o próprio corpo da ficha nomeia. A ficha fechada não é reescrita (#4991): a decisão
mora na ficha do reparo e neste aceite, que reexecuta os fatos e trava a cobertura.

Este arquivo falha por `AssertionError` no `main` de antes (a ficha do reparo não existe) e passa no
PR. Ele lê `docs/`, `shopman/` e o histórico do git; não toca rede, banco nem browser.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1090.md"
FICHA_AUDITADA = RAIZ / "docs/frentes/DEV-2026-264.md"
LEDGER = RAIZ / "docs/coordination/commitments/DEV-2026-1090.json"
ACEITE = "docs/tests/test_lacunas_4475.py"
NORMA = RAIZ / "docs/reference/normas"
VERSAO_HISTORICA = "9d54f51a3"

DECISAO = (
    "- Lacuna 1 (`docs/frentes/DEV-2026-264.md`, linha 106, \"provas 4 a 7 e 9 a 15\" e \"prova "
    "16\"): o corpo cita as provas 10 a 16, mas o cabeçalho da ficha fechada carrega nove provas. "
    "Decisão: as provas 10 a 14 continuam executáveis no `main`; as provas 15 e 16 mediam o `main` "
    "antes da tarefa 2 e viraram retrato histórico na versão `9d54f51a3`, que o próprio corpo da "
    "ficha nomeia. Reexecutar esse retrato dentro da ficha fechada obrigaria a reescrever as nove "
    "provas do cabeçalho, que medem o `main` antes da tarefa 2 de propósito (#4991), então a ficha "
    "fechada não muda. Esta ficha do reparo cobre os fatos citados: as cinco provas executáveis e as "
    "oito leituras gravadas hoje (as sete da ficha mais a IN 75/2020), cada uma com URL, data e "
    "selo. O aceite `docs/tests/test_lacunas_4475.py` reexecuta e trava essa cobertura."
)


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _rodar(comando: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", comando], cwd=RAIZ, capture_output=True, text=True, timeout=180)


def _prova(numero: int) -> dict:
    provas = _cabecalho(_texto(FICHA)).get("provas") or []
    assert len(provas) >= numero, f"a ficha do reparo tem {len(provas)} prova(s), falta a {numero}"
    return provas[numero - 1]


def _historica() -> dict | None:
    """O cabeçalho da ficha na versão que o corpo nomeia; None se o clone não tem o commit."""
    proc = subprocess.run(
        ["git", "show", f"{VERSAO_HISTORICA}:docs/frentes/DEV-2026-264.md"],
        cwd=RAIZ, capture_output=True, text=True, timeout=60,
    )
    if proc.returncode != 0:
        return None
    return _cabecalho(proc.stdout)


def test_a_ficha_do_reparo_registra_a_decisao():
    texto = " ".join(_texto(FICHA).split())
    assert " ".join(DECISAO.split()) in texto, "a ficha do reparo não registra a decisão da lacuna"


def test_as_cinco_provas_citadas_10_a_14_continuam_executaveis():
    prova = _prova(2)
    assert "10 a 14" in prova["afirma"], prova["afirma"]
    proc = _rodar(prova["comando"])
    assert proc.returncode == 0, (proc.stdout[-2000:], proc.stderr[-2000:])
    historica = _historica()
    if historica is None:
        pytest.skip("clone sem o commit 9d54f51a3")
    assert len(historica["provas"]) == 16, "a versão histórica tem as 16 provas citadas"
    for numero in range(10, 15):
        assert historica["provas"][numero - 1]["comando"] in prova["comando"], numero


def test_as_oito_leituras_gravadas_tem_url_data_e_selo():
    arquivos = sorted(f for f in NORMA.glob("*.md") if f.name != "README.md")
    assert len(arquivos) == 8, [f.name for f in arquivos]
    nomes = {f.name for f in arquivos}
    assert "in-75-2020.md" in nomes, "a leitura da IN 75/2020 da tarefa 2 está no repositório"
    url = re.compile(
        r"^- URL: https://(anvisalegis\.datalegis\.net|anmlegis\.datalegis\.net|www\.planalto\.gov\.br)/\S+$",
        re.M,
    )
    for arquivo in arquivos:
        texto = _texto(arquivo)
        assert url.search(texto), arquivo.name
        assert re.search(r"^- Lido em: 2026-12-08 ", texto, re.M), arquivo.name
        assert re.search(r"^- Situação: \S", texto, re.M), arquivo.name
    proc = _rodar(_prova(3)["comando"])
    assert proc.returncode == 0, (proc.stdout[-2000:], proc.stderr[-2000:])


def test_as_provas_15_e_16_sao_retrato_historico():
    """As duas provas que mediam o antes da tarefa 2 falham hoje porque a tarefa 2 as corrigiu."""
    rdc_429 = _texto(NORMA / "rdc-429-2020.md")
    assert "Lido em: 2026-12-08 02:35" in _texto(NORMA / "in-75-2020.md")
    assert "NÃO se leu na fonte oficial" not in rdc_429, "a RDC 429 já aponta a IN 75 lida"
    assert "SEM mover a data" not in _texto(RAIZ / "shopman/shop/legal_parameters.py")
    proc = subprocess.run(
        [sys.executable, "-B", "-c", (
            "import sys; sys.path.insert(0, '.'); from datetime import date; "
            "from shopman.shop.legal_parameters import PARAMETROS, vencidos; "
            "p = [x for x in PARAMETROS if x.chave == 'rotulagem_nutricional_proprio_estabelecimento'][0]; "
            "sys.exit(0 if p.conferido_em == date(2026, 12, 8) and vencidos(date(2026, 12, 10)) == [] else 1)"
        )],
        cwd=RAIZ, capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, (proc.stdout[-2000:], proc.stderr[-2000:])


def test_a_ficha_fechada_nao_e_reescrita():
    texto = _texto(FICHA_AUDITADA)
    cabecalho = _cabecalho(texto)
    assert cabecalho["estado"] == "FECHADA"
    assert len(cabecalho["provas"]) == 9, "a ficha fechada mantém as nove provas do cabeçalho"
    corpo = " ".join(texto.split("---", 2)[2].split())
    assert "estão na versão desta ficha em" in corpo
    assert VERSAO_HISTORICA in corpo


def test_as_provas_citadas_alem_do_cabecalho_tem_fonte_nomeada():
    """O teste da issue cobra o cabeçalho; a ficha fechada nomeia a versão que tem as 16 provas."""
    texto = _texto(FICHA_AUDITADA)
    cabecalho = _cabecalho(texto)
    corpo = texto.split("---", 2)[2]
    citadas = {int(n) for n in re.findall(r"provas?\s+(\d+)", corpo, re.I)}
    assert citadas == set(range(1, 17)), sorted(citadas)
    assert max(citadas) > len(cabecalho["provas"]), "a citação além do cabeçalho é o que a issue mediu"
    assert "As provas 1 a 16 citadas" in " ".join(corpo.split())
    assert VERSAO_HISTORICA in corpo
    historica = _historica()
    if historica is None:
        pytest.skip("clone sem o commit 9d54f51a3")
    assert len(historica["provas"]) == 16


def test_a_ficha_do_reparo_entra_fechada_e_o_compromisso_feito():
    ficha = _cabecalho(_texto(FICHA))
    assert ficha["id"] == "DEV-2026-1090"
    assert ficha["tipo"] == "reparo"
    assert ficha["estado"] == "FECHADA"
    assert ficha["trilho"] == "rapido"
    assert ficha["aceite"] == [ACEITE]
    tarefa = ficha["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert {
        ACEITE,
        FICHA.relative_to(RAIZ).as_posix(),
        LEDGER.relative_to(RAIZ).as_posix(),
    } <= set(tarefa["pode_tocar"])

    ledger = json.loads(_texto(LEDGER))
    assert ledger["id"] == "DEV-2026-1090"
    assert ledger["estado"] == "FEITO"
    assert ledger["prova"].startswith("PR #"), "o compromisso FEITO cita o PR da prova"
