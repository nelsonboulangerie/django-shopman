"""Aceite do reparo da lacuna da auditoria #4411 na ficha fechada DEV-2026-251.

A auditoria do PR #4399, na árvore 6c9b4c7c7dda, mediu uma lacuna: a varredura dos 11 módulos que a
ficha declarou ter lido aparece só como indício narrativo, com `<símbolo>`, sem lista de candidatos
nem prova executável. Um símbolo morto não enumerado podia permanecer sem chamador e as sete provas
da ficha continuavam passando.

O `origin/main` `b759b902d` mantém a remoção: os 18 nomes saíram e não há menção em `.py`. A ficha
fechada não é reescrita (#4991): a decisão mora nesta ficha do reparo e neste aceite, que recalcula o
domínio de topo dos dez módulos (o Marketing é a DEV-2026-252) e exige que todo candidato esteja
listado na ficha com o motivo.

Este arquivo falha por `AssertionError` no `main` de antes (a ficha do reparo e o aceite não existem)
e passa neste PR. Lê `docs/` e o código; não toca rede, banco nem browser.
"""

from __future__ import annotations

import ast
import json
import os
import re
from collections import Counter
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1108.md"
FICHA_AUDITADA = RAIZ / "docs/frentes/DEV-2026-251.md"
LEDGER = RAIZ / "docs/coordination/commitments/DEV-2026-1108.json"
ACEITE = "docs/tests/test_lacunas_4411.py"

SUBMODULOS = ("omotenashi", "admin", "management", "backup", "templatetags")
UNIVERSO = ("shopman", "config", "packages", "scripts", "surfaces")
IGNORADAS = {".git", "node_modules", "__pycache__", ".revisor", ".venv", ".output", ".nuxt"}

NOMES_REMOVIDOS = (
    "hex_to_oklch",
    "oklch_to_css",
    "oklch_to_raw",
    "generate_scale",
    "generate_neutral_scale",
    "LIGHT_STEPS",
    "DARK_STEPS",
    "STATUS_HUES",
    "STATUS_CHROMA",
    "_srgb_to_linear",
    "_linear_srgb_to_oklab",
    "_oklab_to_oklch",
    "_ACCEPTED_PAYMENT_STATUSES",
    "requires_choice",
    "LegacyCheck",
    "VIP_ORDER_THRESHOLD",
    "ALL_AUDIENCES",
    "_defaults_closed_date_admin_rows",
)


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _plano(texto: str) -> str:
    return " ".join(texto.split())


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _arquivos_do_dominio(raiz: Path = RAIZ) -> list[Path]:
    base = raiz / "shopman/shop"
    arquivos = list(base.glob("*.py"))
    for nome in SUBMODULOS:
        arquivos += list((base / nome).rglob("*.py"))
    return sorted(set(arquivos))


def _arquivos_do_universo(raiz: Path = RAIZ) -> list[Path]:
    bases = [raiz / nome for nome in UNIVERSO if (raiz / nome).is_dir()]
    if not bases:
        bases = [raiz]
    arquivos: list[Path] = []
    for base in bases:
        for pasta, pastas, nomes in os.walk(base):
            pastas[:] = [p for p in pastas if p not in IGNORADAS and not p.startswith(".output")]
            arquivos += [Path(pasta) / nome for nome in nomes if nome.endswith(".py")]
    return arquivos


