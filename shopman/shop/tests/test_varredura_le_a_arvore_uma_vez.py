"""Trava do #5798: a medida que vários testes da varredura consomem sai de uma leitura só.

O `make ready` roda `pytest -m varredura` antes de enfileirar, com a meta de 60 s em 4
workers. Seis arquivos liam e analisavam a árvore inteira a cada teste: o contrato de
idempotência relia o `shopman/` para cada uma das 28 entradas da allowlist, as fronteiras de
import parseavam o mesmo arquivo em vinte testes, o gate do silêncio analisava o shop em seis
recortes. A medida agora é memoizada por processo, e esta trava reprova se a memória sumir.

Guardar a árvore (AST) para todos não serve: só o `shopman/` de produção ocupa uns 550 MB por
processo, vezes quatro workers. O que se guarda é a medida pequena (imports, sítios, veredito).

Limite deliberado: a trava cobre as medidas que já são compartilhadas. Uma varredura NOVA que
releia a árvore por teste não reprova aqui; uma regra geral precisaria saber de que arquivo veio
cada `ast.parse` (ele recebe texto, não caminho) e confundiria o trecho de exemplo que vários
testes parseiam de propósito.
"""

from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path

import pytest

from shopman.backstage.tests import test_alert_types_registrados as alertas
from shopman.shop.tests import test_action_idempotency_contract as idempotencia
from shopman.shop.tests import test_aviso_se_prova_pelo_banco as aviso
from shopman.shop.tests import test_import_boundaries as fronteiras
from shopman.shop.tests import test_mock_so_em_teste as mock_em_producao

pytestmark = pytest.mark.varredura

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "check_silent_swallow.py"


def _gate_do_silencio():
    if "check_silent_swallow" in sys.modules:
        return sys.modules["check_silent_swallow"]
    spec = importlib.util.spec_from_file_location("check_silent_swallow", _SCRIPT)
    modulo = importlib.util.module_from_spec(spec)
    # Registro antes do exec: `@dataclass` resolve as anotações por `sys.modules`.
    sys.modules["check_silent_swallow"] = modulo
    spec.loader.exec_module(modulo)
    return modulo


@pytest.fixture
def parses(monkeypatch) -> list[str]:
    """Conta os `ast.parse` do teste."""
    contados: list[str] = []
    original = ast.parse

    def contando(source, *args, **kwargs):
        contados.append(source)
        return original(source, *args, **kwargs)

    monkeypatch.setattr(ast, "parse", contando)
    return contados


def test_os_imports_de_um_arquivo_se_leem_uma_vez(tmp_path, parses):
    arquivo = tmp_path / "modulo.py"
    arquivo.write_text("import json\nfrom os import path\n", encoding="utf-8")

    assert list(fronteiras._imports(arquivo)) == list(fronteiras._imports(arquivo)) == [(1, "json"), (2, "os")]
    assert len(parses) == 1, "o mesmo arquivo foi parseado duas vezes no mesmo processo"


def test_os_tipos_de_alerta_de_um_arquivo_se_leem_uma_vez(tmp_path, monkeypatch, parses):
    monkeypatch.setattr(alertas, "_RAIZ", tmp_path)
    arquivo = tmp_path / "grava.py"
    arquivo.write_text('create_operator_alert(type="tipo_da_trava_5798")\n', encoding="utf-8")

    assert alertas._varrer(arquivo)[0] == alertas._varrer(arquivo)[0] == {"tipo_da_trava_5798"}
    assert len(parses) == 1, "o mesmo arquivo foi parseado duas vezes no mesmo processo"


def test_o_veredito_do_silencio_sai_uma_vez_por_texto(tmp_path, monkeypatch):
    gate = _gate_do_silencio()
    analises: list[str] = []
    original = gate.scan_python

    def contando(path, source):
        analises.append(path)
        return original(path, source)

    monkeypatch.setattr(gate, "scan_python", contando)
    caminho = "shopman/shop/services/trava_5798.py"
    arquivo = tmp_path / caminho
    arquivo.parent.mkdir(parents=True)
    arquivo.write_text(f"# {tmp_path}\ndef f():\n    return 1\n", encoding="utf-8")

    assert gate.scan_file(tmp_path, caminho) is gate.scan_file(tmp_path, caminho)
    assert len(analises) == 1, "o mesmo texto foi analisado duas vezes no mesmo processo"

    # A chave é o texto: arquivo mudado nunca reusa o veredito velho.
    arquivo.write_text(f"# {tmp_path}\ndef f():\n    return 2\n", encoding="utf-8")
    gate.scan_file(tmp_path, caminho)
    assert len(analises) == 2


@pytest.mark.parametrize(
    "medida",
    [idempotencia._action_sites, mock_em_producao._medir, aviso._medir],
    ids=["acoes_do_contrato_de_idempotencia", "mock_em_producao", "aviso_trocado_em_teste"],
)
def test_a_medida_da_arvore_inteira_fica_na_memoria_do_processo(medida):
    # Chamar a medida aqui custaria a leitura fria da árvore no worker que roda a trava, o
    # custo que o #5798 tirou; basta provar que ela é memoizada.
    assert callable(getattr(medida, "cache_clear", None)), (
        f"{medida.__module__}.{medida.__qualname__} voltou a reler a árvore a cada teste que a "
        "consome; ponha @functools.cache de volta (#5798)."
    )
