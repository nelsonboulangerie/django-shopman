"""As fixtures de corpo de anúncio falam de disponibilidade, não de sair do forno (#4908).

O PR #4910 trocou o modelo do seed e a conferência da IA para "Disponível a partir das ...".
Ficaram as fixtures de corpo de anúncio do Marketing, do shop e do backstage. A regra do
dono (24/11/2026, `suite-vocabulary`) é: sobre o PRODUTO, disponibilidade; a frase antiga
não descreve o que o cliente pode fazer agora, e o horário é a informação que ele precisa.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.varredura

ROOT = Path(__file__).resolve().parents[3]

_VERB = r"(?:sai|saiu|sair|saem|sa[ií]ram|saindo|sairá|sairão|saía|saíam|saída|saídas|saído|saídos)"
_BANNED = re.compile(
    rf"(?<!\w){_VERB}(?:\s+\w+){{0,2}}?\s+dos?\s+fornos?(?!\w)",
    re.IGNORECASE,
)

_ROOTS = (
    "surfaces/marketing-nuxt/tests",
    "shopman/shop/tests",
    "shopman/backstage/tests",
)

# O assunto destes arquivos é justamente a frase antiga: um prova que o seed não a usa
# mais, o outro prova que o detector a reconhece. Eles continuam podendo citá-la.
_ALLOWED = frozenset(
    {
        "shopman/shop/tests/test_marketing_seed_copy.py",
        "shopman/backstage/tests/test_vocabulario_de_tela.py",
        "shopman/shop/tests/test_marketing_fixtures_disponibilidade.py",
    }
)


def _python_strings(path: Path) -> list[str]:
    """Os literais de string do arquivo, sem as docstrings (o mesmo critério da trava)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docstrings = {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
        and node.body
        and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant)
        and isinstance(node.body[0].value.value, str)
    }
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings
    ]


def _strip_comments(text: str) -> str:
    """Apaga comentário de TS/Vue preservando as linhas, para não acusar prosa."""
    blank = lambda chunk: re.sub(r"[^\n]", " ", chunk)  # noqa: E731
    text = re.sub(r"/\*[\s\S]*?\*/", lambda match: blank(match.group(0)), text)
    text = re.sub(r"<!--[\s\S]*?-->", lambda match: blank(match.group(0)), text)
    return re.sub(
        r"(^|[^:])//[^\n]*",
        lambda match: match.group(1) + blank(match.group(0)[len(match.group(1)):]),
        text,
        flags=re.MULTILINE,
    )


def _offenders() -> list[str]:
    found: list[str] = []
    for root in _ROOTS:
        for path in sorted((ROOT / root).rglob("*")):
            if not path.is_file() or path.suffix not in {".py", ".ts", ".vue"}:
                continue
            relative = path.relative_to(ROOT).as_posix()
            if relative in _ALLOWED:
                continue
            if path.suffix == ".py":
                for text in _python_strings(path):
                    found.extend(f"{relative}: {match.group(0)}" for match in _BANNED.finditer(text))
            else:
                text = _strip_comments(path.read_text(encoding="utf-8"))
                for match in _BANNED.finditer(text):
                    line = text.count("\n", 0, match.start()) + 1
                    found.append(f"{relative}:{line}: {match.group(0)}")
    return found


def test_marketing_fixtures_falam_de_disponibilidade_e_nao_de_sair_do_forno():
    offenders = _offenders()
    assert offenders == [], (
        "Fixture de corpo de anúncio ainda diz sair do forno; sobre o produto a casa fala de "
        "disponibilidade ('Disponível a partir das 10h'). Onde:\n  " + "\n  ".join(offenders)
    )


def test_mock_visual_do_anuncio_diz_quando_o_produto_esta_disponivel():
    """A ausência da frase antiga não basta: o modelo do mock precisa dizer a hora."""
    import runpy

    mock = runpy.run_path(str(ROOT / "surfaces/marketing-nuxt/tests/visual/mock_backend.py"))
    model = mock["template"]()
    bodies = [model["body"], *(variant["body"] for variant in model["platform_variants"].values())]
    bodies.append(mock["legacy_announcement"]()["body"])
    without_availability = [
        body
        for body in bodies
        if not re.search(r"\bdisponíve(?:l|is)\s+a partir das 10h", body, re.IGNORECASE)
    ]
    assert without_availability == [], (
        "O mock visual do anúncio não diz quando o produto está disponível: "
        + " | ".join(without_availability)
    )
