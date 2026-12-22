"""DEV-2026-284: o python-dateutil fica travado no Dependabot a partir da versão que o botocore recusa.

Até o botocore 1.44 era a 3 (``python-dateutil<3``, #3891); o 1.45 aceita ``<5`` (DEV-2026-1471), e a trava passou
a 5. Sem ela, o PR do Dependabot voltaria a cada segunda com uma versão que não instala. O teste lê a exigência
real do botocore instalado: no dia em que o teto mudar, ele diz que a trava muda. Sem Django e sem rede: roda com ``-p no:django``, como os outros testes de ``scripts/``.
"""

from __future__ import annotations

import ast
import os
import re
import tomllib
from importlib.metadata import requires
from pathlib import Path

import pytest
import yaml
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda.
EXERCISES = (".github/dependabot.yml", "constraints.txt", "Makefile", "pyproject.toml")

ROOT = Path(__file__).resolve().parents[2]


def travas_do_pip(dado: object) -> list:
    """O `ignore` da única entrada pip da raiz; YAML torto reprova por asserção, nunca por AttributeError."""
    assert isinstance(dado, dict), "o dependabot.yml não é um mapa"
    updates = dado.get("updates")
    assert isinstance(updates, list), "o dependabot.yml não tem a lista updates"
    assert all(isinstance(u, dict) for u in updates), "entrada de updates que não é mapa"
    pips = [u for u in updates if u.get("package-ecosystem") == "pip" and u.get("directory") == "/"]
    assert len(pips) == 1, f"o dependabot.yml tem {len(pips)} entradas pip da raiz; é uma"
    ignore = pips[0].get("ignore", [])
    assert isinstance(ignore, list), "o ignore do pip não é lista"
    assert all(isinstance(t, dict) for t in ignore), "entrada do ignore do pip que não é mapa"
    return ignore


def _fixado(nome: str) -> Version:
    for linha in (ROOT / "constraints.txt").read_text(encoding="utf-8").splitlines():
        pacote, sep, versao = linha.strip().partition("==")
        if sep and pacote.strip().lower() == nome.lower():
            return Version(versao.strip())
    raise AssertionError(f"{nome} não está fixado no constraints.txt")


def test_dateutil_travado_a_partir_da_5():
    dado = yaml.safe_load((ROOT / ".github/dependabot.yml").read_text(encoding="utf-8"))
    travas = [t for t in travas_do_pip(dado) if t.get("dependency-name") == "python-dateutil"]
    assert travas == [{"dependency-name": "python-dateutil", "versions": [">=5.0.0"]}]


PIP = {"package-ecosystem": "pip", "directory": "/"}


TORTOS = (
    None, [], "texto", 1, True, {}, {"updates": None}, {"updates": [None]}, {"updates": ["pip"]}, {"updates": [PIP, None]}, {"updates": []}, {"updates": [PIP, PIP]},
    {"updates": [{**PIP, "ignore": None}]}, {"updates": [{**PIP, "ignore": [None]}]},
    {"updates": [{**PIP, "ignore": ["python-dateutil"]}]},
)


def test_entrada_torta_reprova_por_assercao():
    for dado in TORTOS:
        with pytest.raises(AssertionError):
            travas_do_pip(dado)
    assert travas_do_pip({"updates": [dict(PIP)]}) == []


def test_dateutil_segue_travado_porque_o_botocore_exige():
    assert _fixado("python-dateutil") < Version("5.0.0")
    reqs = [Requirement(r) for r in requires("botocore") or []]
    achados = [r for r in reqs if r.name.lower() == "python-dateutil" and r.marker is None]
    assert len(achados) == 1, f"o botocore instalado não exige o python-dateutil uma vez: {achados}"
    req = achados[0]
    # O teto efetivo é o menor `<`; outro operador que recusa versão (`<=`, `!=`, `==`, `~=`) muda a primeira recusada.
    tetos = [Version(s.version) for s in req.specifier if s.operator == "<"]
    outros = [str(s) for s in req.specifier if s.operator not in ("<", ">=", ">")]
    assert tetos and min(tetos) == Version("5.0.0") and not outros, (
        f"Trava sem motivo: o teto do botocore instalado no python-dateutil não é mais 5.0.0 ({req}); a trava do python-dateutil "
        "no .github/dependabot.yml passa à primeira versão que ele recusa, ou sai se ele não recusar nenhuma (#3891)"
    )


