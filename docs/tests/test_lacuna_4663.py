"""Aceite da lacuna #4663: a ficha DEV-2026-285 prende o baseline do vivo.

Falha no main de antes porque a ficha 285 ainda provava o merchant antigo
(`f36a17d0`) e a ordem antiga dos hosts (`sistema` primeiro), não registrava a
baseline do gate no cabeçalho e não deixava a cópia cifrada com a #4651. Passa
quando a ficha prende os valores de 09/12 e registra a única prova que não roda
offline.
"""

import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-285.md"
EVIDENCE = RAIZ / "docs/coordination/EVIDENCE/DEV-2026-285/drift-2026-12-10.txt"
MERCHANT = "0c7b8e5f-de76-42e5-b5b3-d24a726b66f7"
HOSTS = "img.nelsonboulangerie.com.br,sistema.boulangerie.com.br"


def _cabecalho_e_linhas() -> tuple[dict, list[str]]:
    linhas = FICHA.read_text(encoding="utf-8").splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1 : fim])), linhas


def _comandos() -> str:
    provas = _cabecalho_e_linhas()[0]["provas"]
    return "\n".join(prova["comando"] for prova in provas)


def _secao(titulo: str) -> str:
    linhas = FICHA.read_text(encoding="utf-8").splitlines()
    inicio = next(i for i, linha in enumerate(linhas) if linha.strip() == f"## {titulo}")
    fim = next((i for i in range(inicio + 1, len(linhas)) if linhas[i].startswith("## ")), len(linhas))
    return "\n".join(linhas[inicio + 1 : fim])


def test_a_ficha_prende_o_merchant_e_os_hosts_do_vivo():
    comandos = _comandos()
    assert MERCHANT in comandos
    assert HOSTS in comandos


def test_a_baseline_medida_pelo_gate_fica_no_cabecalho():
    _, linhas = _cabecalho_e_linhas()
    cabecalho = "\n".join(linhas[:29])
    assert "deploy-spec-drift context=shopman-do-app-admin" in cabecalho
    assert "40b86e35" in cabecalho
    assert MERCHANT in cabecalho
    assert HOSTS in cabecalho


def test_a_prova_da_copia_cifrada_fica_com_a_limpeza():
    fora = _secao("Fora desta frente")
    assert "#4651" in fora
    assert "ANTES e DEPOIS" in fora


def test_a_varredura_da_prova_2_ignora_o_pycache():
    assert "--exclude-dir=__pycache__" in _comandos()


def test_a_evidencia_do_gate_registra_o_app_e_o_drift_limpo():
    assert EVIDENCE.is_file()
    texto = EVIDENCE.read_text(encoding="utf-8")
    assert "app 40b86e35" in texto
    assert "[OK] spec_drift" in texto
    assert "CONCIERGE_TRIAGE_CLASSIFIER" in texto
    assert "BI__NUXT_PUBLIC_ORDERS_URL" in texto
