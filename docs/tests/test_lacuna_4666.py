"""Aceite do reparo das lacunas da auditoria #4666 na ficha DEV-2026-284.

A auditoria do PR #4632 (árvore 6149c3284) mediu duas lacunas na ficha:

1. o contrato prometia cinco casos que travavam listas de versões do erpbrasil, mas as listas
   aceitavam qualquer versão exata e as versões incompatíveis (1.8.1, 1.9.0 e 3.3.0 a 3.3.3)
   não ficavam travadas, então voltariam pelo Dependabot;
2. as provas eram greps estáticos e nenhuma consultava a exigência instalada que decide a
   trava, embora seja ela que diz qual versão precisa ficar de fora.

A emenda de 09/12 (PR #4686) tirou o erpbrasil da frente e registrou os fatos de rede como
evidência. Este aceite falha por AssertionError no main de antes, onde a prova offline do motivo
não existe, e passa no PR, onde a ficha DEV-2026-284 tem a prova 7 que roda o aceite do dateutil
e lê a exigência do botocore instalado.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-284.md"
FICHA_DA_FRENTE = RAIZ / "docs/frentes/DEV-2026-1037.md"
ACEITE = "docs/tests/test_lacuna_4666.py"


def _texto(caminho: Path) -> str:
    return caminho.read_text(encoding="utf-8")


def _cabecalho(caminho: Path) -> dict:
    linhas = _texto(caminho).splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _prova_do_dateutil() -> dict | None:
    """A prova da ficha DEV-2026-284 que roda o aceite do dateutil, se ela existe."""
    for prova in _cabecalho(FICHA)["provas"]:
        comando = prova.get("comando", "")
        if "test_travas_do_dependabot.py" in comando and "-m pytest" in comando:
            return prova
    return None


def test_lacuna_1_a_ficha_nao_promete_trava_do_erpbrasil_sem_fixar_as_versoes():
    texto = _texto(FICHA)
    # Os dois casos que a auditoria viu nascerem aceitando listas sem fixar as versões.
    assert "test_as_tres_travas_medidas" not in texto
    assert "test_erpbrasil_tem_grupo_proprio" not in texto
    contrato = texto.split("## Contrato", 1)[1].split("## Constituição", 1)[0]
    # O contrato atual trava só o dateutil, com a faixa exata que o aceite cobra.
    assert '{"dependency-name": "python-dateutil", "versions": [">=3.0.0"]}' in contrato
    assert "Nada do erpbrasil" in contrato
    # O que ficou de fora tem issue própria: a trava inteira do erpbrasil segue na #3700.
    fora = texto.split("## Fora desta frente", 1)[1]
    assert "#3700" in fora
    assert "erpbrasil" in fora


def test_lacuna_2_a_prova_do_motivo_consulta_a_exigencia_instalada():
    prova = _prova_do_dateutil()
    assert prova is not None, "a ficha não tem prova que rode o aceite do dateutil"
    comando = prova["comando"]
    assert "-m pytest" in comando
    assert "test_travas_do_dependabot.py" in comando
    for rede in ("pip install", "pip download", "curl ", "wget "):
        assert rede not in comando, f"a prova do motivo usa rede: {rede}"
    assert "botocore" in (prova.get("afirma") or "")
    texto = " ".join(_texto(FICHA).split())
    assert "não são prova" in texto
    assert "As provas checam só o que está no repositório" in texto
    proc = subprocess.run(["bash", "-c", comando], cwd=RAIZ, capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, (proc.stdout + proc.stderr)[-2000:]


def test_o_aceite_do_dateutil_le_a_exigencia_instalada():
    fonte = _texto(RAIZ / "scripts/tests/test_travas_do_dependabot.py")
    assert 'requires("botocore")' in fonte
    assert "python-dateutil" in fonte
    assert 'Version("3.0.0")' in fonte


def test_a_frente_registra_as_lacunas_resolvidas():
    assert FICHA_DA_FRENTE.is_file(), "a ficha DEV-2026-1037 registra a verificação das lacunas #4666"
    cabecalho = _cabecalho(FICHA_DA_FRENTE)
    assert cabecalho["id"] == "DEV-2026-1037"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["aceite"] == [ACEITE]
    assert len(cabecalho["tarefas"]) == 1
    tarefa = cabecalho["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert ACEITE in tarefa["pode_tocar"]