# DEV-2026-1160: o lote de dependências Python do Dependabot (#5111 e #4244). O #5111 trazia 22 pacotes do grupo
# `python-runtime` e o #4244 o `cryptography` 51.0.1; os dois mexiam só no `constraints.txt` e foram absorvidos
# juntos. O teste trava o conjunto revisado: se um pin do lote voltar atrás, ele nomeia o pacote.
# DEV-2026-1167: o #5125 (grupo `python-runtime`) sobe o `http-ece` para 1.2.2 e o `idna` para 3.22.
# DEV-2026-1199: o botocore 1.45.0 (14/12) aceita o python-dateutil 4, que pede o `tzdata`; a resolução sem pin do
# `scripts/check_constraints.py` passou a incluí-lo, e o guard reprovava todo PR. O pin fica pronto para o dia em
# que o python-dateutil 4 entrar (#3891); enquanto ele seguir na 2.9, a imagem nem instala o `tzdata`.
# DEV-2026-1465: o signxml 5.6.1 (21/12) passou a pedir o `tsp-client>=1.3.0`; a resolução sem pin chega a ele e
# o guard reprovava todo PR. A imagem segue no signxml 5.4.0, que não pede o `tsp-client`: o pin fica pronto para
# o dia em que o signxml subir para a 5.6.
# DEV-2026-1471: a ronda de 21/12 junta o grupo `python-runtime` (#5573, 16 pacotes), o rapidfuzz 4 (#5574) e o
# qrcode 8 (#5575), os três no `constraints.txt`. O botocore 1.45 aceita o python-dateutil <5: a trava dele passa a 5.
LOTE_PYTHON = {
    "anthropic": "2.22.0",
    "asgiref": "3.14.0",
    "boto3": "1.45.3",
    "botocore": "1.45.3",
    "cryptography": "51.0.1",
    "django": "6.1.4",
    "django-import-export": "4.4.8",
    "django-otp": "1.8.1",
    "http-ece": "1.2.3",
    "httpcore2": "2.18.1",
    "httpx2": "2.18.1",
    "idna": "3.22",
    "inflection": "0.6.1",
    "jiter": "0.21.0",
    "lxml": "6.2.1",
    "multidict": "7.3.0",
    "opentelemetry-api": "1.46.2",
    "phonenumbers": "9.0.45",
    "platformdirs": "4.16.0",
    "psycopg": "3.3.10",
    "psycopg-binary": "3.3.10",
    "psycopg-pool": "3.3.4",
    "pyopenssl": "26.5.1",
    "pyyaml": "6.0.5",
    "qrcode": "8.3.1",
    "rapidfuzz": "4.0.1",
    "redis": "8.2.1",
    "s3transfer": "0.19.4",
    "sentry-sdk": "3.1.0",
    "signxml": "5.4.1",
    "stripe": "17.2.0",
    "tsp-client": "1.3.0",
    "txaio": "26.11.1",
    "tzdata": "2026.6",
    "urllib3": "2.8.1",
}


@pytest.mark.parametrize(("nome", "versao"), sorted(LOTE_PYTHON.items()))
def test_pin_do_lote_python_do_dependabot_esta_aplicado(nome, versao):
    assert _fixado(nome) == Version(versao), (
        f"{nome} está em {_fixado(nome)} no constraints.txt; o lote revisado do Dependabot (#5111, #4244, #5125 e #5573 a #5575) "
        f"fixa {versao}"
    )


# DEV-2026-1471: o `make install` repete a faixa das dependências do `pyproject.toml`, e o Dependabot só reescreve o
# `pyproject.toml`. No #5575 o pin do qrcode subiu para 8.3.1 e o Makefile seguiu pedindo `<8.0`: a instalação da CI
# deu ResolutionImpossible. A faixa repetida é a mesma nos dois, e o pin do `constraints.txt` cabe nela.
def _faixas_do_make_install() -> list[Requirement]:
    bloco = re.search(r"^install:.*?\n(.*?)\n\S", (ROOT / "Makefile").read_text(encoding="utf-8"), re.S | re.M)
    assert bloco, "o Makefile não tem o alvo install"
    return [Requirement(r) for r in re.findall(r'"([A-Za-z][^"]*[<>=][^"]*)"', bloco.group(1))]


def test_make_install_pede_a_faixa_do_pyproject_e_cabe_no_pin():
    projeto = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    declaradas = {canonicalize_name(r.name): r for r in map(Requirement, projeto["dependencies"])}
    for grupo in (projeto.get("optional-dependencies") or {}).values():
        for req in map(Requirement, grupo):
            declaradas.setdefault(canonicalize_name(req.name), req)
    pins = {}
    for linha in (ROOT / "constraints.txt").read_text(encoding="utf-8").splitlines():
        pacote, sep, versao = linha.strip().partition("==")
        if sep and not pacote.startswith("#"):
            pins[canonicalize_name(pacote.split("[")[0])] = versao.strip()
    faixas = _faixas_do_make_install()
    assert faixas, "o alvo install do Makefile não pede nenhuma faixa"
    divergentes, fora = {}, {}
    # Todo pacote que o make install pede está declarado no pyproject.toml: um nome torto no Makefile reprova aqui.
    sem_declaracao = sorted(r.name for r in faixas if canonicalize_name(r.name) not in declaradas)
    assert not sem_declaracao, f"o make install pede pacote que o pyproject.toml não declara: {sem_declaracao}"
    for req in faixas:
        nome = canonicalize_name(req.name)
        if declaradas[nome].specifier != req.specifier:
            divergentes[req.name] = f"Makefile {req.specifier}, pyproject.toml {declaradas[nome].specifier}"
        if nome in pins and not req.specifier.contains(pins[nome]):
            fora[req.name] = f"Makefile {req.specifier}, constraints.txt {pins[nome]}"
    assert not divergentes, f"o make install pede outra faixa que o pyproject.toml: {divergentes}"
    assert not fora, f"o pin do constraints.txt não cabe na faixa do make install: {fora}"


