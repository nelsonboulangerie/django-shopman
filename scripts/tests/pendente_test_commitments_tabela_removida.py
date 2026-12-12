"""Aceite da DEV-2026-1146: a tabela congelada COMMITMENTS.md e o código de transição saíram.

Os valores esperados das quatro linhas que só existiam na tabela (041, 045, 051, 053) estão aqui,
copiados da tabela de 12/12/2026, para a comparação sobreviver ao apagar dela.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

LINHAS_DA_TABELA = json.loads(r"""
{
    "DEV-2026-041": {
        "id": "DEV-2026-041",
        "tipo": "solicitacao",
        "origem": "chat 2026-11-16",
        "compromisso": "Preciso confirmar com certeza absoluta se nossa interface no Gestor de Pedidos está sendo capaz de atualizar em tempo real, de facto, nossa loja real no iFood. Tivemos alguns problemas de cancelamento, preciso saber se as pausas e TUDO o MAIS está realmente sincronizado. Sem falha, sem desculpa.",
        "dono": "Engenharia",
        "criado": "2026-11-16",
        "revisar_em": "2026-11-23",
        "gatilho": "-",
        "estado": "EM_EXECUCAO",
        "prova": "#2556 (diagnóstico medido em produção + avisos de toda falha de sincronização; módulo Merchant espera homologação do iFood, chamado 36323618)"
    },
    "DEV-2026-045": {
        "id": "DEV-2026-045",
        "tipo": "solicitacao",
        "origem": "chat",
        "compromisso": "Em paralelo ao trabalho que tem sido feito para desenvolver a Concierge do Shopman (Nice), quero desenvolver um trabalho somente leitura primeiro. Ele guiará uma refatoração posterior da Nice. O objetivo é criar um framework agnóstico para lidar com essa demanda, algo como uma inteligência de comércio conversacional",
        "dono": "Engenharia",
        "criado": "2026-11-17",
        "revisar_em": "2026-11-24",
        "gatilho": "-",
        "estado": "EM_EXECUCAO",
        "prova": "#2623 (estudo: arquitetura de referência, resposta do Claude)"
    },
    "DEV-2026-051": {
        "id": "DEV-2026-051",
        "tipo": "solicitacao",
        "origem": "chat",
        "compromisso": "vamos contratar maquinas maiores (larger runners) para destravar a fila do CI",
        "dono": "Engenharia",
        "criado": "2026-11-18",
        "revisar_em": "2026-11-25",
        "gatilho": "-",
        "estado": "ABERTO",
        "prova": "-"
    },
    "DEV-2026-053": {
        "id": "DEV-2026-053",
        "tipo": "solicitacao",
        "origem": "chat",
        "compromisso": "O alerta lifecycle_phase_stuck exige atenção no Gestor. Referência: IFOOD-261118-3030",
        "dono": "Engenharia",
        "criado": "2026-11-18",
        "revisar_em": "2026-11-25",
        "gatilho": "-",
        "estado": "ABERTO",
        "prova": "-"
    }
}
""")

SIMBOLOS_LEGADOS = re.compile(
    r"load_legacy_table|legacy_warnings|migrate_legacy|migrate-legacy|LEGACY_TABLE|parse_ledger|_ROW_ID_RE|\bload_ledger\b"
)


# docs/frentes/ é registro de coordenação, não leitor da tabela.
SEM_VARREDURA = {".git", "frentes", "node_modules", ".venv", ".revisor", ".claude", "__pycache__", ".nuxt", ".output"}
# Os que ainda citam a tabela como coisa do passado ou são desta frente (nomeados, não por padrão).
HISTORICOS = {
    "docs/coordination/commitments/README.md",
    "scripts/check_commitments.py",
    "docs/coordination/commitments/DEV-2026-1146.json",
    "scripts/tests/test_commitments_tabela_removida.py",
    "scripts/tests/pendente_test_commitments_tabela_removida.py",
}


def _arquivos(base: str) -> list[Path]:
    """Os arquivos de texto sob `base`, sem depender do git (o revisor roda numa cópia sem .git)."""
    achados = []
    for caminho in (ROOT / base).rglob("*"):
        relativo = caminho.relative_to(ROOT).as_posix()
        if (
            SEM_VARREDURA & set(caminho.relative_to(ROOT).parts)
            or relativo.startswith("docs/coordination/EVIDENCE/")
            or not caminho.is_file()
        ):
            continue
        achados.append(caminho)
    return achados


def _le(caminho: Path) -> str:
    return caminho.read_text(encoding="utf-8", errors="ignore")


def test_a_tabela_congelada_nao_existe():
    assert not (ROOT / "docs/coordination/COMMITMENTS.md").exists()


def test_nenhum_script_carrega_a_marca_de_prazo_vencida():
    achados = [
        str(p.relative_to(ROOT))
        for p in _arquivos("scripts")
        if "remove by " + "2026-11-25" in p.read_text(encoding="utf-8")
    ]
    assert achados == []


def test_nenhum_script_carrega_o_codigo_de_transicao():
    achados = [
        str(p.relative_to(ROOT))
        for p in _arquivos("scripts")
        if p.suffix == ".py"
        and p.name != Path(__file__).name
        and p.name != "pendente_" + Path(__file__).name
        and SIMBOLOS_LEGADOS.search(p.read_text(encoding="utf-8"))
    ]
    assert achados == []


def test_as_quatro_linhas_so_da_tabela_viraram_arquivo_com_os_mesmos_campos():
    for ident, esperado in LINHAS_DA_TABELA.items():
        arquivo = ROOT / "docs/coordination/commitments" / f"{ident}.json"
        assert arquivo.is_file(), ident
        assert json.loads(arquivo.read_text(encoding="utf-8")) == esperado


def test_so_os_arquivos_historicos_citam_a_tabela():
    achados = sorted(
        str(p.relative_to(ROOT))
        for p in [*_arquivos("."),]
        if "COMMITMENTS" + ".md" in _le(p)
        and str(p.relative_to(ROOT)) not in HISTORICOS
    )
    assert achados == []
