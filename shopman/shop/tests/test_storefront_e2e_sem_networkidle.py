"""O Storefront E2E não espera rede ociosa (DEV-2026-1593, #2860).

Toda tela da loja abre ao montar o SSE da loja viva (``/sse/loja``, ``useLiveStore``),
e o Playwright conta o stream aberto como pedido em voo: o ``networkidle`` só chega
quando sobra meio segundo de rede quieta entre o fim da carga e a montagem. Sem essa
folga, a espera estoura em 30 s. Foi o que derrubou seis testes do #5788 na fila de
23/12 e o que impede o harness de rodar nesta máquina (#2860).

A prontidão de uma tela da loja é o app hidratado, nunca a rede ociosa. O aceite lê
os arquivos que o job roda (os que ``scripts/run_storefront_e2e.sh`` passa ao pytest)
e reprova qualquer chamada que receba o literal ``"networkidle"``, em
argumento ou palavra-chave.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HARNESS = ROOT / "scripts" / "run_storefront_e2e.sh"


def _job_files() -> list[Path]:
    """Os arquivos de teste que o harness do Storefront E2E entrega ao pytest."""
    found = re.findall(r"shopman/shop/tests/e2e/test_\w+\.py", HARNESS.read_text(encoding="utf-8"))
    return [ROOT / name for name in dict.fromkeys(found)]


def _waits_for_idle_network(path: Path) -> list[str]:
    """As chamadas do arquivo que recebem ``"networkidle"`` (argumento ou palavra-chave)."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    sites = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        values = [*node.args, *(keyword.value for keyword in node.keywords)]
        if any(isinstance(value, ast.Constant) and value.value == "networkidle" for value in values):
            sites.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    return sites


def test_o_job_tem_arquivos_de_teste():
    files = _job_files()
    assert files, f"{HARNESS.relative_to(ROOT)} não passa nenhum arquivo de teste ao pytest"
    missing = [str(path.relative_to(ROOT)) for path in files if not path.is_file()]
    assert not missing, f"o harness roda arquivos que não existem: {missing}"


def test_nenhuma_tela_da_loja_espera_rede_ociosa():
    sites = [site for path in _job_files() for site in _waits_for_idle_network(path)]
    assert not sites, (
        "O Storefront E2E espera 'networkidle' numa tela que mantém o SSE da loja aberto; "
        "a espera só termina por sorte. Espere o app hidratar (_open_store): " + ", ".join(sites)
    )