# DEV-2026-1522: nenhuma fixture local leva o nome de uma fixture do pytest-playwright fora do teste de navegador.
# A partir da 0.10, o plugin parametriza o `browser_name` (escopo de sessão) em todo teste que pede uma fixture chamada
# `page`, `context`, `new_context`, `browser` ou `browser_type`, mesmo local: o pytest reagrupa e desfaz a ordem do
# pytest-django (os `django_db(transaction=True)` por último). Só `shopman/shop/tests/e2e/` pode usar esses nomes.
RESERVADOS = {"page", "context", "new_context", "browser", "browser_type"}
LIVRE = "shopman/shop/tests/e2e/"


IGNORADOS = {".git", ".venv", "venv", "node_modules", ".claude", "__pycache__", ".nuxt", ".output", "dist"}


def _arquivos_py() -> list[str]:
    """Todo `.py` da árvore, sem depender do `.git` (o revisor roda numa cópia sem ele)."""
    achados = []
    for pasta, subpastas, arquivos in os.walk(ROOT):
        subpastas[:] = [d for d in subpastas if d not in IGNORADOS]
        achados += [(Path(pasta) / a).relative_to(ROOT).as_posix() for a in arquivos if a.endswith(".py")]
    return sorted(achados)


def _constantes_de_modulo(arvore: ast.Module) -> dict[str, str]:
    """`NOME = "texto"` no topo do arquivo."""
    return {
        alvo.id: no.value.value
        for no in arvore.body
        if isinstance(no, ast.Assign) and isinstance(no.value, ast.Constant) and isinstance(no.value.value, str)
        for alvo in no.targets
        if isinstance(alvo, ast.Name)
    }


def _eh_fixture(decorador: ast.expr) -> bool:
    alvo = decorador.func if isinstance(decorador, ast.Call) else decorador
    return isinstance(alvo, ast.Attribute | ast.Name) and getattr(alvo, "attr", getattr(alvo, "id", "")) == "fixture"


def _nome_da_fixture(funcao: ast.FunctionDef | ast.AsyncFunctionDef, decorador: ast.expr, constantes: dict) -> str:
    if isinstance(decorador, ast.Call):
        for kw in decorador.keywords:
            if kw.arg == "name" and isinstance(kw.value, ast.Constant):
                return str(kw.value.value)
            if kw.arg == "name" and isinstance(kw.value, ast.Name) and kw.value.id in constantes:
                return constantes[kw.value.id]
    return funcao.name


def fixtures_com_nome_reservado(fonte: str) -> list[str]:
    arvore = ast.parse(fonte)
    constantes = _constantes_de_modulo(arvore)
    achados = []
    for no in ast.walk(arvore):
        if isinstance(no, ast.FunctionDef | ast.AsyncFunctionDef):
            for dec in no.decorator_list:
                nome = _nome_da_fixture(no, dec, constantes)
                if _eh_fixture(dec) and nome in RESERVADOS:
                    achados.append(f"{nome} (linha {no.lineno})")
    return achados


def test_nenhuma_fixture_local_leva_nome_de_fixture_do_playwright():
    culpados = {}
    for caminho in _arquivos_py():
        if caminho.startswith(LIVRE):
            continue
        try:
            achados = fixtures_com_nome_reservado((ROOT / caminho).read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError, OSError):
            continue
        if achados:
            culpados[caminho] = achados
    assert not culpados, (
        f"fixture local com nome reservado do pytest-playwright {sorted(RESERVADOS)} fora de {LIVRE}: {culpados}. "
        "Renomeie (por exemplo `cenario`): o plugin parametriza por navegador todo teste que a pede."
    )


def test_o_detector_pega_fixture_reservada_por_decorador_ou_por_nome():
    fonte = (
        "import pytest\n"
        "@pytest.fixture\ndef context(): ...\n"
        '@pytest.fixture(name="page")\ndef monta(): ...\n'
        "@pytest.fixture(scope='session')\ndef cenario(): ...\n"
        "def page(): ...\n"
    )
    assert fixtures_com_nome_reservado(fonte) == ["context (linha 3)", "page (linha 5)"]


def test_o_detector_resolve_name_por_constante_de_modulo():
    fonte = 'import pytest\nNOME = "context"\n@pytest.fixture(name=NOME)\ndef monta(): ...\n'
    assert fixtures_com_nome_reservado(fonte) == ["context (linha 4)"]


def test_a_varredura_nao_depende_do_git():
    arquivos = _arquivos_py()
    assert "shopman/shop/tests/test_courier_cancel_recovery.py" in arquivos
    assert not [a for a in arquivos if a.startswith((".claude/", ".venv/", "node_modules/"))]
