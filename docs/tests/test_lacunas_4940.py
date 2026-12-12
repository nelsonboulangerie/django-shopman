"""Aceite do reparo das lacunas da auditoria #4940 na ficha DEV-2026-1037.

A auditoria do PR #4937 mediu três lacunas no reparo da #4666:

1. o primeiro teste de `docs/tests/test_lacuna_4666.py` enumerava os dois nomes fracos
   conhecidos (`test_as_tres_travas_medidas` e `test_erpbrasil_tem_grupo_proprio`), e um
   contrato que voltasse a prometer uma trava fraca do erpbrasil sob outro nome
   (`test_erpbrasil_faixas`) continuava passando;
2. a ficha DEV-2026-1037 citava o `origin/main` `6d7acc49c` e a emenda do PR #4686, mas
   nenhuma das quatro provas consultava o ref ou verificava o PR;
3. nenhum teste do aceite lia `docs/coordination/commitments/DEV-2026-1037.json`, embora o
   contrato da ficha mande o compromisso `FEITO`.

Este arquivo falha por `AssertionError` no main de antes (o guarda aceita o nome novo, a
prova do ref não existe e o aceite não lê o compromisso) e passa no PR.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
ACEITE_4666 = RAIZ / "docs/tests/test_lacuna_4666.py"
FICHA = RAIZ / "docs/frentes/DEV-2026-1037.md"
RETRATO = RAIZ / "docs/tests/fixtures/commit_6d7acc49c.json"
ACEITE = "docs/tests/test_lacunas_4940.py"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(caminho: Path) -> dict:
    linhas = _texto(caminho).splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _aceite_da_4666():
    spec = importlib.util.spec_from_file_location("aceite_4666_da_4940", ACEITE_4666)
    assert spec is not None and spec.loader is not None
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def test_lacuna_1_o_guarda_recusa_trava_fraca_do_erpbrasil_sob_nome_novo(monkeypatch):
    """Nomes novos, inclusive com maiúsculas, também têm de reprovar."""
    modulo = _aceite_da_4666()
    original = modulo._texto
    for nome in (
        "test_erpbrasil_faixas",
        "test_ERPBRASIL_faixas",
        "test_e\u0301erpbrasil_faixas",
        "test_e\u034frpbrasil_faixas",
        "test_dateutil_travado_a_partir_da_3\u034f",
        "test_dateutil_travado_a_partir_da_3\u200bcaso_novo",
        "test_dateutil_travado_a_partir_da_3/test_caso_novo",
    ):
        fraco = original(modulo.FICHA).replace(
            "## Constituição",
            f"- `{nome}`: aceita qualquer lista exata como trava do erpbrasil.\n\n## Constituição",
            1,
        )
        monkeypatch.setattr(
            modulo,
            "_texto",
            lambda caminho, fraco=fraco: fraco if caminho == modulo.FICHA else original(caminho),
        )
        try:
            modulo.test_lacuna_1_a_ficha_nao_promete_trava_do_erpbrasil_sem_fixar_as_versoes()
        except AssertionError:
            continue
        raise AssertionError(
            f"o guarda aceitou a trava fraca do erpbrasil sob o nome novo `{nome}`"
        )


def test_lacuna_2_a_ficha_prova_o_origin_main_citado():
    """A ficha tem de provar o `6d7acc49c` e o PR #4686 que a Jornada afirma."""
    provas = _cabecalho(FICHA)["provas"]
    da_origem = [prova for prova in provas if "6d7acc49c" in prova["comando"]]
    assert da_origem, "a ficha cita o origin/main 6d7acc49c sem prova que o consulte"
    comando = da_origem[0]["comando"]
    assert "docs/tests/fixtures/commit_6d7acc49c.json" in comando, (
        "a prova do ref não lê o retrato de 11/12"
    )
    retrato = json.loads(_texto(RETRATO))
    assert retrato["commit"].startswith("6d7acc49c"), retrato["commit"]
    assert retrato["ancestral_de_origin_main"] is True
    assert retrato["ficha_284"]["tem_trava_dateutil"] is True
    assert retrato["ficha_284"]["nada_do_erpbrasil"] is True
    assert retrato["ficha_284"]["fora_3700"] is True
    assert retrato["merge_do_4686"]["assunto"].startswith("Merge pull request #4686")
    assert retrato["merge_do_4686"]["ancestral_de_6d7acc49c"] is True
    proc = subprocess.run(
        ["bash", "-c", comando],
        cwd=RAIZ,
        capture_output=True,
        text=True,
        env={**os.environ, "SHOPMAN_PROVA_OFFLINE": "1"},
        timeout=60,
    )
    assert proc.returncode == 0, (proc.stdout + proc.stderr)[-2000:]


def test_lacuna_3_o_aceite_le_o_compromisso_feito():
    """O contrato manda o compromisso `FEITO`; o aceite da #4666 tem de ler o registro."""
    fonte = _texto(ACEITE_4666)
    assert "docs/coordination/commitments/DEV-2026-1037.json" in fonte, (
        "o aceite da #4666 não lê o compromisso da frente"
    )
    modulo = _aceite_da_4666()
    teste = getattr(modulo, "test_o_compromisso_da_frente_esta_feito", None)
    assert callable(teste), "o aceite da #4666 não tem o teste do compromisso"
    teste()