def _mencoes(raiz: Path = RAIZ) -> Counter:
    contagem: Counter = Counter()
    for arquivo in _arquivos_do_universo(raiz):
        try:
            texto = arquivo.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        contagem.update(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", texto))
    return contagem


def _nomes_de_topo(arquivo: Path):
    arvore = ast.parse(arquivo.read_text(encoding="utf-8"))
    for no in arvore.body:
        if isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if no.decorator_list:  # o decorador registra o nome no framework, não é código morto
                continue
            yield no.name
        elif isinstance(no, ast.Assign):
            for alvo in no.targets:
                if isinstance(alvo, ast.Name):
                    yield alvo.id
        elif isinstance(no, ast.AnnAssign) and isinstance(no.target, ast.Name):
            yield no.target.id


def _candidatos(raiz: Path = RAIZ, dominio: list[Path] | None = None) -> set[str]:
    """Nomes de topo do domínio sem nenhuma menção em `.py` fora da própria definição."""
    contagem = _mencoes(raiz)
    alvos = dominio if dominio is not None else _arquivos_do_dominio(raiz)
    achados: set[str] = set()
    for arquivo in alvos:
        relativo = arquivo.relative_to(raiz).as_posix()
        for nome in _nomes_de_topo(arquivo):
            if nome.startswith("__"):
                continue
            if contagem[nome] <= 1:
                achados.add(f"{relativo}::{nome}")
    return achados


def _candidatos_documentados(texto: str) -> dict[str, str]:
    """Os itens da seção `## Candidatos fora do domínio`: `path::nome` -> a linha com o motivo."""
    assert "\n## Candidatos fora do domínio\n" in texto, "a ficha do reparo não tem a seção de candidatos"
    seção = texto.split("\n## Candidatos fora do domínio\n", 1)[1].split("\n## ", 1)[0]
    itens: dict[str, str] = {}
    for linha in seção.splitlines():
        achado = re.match(r"- `([^`]+::[A-Za-z_][A-Za-z0-9_]*)`", linha)
        if achado:
            itens[achado.group(1)] = linha
    return itens


def test_o_dominio_dos_dez_modulos_nao_tem_simbolo_morto_nao_enumerado():
    calculados = _candidatos(RAIZ)
    documentados = _candidatos_documentados(_texto(FICHA))
    nao_enumerados = calculados - set(documentados)
    assert not nao_enumerados, (
        "símbolo de topo sem chamador fora da lista da ficha: "
        + ", ".join(sorted(nao_enumerados))
        + ". Remova o símbolo ou liste-o em '## Candidatos fora do domínio' com o motivo."
    )
    ja_resolvidos = set(documentados) - calculados
    assert not ja_resolvidos, (
        "a ficha documenta candidato que já tem chamador: "
        + ", ".join(sorted(ja_resolvidos))
        + ". Tire a linha, como o próprio item manda."
    )
    for item, linha in documentados.items():
        caminho, _, nome = item.partition("::")
        assert (RAIZ / caminho).is_file(), f"a ficha documenta {item} e o arquivo não existe"
        assert nome in set(_nomes_de_topo(RAIZ / caminho)), f"a ficha documenta {item} e o nome não está lá"
        motivo = linha.split("`", 2)[-1].lstrip(": ").strip()
        assert len(motivo) >= 10 and re.search(r"[^\W\d_]", motivo), (
            f"o candidato {item} não diz por que fica"
        )


def test_o_varrimento_pega_um_simbolo_morto_de_verdade(tmp_path):
    pacote = tmp_path / "pacote"
    pacote.mkdir()
    (pacote / "mod.py").write_text(
        "def viva():\n"
        "    return 1\n"
        "\n"
        "def usa_viva():\n"
        "    return viva()\n"
        "\n"
        "def morta():\n"
        "    return 2\n"
        "\n"
        "@registra\n"
        "def registrada():\n"
        "    return 3\n",
        encoding="utf-8",
    )
    (pacote / "outro.py").write_text("from pacote.mod import usa_viva\n", encoding="utf-8")

    achados = _candidatos(tmp_path, [pacote / "mod.py"])

    assert "pacote/mod.py::morta" in achados, "o varrimento não pegou o símbolo sem menção nenhuma"
    assert "pacote/mod.py::usa_viva" not in achados, "o varrimento marcou um símbolo importado por outro arquivo"
    assert "pacote/mod.py::viva" not in achados, "o varrimento marcou um símbolo chamado no mesmo arquivo"
    assert "pacote/mod.py::registrada" not in achados, "o varrimento marcou um símbolo registrado por decorador"


def test_os_nomes_removidos_continuam_ausentes():
    padrao = re.compile(r"\b(?:" + "|".join(map(re.escape, NOMES_REMOVIDOS)) + r")\b")
    achados: list[str] = []
    for arquivo in _arquivos_do_universo(RAIZ):
        if padrao.search(arquivo.read_text(encoding="utf-8", errors="ignore")):
            achados.append(arquivo.relative_to(RAIZ).as_posix())
    for arquivo in sorted((RAIZ / "docs/architecture").glob("*.json")):
        if padrao.search(arquivo.read_text(encoding="utf-8", errors="ignore")):
            achados.append(arquivo.relative_to(RAIZ).as_posix())
    assert not achados, "nome removido voltou: " + ", ".join(achados)
    assert not re.search(r"\b_mix\b", _texto(RAIZ / "shopman/shop/colors.py")), "_mix voltou a colors.py"


def test_a_ficha_fechada_nao_e_reescrita():
    bruto = _texto(FICHA_AUDITADA)
    ficha = _cabecalho(bruto)
    assert ficha["id"] == "DEV-2026-251"
    assert ficha["estado"] == "FECHADA"
    assert len(ficha["provas"]) == 7, "a ficha fechada perdeu ou ganhou provas no reparo"
    plano = _plano(bruto)
    assert "indício" in plano, "o indício da varredura virou prova sem sê-lo"
    assert re.search(r"não promete.{0,120}símbolo morto", plano), (
        "a ficha fechada passou a prometer um domínio que não fechava"
    )


def test_a_ficha_do_reparo_entra_fechada_e_o_compromisso_feito():
    ficha = _cabecalho(_texto(FICHA))
    assert ficha["id"] == "DEV-2026-1108"
    assert ficha["tipo"] == "reparo"
    assert ficha["estado"] == "FECHADA"
    assert ficha["trilho"] == "rapido"
    assert ficha["aceite"] == [ACEITE]
    assert len(ficha["tarefas"]) == 1
    tarefa = ficha["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert ACEITE in tarefa["pode_tocar"]

    ledger = json.loads(_texto(LEDGER))
    assert ledger["id"] == "DEV-2026-1108"
    assert ledger["estado"] == "FEITO"
    assert ledger["prova"].startswith("PR #"), "o compromisso FEITO cita o PR da prova"
