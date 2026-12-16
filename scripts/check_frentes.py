#!/usr/bin/env python3
"""Travas do esquema Chefe, Revisor e Executor (DEV-2026-165, passo I2).

Spec: `docs/plans/ESQUEMA-CHEFE-REVISOR-EXECUTOR.md`. Reprova, uma linha por violação, código 1:
frente fora do formato da §3.1 (`docs/frentes/DEV-AAAA-NNN.md`, cabeçalho JSON entre linhas
`---`, `id` igual ao nome e no ledger, `tipo`, `estado`, `tarefas`); **T1**, duas frentes ABERTA com
`pode_tocar` sobreposto (`em_comum`); **T7**, `CHEFE.md` acima de 80 linhas ou com seção `##` fora das quatro;
**T8**, `CLAUDE.md` acima de `TETO_CLAUDE_MD`; e arquivo novo em `ROUNDS/` ou `ORDERS/`.

O `TETO_CLAUDE_MD` só desce: baixá-lo é edição consciente num PR, depois de o `CLAUDE.md`
encolher; subi-lo é o que a T8 proíbe. A T2 (PR de código cita frente ABERTA e tarefa) mora no
gate de corpo do PR, `check_commitments.py`, e lê as frentes por `carregar_frentes`.

    python3 scripts/check_frentes.py            # todas as travas
    python3 scripts/check_frentes.py --estado   # só a T7
    python3 scripts/check_frentes.py --painel   # make estado
"""
from __future__ import annotations

import argparse
import ast
import json
import posixpath
import re
import subprocess
import sys
from dataclasses import dataclass
from itertools import combinations, product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # `em_comum` importa o casador da T3

ROOT = Path(__file__).resolve().parents[1]
FRENTES_DIR = Path("docs/frentes")
LEDGER_DIR = Path("docs/coordination/commitments")
CHEFE = Path("docs/coordination/CHEFE.md")
CLAUDE_MD = Path("CLAUDE.md")
TIPOS = ("frente", "reparo", "remocao")
ESTADOS = ("RASCUNHO", "PRONTA", "ABERTA", "NO_AR", "FECHADA", "CANCELADA")
CAMPOS_TAREFA = ("n", "papel", "modelo", "pode_tocar")
SECOES_CHEFE = ("Fila", "Abertas", "Esperando o dono", "Passagem")
TETO_CHEFE = 80
TETO_CLAUDE_MD = 235  # linhas do CLAUDE.md quando a T8 nasceu (03/12/2026); só desce
# Arquivo encerrado em 03/12/2026: o registro vivo passou a ser a frente e o ledger. A
# contagem de arquivos (fora o README.md do topo) fica congelada; apagar pode, somar não.
ARQUIVO_ENCERRADO = {Path("docs/coordination/ROUNDS"): 160, Path("docs/coordination/ORDERS"): 5}
# A lei que a ficha pode citar no campo `"constituicao"` (DEV-2026-172): nome na citação -> arquivo.
DOCUMENTOS_DA_LEI = {"constitution.md": Path("docs/constitution.md"),
                     "principios-omotenashi-kaizen.md": Path("docs/reference/principios-omotenashi-kaizen.md")}
ESTADOS_SEM_CONSTITUICAO = ("FECHADA", "CANCELADA")
# Trilho rápido pré-go-live (DEV-2026-308): a ficha com `"trilho": "rapido"` entra no mesmo PR do teste de aceite
# e do código, já FECHADA; a prova é o vermelho-verde da CI (`prova_vermelho_verde.py`). Vale só sem a tag
# `go-live-v1`: com ela, `trilho_rapido_vigente` dá False em toda trava e o rito estrito volta sozinho.
TRILHOS = ("rito", "rapido")
GO_LIVE_TAG = "go-live-v1"
# Aceite que a CI sabe provar vermelho-verde: pytest (`test_*.py`) ou vitest de uma superfície
# (`surfaces/<app>/…/*.test.ts`), onde mora metade dos consertos (operator-kit e os apps Nuxt).
ACEITE_VITEST = re.compile(r"\Asurfaces/[\w.-]+/(?:[\w.-]+/)*[\w.-]+\.test\.ts\Z")


def aceite_provavel(caminho: str) -> bool:
    """O aceite que a prova vermelho-verde roda: `test_*.py` (pytest) ou `surfaces/<app>/…/*.test.ts` (vitest)."""
    nome = caminho.rpartition("/")[2]
    return (nome.endswith(".py") and nome.startswith("test_")) or bool(ACEITE_VITEST.match(caminho))
ID_RE = re.compile(r"^DEV-\d{4}-\d{3,}$")
SECAO_RE = re.compile(r"^## (.*)$", re.MULTILINE)
LINHA_PR_RE = re.compile(r"^\s*((?:Compromisso|Tarefa):.*?)\s*$", re.MULTILINE | re.IGNORECASE)
CURINGA_RE = re.compile(r"[*?]")  # os curingas do casador da T3
FICHA_REAL_RE = re.compile(r"DEV-\d{4}-\d{3,}\.md")
# DEV-2026-289 (#4378): teste que lê ficha real sem forçar o "estado" quebra o main quando a frente fecha.
# Arquivo de teste -> ocorrências toleradas, medidas em 09/12/2026; a dívida só desce.
FICHA_REAL_DIVIDA: dict[str, int] = {"scripts/tests/test_constituicao_no_revisor.py": 2, "scripts/tests/test_esteira.py": 1,
                                     "scripts/tests/test_revisor_validar_cedo.py": 1}


@dataclass(frozen=True)
class Frente:
    id: str
    tipo: str
    estado: str
    tarefas: tuple[dict, ...] = ()
    aceite: tuple[str, ...] = ()
    trilho: str = "rito"

    def tem_tarefa(self, n: int) -> bool:
        return any(tarefa.get("n") == n for tarefa in self.tarefas)


def trilho_rapido_vigente(root: Path = ROOT, run=subprocess.run) -> bool:
    """O trilho rápido vale enquanto a tag `go-live-v1` não existe, nem no checkout nem no `origin` (um clone sem tags
    não a vê só pelo local). Git que falha conta como tag presente: na dúvida, o rito estrito. Sem `origin`
    (repositório de teste), vale o local."""
    def git(*args: str):
        return run(["git", *args], cwd=root, capture_output=True, text=True, timeout=60)

    try:
        local = git("tag", "--list", GO_LIVE_TAG)
        if local.returncode or GO_LIVE_TAG in local.stdout.split():
            return False
        if git("remote", "get-url", "origin").returncode:
            return True
        remoto = git("ls-remote", "--tags", "origin", f"refs/tags/{GO_LIVE_TAG}")
    except (OSError, subprocess.SubprocessError):
        return False
    return remoto.returncode == 0 and not remoto.stdout.strip()


def _erros_trilho_rapido(dado: dict, aceite: tuple[str, ...], onde: str) -> list[str]:
    """A forma da ficha do trilho rápido: um reparo, uma tarefa só de execução, aceite pytest ou vitest no escopo."""
    from check_commitments import matches_scope  # no topo, o import seria circular

    erros = []
    tarefas = dado.get("tarefas") if isinstance(dado.get("tarefas"), list) else []
    if dado.get("tipo") != "reparo":
        erros.append(f"{onde}: trilho rápido só em 'tipo' reparo")
    if len(tarefas) != 1 or not isinstance(tarefas[0], dict) or tarefas[0].get("papel") != "execucao":
        erros.append(f"{onde}: trilho rápido tem uma tarefa só, de papel execucao (aceite e código no mesmo PR)")
    if not aceite or not all(aceite_provavel(c) for c in aceite):
        erros.append(f"{onde}: trilho rápido pede 'aceite' de test_*.py (pytest) ou surfaces/<app>/…/*.test.ts (vitest):"
                     " a CI prova vermelho-verde por eles")
    elif tarefas and isinstance(tarefas[0], dict) and isinstance(tarefas[0].get("pode_tocar"), list):
        erros += [f"{onde}: o aceite {c} fora do pode_tocar da tarefa" for c in aceite
                  if not matches_scope(c, tarefas[0]["pode_tocar"])]
    return erros


def normalizar_caminho(caminho: str) -> str:
    """O caminho como o git o escreve (`./a//b.py` vira `a/b.py`): um lugar só, para o gate e o brief."""
    return posixpath.normpath(caminho)


def caminho_pendente(final: str) -> str:
    """Onde o aceite espera a entrega: `pendente_<nome>` ao lado do final; entregar é `git mv`."""
    pasta, _, nome = final.rpartition("/")
    return f"{pasta}/pendente_{nome}" if pasta else f"pendente_{nome}"


def aceite_da_ficha(dado: dict) -> tuple[str, ...]:
    """O `aceite` da ficha, normalizado; ValueError se não é lista de caminhos (um lugar só)."""
    aceite = dado.get("aceite", [])
    if not isinstance(aceite, list) or not all(isinstance(c, str) for c in aceite):
        raise ValueError("'aceite' tem de ser lista de caminhos")
    caminhos = tuple(normalizar_caminho(c) for c in aceite)
    if any(c in (".", "..") or c.startswith(("/", "../")) for c in caminhos):  # `""` vira `.`: não é arquivo
        raise ValueError("'aceite' tem de ser lista de caminhos")
    return caminhos


def cabecalho(texto: str) -> dict:
    """O objeto JSON entre a primeira linha `---` e a seguinte; ValueError se não houver."""
    linhas = texto.splitlines()
    if not linhas or linhas[0].strip() != "---":
        raise ValueError("não abre com uma linha '---'")
    fim = next((i for i in range(1, len(linhas)) if linhas[i].strip() == "---"), None)
    if fim is None:
        raise ValueError("cabeçalho sem a linha '---' que o fecha")
    try:
        dado = json.loads("\n".join(linhas[1:fim]))
    except json.JSONDecodeError as exc:
        raise ValueError(f"cabeçalho não é JSON ({exc.msg}, linha {exc.lineno + 1})") from exc
    if not isinstance(dado, dict):
        raise ValueError("cabeçalho não é um objeto JSON")
    return dado


def _erros_tarefas(tarefas: object, onde: str) -> list[str]:
    if not isinstance(tarefas, list) or not tarefas:
        return [f"{onde}: 'tarefas' tem de ser uma lista com ao menos uma tarefa"]
    erros: list[str] = []
    vistos: set[int] = set()
    for i, tarefa in enumerate(tarefas, 1):
        faltam = [c for c in CAMPOS_TAREFA if c not in tarefa] if isinstance(tarefa, dict) else ["os campos"]
        if faltam:
            erros.append(f"{onde}: a tarefa {i} não tem {', '.join(faltam)}")
            continue
        n, tocar = tarefa["n"], tarefa["pode_tocar"]
        if not isinstance(n, int) or isinstance(n, bool) or n < 1 or n in vistos:
            erros.append(f"{onde}: a tarefa {i} tem 'n' repetido ou que não é inteiro positivo")
        vistos.add(n if isinstance(n, int) else -1)
        if not isinstance(tocar, list) or not tocar or not all(isinstance(c, str) for c in tocar):
            erros.append(f"{onde}: a tarefa {i} tem 'pode_tocar' que não é lista de caminhos")
    return erros


def ler_frente(path: Path, root: Path = ROOT) -> tuple[Frente | None, list[str]]:
    onde = f"{FRENTES_DIR}/{path.name}"
    try:
        dado = cabecalho(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, [f"{onde}: {exc}"]
    erros: list[str] = []
    ident, tipo, estado = dado.get("id"), dado.get("tipo"), dado.get("estado")
    if ident != path.stem:
        erros.append(f"{onde}: 'id' {ident!r} diferente do nome do arquivo")
    elif not (root / LEDGER_DIR / f"{ident}.json").exists():
        erros.append(f"{onde}: {ident} não existe no ledger ({LEDGER_DIR}); registre com make intake")
    if tipo not in TIPOS:
        erros.append(f"{onde}: 'tipo' {tipo!r} fora de {', '.join(TIPOS)}")
    if estado not in ESTADOS:
        erros.append(f"{onde}: 'estado' {estado!r} fora de {', '.join(ESTADOS)}")
    erros += _erros_tarefas(dado.get("tarefas"), onde)
    try:
        aceite = aceite_da_ficha(dado)
    except ValueError as exc:
        aceite = ()
        erros.append(f"{onde}: {exc}")
    trilho = dado.get("trilho", "rito")
    if trilho not in TRILHOS:
        erros.append(f"{onde}: 'trilho' {trilho!r} fora de {', '.join(TRILHOS)}")
    elif trilho == "rapido" and not erros:
        erros += _erros_trilho_rapido(dado, aceite, onde)
    return (None, erros) if erros else (Frente(ident, tipo, estado, tuple(dado["tarefas"]), aceite, trilho), [])


def carregar_frentes(root: Path = ROOT) -> tuple[list[Frente], list[str]]:
    pasta = root / FRENTES_DIR
    frentes: list[Frente] = []
    erros: list[str] = []
    for path in sorted(pasta.iterdir()) if pasta.is_dir() else []:
        if path.name == "README.md" or path.name.startswith("."):
            continue
        if path.suffix != ".md" or not ID_RE.match(path.stem):
            erros.append(f"{FRENTES_DIR}/{path.name}: aqui só entra DEV-AAAA-NNN.md (e o README.md)")
            continue
        frente, erros_frente = ler_frente(path, root)
        erros += erros_frente
        frentes += [frente] if frente else []
    return frentes, erros


def contar(frentes: list[Frente], tipo: str, estado: str = "ABERTA") -> list[str]:
    return [f.id for f in frentes if f.tipo == tipo and f.estado == estado]


def prefixo_literal(padrao: str) -> str:
    """A parte do padrão do `pode_tocar` antes do primeiro curinga (o padrão inteiro, se não tem)."""
    return CURINGA_RE.split(padrao, maxsplit=1)[0]


def arquivos_versionados(root: Path = ROOT) -> tuple[str, ...]:
    """Os arquivos que o git rastreia em `root`; vazio fora de um repositório."""
    try:
        proc = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return ()
    return tuple(c for c in proc.stdout.split("\0") if c) if proc.returncode == 0 else ()


def em_comum(a: list[str], b: list[str], arquivos: tuple[str, ...] = ()) -> str | None:
    """O que dois `pode_tocar` dividem, ou ``None``. Sobrepõem quando o prefixo literal de um padrão
    é prefixo do de outro: pega o arquivo que ainda não existe, e todo arquivo que casa os dois
    passa por aí. O exemplo é um arquivo versionado que casa os dois; sem ele, o prefixo comum."""
    from check_commitments import matches_scope  # o casador da T3; no topo, o import seria circular

    pares = [sorted(par, key=len) for par in product(map(prefixo_literal, a), map(prefixo_literal, b))
             if par[0].startswith(par[1]) or par[1].startswith(par[0])]
    if not pares:
        return None
    maiores = tuple(maior for _, maior in pares)  # o arquivo que casa os dois começa por um destes
    arquivo = next((c for c in arquivos if c.startswith(maiores) and matches_scope(c, a) and matches_scope(c, b)), None)
    return f"o arquivo {arquivo}" if arquivo else f"o prefixo '{max((comum for comum, _ in pares), key=len)}'"


def checar_sobreposicao(frentes: list[Frente], arquivos: tuple[str, ...] = ()) -> list[str]:
    """T1: frentes ABERTA não dividem arquivo; tarefas de duas delas têm `pode_tocar` disjuntos."""
    abertas = [f for f in frentes if f.estado == "ABERTA"]
    return [
        f"T1: {a.id} (tarefa {ta['n']}) e {b.id} (tarefa {tb['n']}) estão ABERTA e dividem {comum}; "
        "uma espera a outra fechar"
        for a, b in combinations(abertas, 2)
        for ta, tb in product(a.tarefas, b.tarefas)
        if (comum := em_comum(ta["pode_tocar"], tb["pode_tocar"], arquivos))
    ]


def checar_chefe(root: Path = ROOT) -> list[str]:
    """T7: o estado do Chefe cabe numa tela e tem só as quatro seções, nesta ordem."""
    if not (root / CHEFE).exists():
        return [f"T7: {CHEFE} não existe"]
    texto = (root / CHEFE).read_text(encoding="utf-8")
    erros = []
    if (linhas := len(texto.splitlines())) > TETO_CHEFE:
        erros.append(f"T7: {CHEFE} tem {linhas} linhas, o teto é {TETO_CHEFE}")
    if (secoes := tuple(t.strip() for t in SECAO_RE.findall(texto))) != SECOES_CHEFE:
        erros.append(f"T7: {CHEFE} tem as seções {list(secoes)}; são exatamente {list(SECOES_CHEFE)}, nessa ordem")
    return erros


def checar_claude_md(root: Path = ROOT) -> list[str]:
    """T8: o CLAUDE.md não cresce."""
    path = root / CLAUDE_MD
    linhas = len(path.read_text(encoding="utf-8").splitlines()) if path.exists() else 0
    if linhas <= TETO_CLAUDE_MD:
        return []
    return [f"T8: {CLAUDE_MD} tem {linhas} linhas, o teto é {TETO_CLAUDE_MD}; regra nova vira trava, não linha"]


def checar_arquivo_encerrado(root: Path = ROOT) -> list[str]:
    erros = []
    for pasta, teto in ARQUIVO_ENCERRADO.items():
        base = root / pasta
        arquivos = base.rglob("*") if base.is_dir() else []
        total = sum(1 for p in arquivos if p.is_file() and p != base / "README.md" and not p.name.startswith("."))
        if total > teto:
            erros.append(f"{pasta}/ é arquivo encerrado ({teto} arquivos, agora {total}); "
                         "o registro vivo é a frente (docs/frentes/) e o ledger")
    return erros


def checar_entrega(frentes: list[Frente], root: Path = ROOT) -> list[str]:
    """T5: frente FECHADA tem o caminho final de cada aceite e nenhum pendente sobrando."""
    erros = []
    for frente in frentes:
        for final in frente.aceite if frente.estado == "FECHADA" else ():
            if not (root / final).is_file():
                erros.append(f"T5: frente {frente.id} FECHADA sem o aceite final {final}")
            if (root / caminho_pendente(final)).exists() or (root / caminho_pendente(final)).is_symlink():
                erros.append(f"T5: frente {frente.id} FECHADA com o pendente {caminho_pendente(final)} sobrando")
    return erros


def citacao_da_lei(item: object) -> tuple[Path, str] | None:
    """`constitution.md#<âncora>` (ou a dos princípios) vira (arquivo, âncora); outra coisa, ``None``."""
    nome, cerquilha, ancora = item.partition("#") if isinstance(item, str) else ("", "", "")
    return (DOCUMENTOS_DA_LEI[nome], ancora) if nome in DOCUMENTOS_DA_LEI and cerquilha and ancora else None


def motivo_valido(motivo: object) -> bool:
    """O motivo de `{"nenhuma": ...}`: uma linha só, de 1 a 200 caracteres (sem as pontas), com ao menos uma letra."""
    return (isinstance(motivo, str) and motivo.splitlines() == [motivo] and 1 <= len(motivo.strip()) <= 200
            and re.search(r"[^\W\d_]", motivo) is not None)


def _erros_constituicao(campo: object, root: Path) -> list[str]:
    """O que falta no campo tipado `"constituicao"`: `{"nenhuma": "<motivo>"}` ou lista de citações."""
    if isinstance(campo, dict):
        motivo = campo.get("nenhuma")
        if list(campo) == ["nenhuma"] and motivo_valido(motivo):
            return []
        return ['o campo "constituicao" em objeto é só {"nenhuma": "<motivo de uma linha, até 200 caracteres, com ao menos uma letra>"}']
    if not isinstance(campo, list) or not campo:
        return ['falta o campo "constituicao": lista de citações da lei ou {"nenhuma": "<motivo>"}']
    from check_semantic_docs import markdown_anchors  # no topo, o import seria cedo demais para o `sys.path`

    erros: list[str] = []
    for i, item in enumerate(campo):
        alvo = citacao_da_lei(item)
        if alvo is None:
            erros.append(f"a citação {item!r} não é constitution.md#<âncora> nem principios-omotenashi-kaizen.md#<âncora>")
        elif not (root / alvo[0]).is_file() or alvo[1] not in markdown_anchors(root / alvo[0]):
            erros.append(f"a citação {item} aponta âncora que não existe em {alvo[0]}")
        elif item in campo[:i]:
            erros.append(f"a citação {item} está repetida")
    return erros


def checar_constituicao(root: Path = ROOT) -> list[str]:
    """DEV-2026-172: toda ficha que não está FECHADA nem CANCELADA cita a lei em campo tipado, nunca na prosa."""
    pasta = root / FRENTES_DIR
    erros: list[str] = []
    for path in sorted(pasta.glob("DEV-*.md")) if pasta.is_dir() else []:
        try:
            dado = cabecalho(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue  # a ficha ilegível já reprova em `carregar_frentes`
        if dado.get("estado") not in ESTADOS_SEM_CONSTITUICAO or dado.get("trilho") == "rapido":  # rápida nasce FECHADA
            erros += [f"Constituição: {FRENTES_DIR}/{path.name}: {e}" for e in _erros_constituicao(dado.get("constituicao"), root)]
    return erros


def corpo_da_ficha(texto: str) -> str:
    """O texto depois do cabeçalho (depois da segunda linha `---`); o texto inteiro se ele não fecha."""
    linhas = texto.splitlines()
    fim = next((i for i in range(1, len(linhas)) if linhas[i].strip() == "---"), None) if linhas[:1] == ["---"] else None
    return "\n".join(linhas[fim + 1:] if fim is not None else linhas)


def _inteiro(valor: object, minimo: int, maximo: int | None = None) -> bool:
    return isinstance(valor, int) and not isinstance(valor, bool) and minimo <= valor and (maximo is None or valor <= maximo)


def _erros_provas(provas: object) -> list[str]:
    """`"provas"`: lista não vazia de `{afirma, comando, saida}`; o `comando` (sem as pontas) não se repete."""
    if not isinstance(provas, list) or not provas:
        return ['"provas" é uma lista não vazia de {afirma, comando, saida}; sem provas se diz omitindo o campo']
    erros: list[str] = []
    comandos: set[str] = set()
    for i, prova in enumerate(provas, 1):
        if not isinstance(prova, dict) or set(prova) != {"afirma", "comando", "saida"}:
            erros.append(f'a prova {i} tem de ser exatamente {{"afirma", "comando", "saida"}}')
            continue
        comando = prova["comando"]
        if not motivo_valido(prova["afirma"]):
            erros.append(f"a prova {i} tem 'afirma' fora da regra: uma linha, de 1 a 200 caracteres, com ao menos uma letra")
        if not (isinstance(comando, str) and comando.splitlines() == [comando] and comando.strip()):
            erros.append(f"a prova {i} tem 'comando' que não é uma linha não vazia")
        elif comando.strip() in comandos:
            erros.append(f"a prova {i} repete o 'comando' de outra prova")
        else:
            comandos.add(comando.strip())
        if not _inteiro(prova["saida"], 0, 255):
            erros.append(f"a prova {i} tem 'saida' que não é inteiro de 0 a 255")
    return erros


def _dependencias(tarefa: object, ident: str) -> tuple[list[tuple[str, int]], list[str]]:
    """As arestas válidas `(frente, tarefa)` do `depende_de` da tarefa e o que está fora do formato."""
    if not isinstance(tarefa, dict) or "depende_de" not in tarefa:
        return [], []
    lista = tarefa["depende_de"]
    if not isinstance(lista, list) or not lista:
        return [], ['"depende_de" é uma lista não vazia de {"tarefa": n} ou {"frente": "DEV-AAAA-NNN", "tarefa": n}']
    arestas: list[tuple[str, int]] = []
    erros: list[str] = []
    for item in lista:
        formato = isinstance(item, dict) and set(item) in ({"tarefa"}, {"frente", "tarefa"}) and _inteiro(item["tarefa"], 1)
        if formato and "frente" in item:
            formato = isinstance(item["frente"], str) and re.fullmatch(r"DEV-[0-9]{4}-[0-9]{3,}", item["frente"]) is not None
        if formato:
            arestas.append((item.get("frente", ident), item["tarefa"]))
        else:
            erros.append(f"o item {item!r} de 'depende_de' não é uma tarefa nem uma frente com tarefa")
    return arestas, erros


def _ciclos(grafo: dict[tuple[str, int], list[tuple[str, int]]]) -> list[list[tuple[str, int]]]:
    """Um ciclo por volta achada, por busca em profundidade."""
    achados: list[list[tuple[str, int]]] = []
    estado: dict[tuple[str, int], int] = {}  # 1 na pilha, 2 pronto

    def visitar(no: tuple[str, int], pilha: list[tuple[str, int]]) -> None:
        estado[no] = 1
        for vizinho in grafo.get(no, []):
            if estado.get(vizinho) == 1:
                achados.append(pilha[pilha.index(vizinho):])
            elif vizinho not in estado:
                visitar(vizinho, [*pilha, vizinho])
        estado[no] = 2

    for no in sorted(grafo):
        if no not in estado:
            visitar(no, [no])
    return achados


def _tem_contrato(texto: str) -> bool:
    corpo = re.sub(r"^```.*?^```[^\n]*$|<!--.*?-->", "", corpo_da_ficha(texto), flags=re.MULTILINE | re.DOTALL)
    for achada in re.finditer(r"^## Contrato[ \t]*$", corpo, re.MULTILINE):
        proxima = SECAO_RE.search(corpo, achada.end())
        if corpo[achada.end(): proxima.start() if proxima else len(corpo)].strip():
            return True
    return False


def checar_ficha(root: Path = ROOT) -> list[str]:
    """DEV-2026-185 t2: `provas`, `depende_de` e a seção `## Contrato`; todo erro leva o prefixo da ficha."""
    pasta = root / FRENTES_DIR
    fichas: dict[str, tuple[dict, str]] = {}
    for path in sorted(pasta.glob("DEV-*.md")) if pasta.is_dir() else []:
        try:
            texto = path.read_text(encoding="utf-8")
            fichas[path.stem] = (cabecalho(texto), texto)
        except (OSError, ValueError):
            continue  # a ficha ilegível já reprova em `carregar_frentes`
    erros: list[str] = []
    grafo: dict[tuple[str, int], list[tuple[str, int]]] = {}

    def numeros(ident: str) -> set[int]:
        tarefas = fichas[ident][0].get("tarefas")
        return {t["n"] for t in tarefas if isinstance(t, dict) and _inteiro(t.get("n"), 1)} if isinstance(tarefas, list) else set()

    for ident, (dado, texto) in fichas.items():
        def erro(msg: str, ident: str = ident) -> None:
            erros.append(f"Ficha: {FRENTES_DIR}/{ident}.md: {msg}")

        for msg in _erros_provas(dado["provas"]) if "provas" in dado else []:
            erro(msg)
        if dado.get("tipo") in ("frente", "reparo") and dado.get("estado") in ("PRONTA", "ABERTA") and not _tem_contrato(texto):
            erro("falta a seção '## Contrato' com ao menos uma linha de conteúdo")
        for tarefa in dado["tarefas"] if isinstance(dado.get("tarefas"), list) else []:
            arestas, formato = _dependencias(tarefa, ident)
            for msg in formato:
                erro(msg)
            n = tarefa.get("n") if isinstance(tarefa, dict) else None
            for frente, alvo in arestas:
                if (frente, alvo) == (ident, n):
                    erro(f"a tarefa {n} depende de si mesma")
                elif frente not in fichas:
                    erro(f"a tarefa {n} depende da frente {frente}, que não tem arquivo em {FRENTES_DIR}/")
                elif alvo not in numeros(frente):
                    erro(f"a tarefa {n} depende da tarefa {alvo} de {frente}, que não existe")
                elif _inteiro(n, 1):
                    grafo.setdefault((ident, n), []).append((frente, alvo))
    return erros + [f"Ficha: {FRENTES_DIR}/{ciclo[0][0]}.md: ciclo de 'depende_de': "
                    + " -> ".join(f"{f} t{n}" for f, n in [*ciclo, ciclo[0]]) for ciclo in _ciclos(grafo)]


def _forca_estado(escopo: ast.AST) -> bool:
    return any(isinstance(n, ast.Dict) and any(isinstance(k, ast.Constant) and k.value == "estado" for k in n.keys)
               for n in ast.walk(escopo))


def _ocorrencias(root: Path) -> list[tuple[str, int, str]]:
    """(arquivo, linha, ficha) de cada texto de `scripts/tests` que nomeia uma ficha real e não força o `"estado"`."""
    fichas = {p.name for p in (root / FRENTES_DIR).glob("DEV-*.md") if p.is_file()}
    achadas: list[tuple[str, int, str]] = []
    for path in sorted((root / "scripts/tests").rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        try:
            arvore = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, ValueError, OSError):
            continue  # a coleta do pytest já reprova o que não é Python
        pulados = {id(n.body[0].value) for n in ast.walk(arvore) if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                   and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant) and isinstance(n.body[0].value.value, str)}
        if not any(isinstance(n, ast.Name) and n.id == "EXERCISES" and isinstance(n.ctx, ast.Load) for n in ast.walk(arvore)):
            for no in arvore.body:  # EXERCISES declara o que o teste lê, não lê
                alvos = no.targets if isinstance(no, ast.Assign) else [no.target] if isinstance(no, ast.AnnAssign) else []
                if any(isinstance(a, ast.Name) and a.id == "EXERCISES" for a in alvos):
                    pulados |= {id(n) for n in ast.walk(no)}
        funcoes = (ast.FunctionDef, ast.AsyncFunctionDef)
        de_modulo = {n.name: n for n in arvore.body if isinstance(n, funcoes)}
        forcam = {nome for nome, n in de_modulo.items() if _forca_estado(n)}
        escopos = [n for n in arvore.body if isinstance(n, funcoes)]
        escopos += [m for c in arvore.body if isinstance(c, ast.ClassDef) for m in c.body if isinstance(m, funcoes)]
        isentos: set[int] = set()
        for escopo in escopos:
            if _forca_estado(escopo) or any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in forcam for n in ast.walk(escopo)):
                isentos |= {id(n) for n in ast.walk(escopo)}
        rel = path.relative_to(root).as_posix()
        for no in ast.walk(arvore):
            if isinstance(no, ast.Constant) and isinstance(no.value, str) and id(no) not in pulados and id(no) not in isentos:
                achadas += [(rel, no.lineno, nome) for nome in FICHA_REAL_RE.findall(no.value) if nome in fichas]
    return sorted(achadas, key=lambda a: a[:2])


def _texto(arq: str, linha: int, nome: str) -> str:
    return f'Ficha real: {arq}:{linha}: lê {nome}; force o "estado" na cópia ou use um id que não existe'


def fichas_reais(root: Path = ROOT) -> list[str]:
    """DEV-2026-289: uma linha por teste que lê ficha real de `docs/frentes/` sem forçar o `"estado"` na cópia."""
    return [_texto(*achada) for achada in _ocorrencias(root)]


def checar_ficha_real(root: Path = ROOT, divida: dict[str, int] | None = None) -> list[str]:
    """DEV-2026-289: acima da dívida, todas as ocorrências do arquivo; abaixo, pede para baixá-la; a dívida só desce."""
    divida = FICHA_REAL_DIVIDA if divida is None else divida
    por_arquivo: dict[str, list[str]] = {}
    for arq, linha, nome in _ocorrencias(root):
        por_arquivo.setdefault(arq, []).append(_texto(arq, linha, nome))
    erros: list[str] = []
    for arq in sorted(por_arquivo.keys() | divida.keys()):
        achadas, teto = por_arquivo.get(arq, []), divida.get(arq, 0)
        if len(achadas) > teto:
            erros += achadas
        elif len(achadas) < teto:
            erros.append(f"Ficha real: {arq}: a dívida é {teto} e há {len(achadas)}; baixe FICHA_REAL_DIVIDA a {len(achadas)}")
    return erros


def checar(root: Path = ROOT, *, so_estado: bool = False) -> list[str]:
    if so_estado:
        return checar_chefe(root)
    frentes, erros = carregar_frentes(root)
    return erros + checar_sobreposicao(frentes, arquivos_versionados(root)) + checar_entrega(frentes, root) + checar_constituicao(root) + checar_ficha(root) + checar_chefe(root) + checar_claude_md(root) + checar_arquivo_encerrado(root)


def prs_abertos(run=subprocess.run) -> list[str]:
    cmd = ["gh", "pr", "list", "--state", "open", "--limit", "100", "--json", "number,title,body"]
    try:
        proc = run(cmd, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return ["sem gh"]
    if proc.returncode != 0:
        return ["sem gh"]
    linhas = [
        f"#{pr['number']} {pr['title']}  [{' · '.join(LINHA_PR_RE.findall(pr.get('body') or '')) or 'sem Compromisso/Tarefa'}]"
        for pr in sorted(json.loads(proc.stdout or "[]"), key=lambda p: p["number"])
    ]
    return linhas or ["nenhum PR aberto"]


PRODUCAO_MARCA, PRODUCAO_LIMITE = "<!-- incident-status:", 1000  # a marca da ponte; o teto sobra (uma issue por tipo)
PRODUCAO_ESTADO = re.compile(r"\*\*(Aberto|Verde)\*\*")
PRODUCAO_SEVERIDADE = re.compile(r"^- Severidade: (\S+)", re.MULTILINE)


def producao(run=subprocess.run) -> list[str]:
    """make estado, Produção (#3960): issues `alerta` abertas, com o estado do comentário marcado da ponte."""
    cmd = ["gh", "issue", "list", "--label", "alerta", "--state", "open", "--limit", str(PRODUCAO_LIMITE)]
    cmd += ["--json", "number,title,comments"]
    try:
        proc = run(cmd, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        proc = None
    if proc is None or proc.returncode != 0:
        return ["sem gh"]
    linhas, criticas = [], 0
    for issue in sorted(json.loads(proc.stdout or "[]"), key=lambda i: i["number"]):
        corpos = [c.get("body") or "" for c in issue.get("comments") or []]
        status = next((corpo for corpo in corpos if corpo.startswith(PRODUCAO_MARCA)), "")
        estado = achado.group(1).lower() if (achado := PRODUCAO_ESTADO.search(status)) else "sem estado da ponte"
        severidade = achado.group(1) if (achado := PRODUCAO_SEVERIDADE.search(status)) else "-"
        criticas += estado == "aberto" and severidade == "crítico"
        linhas.append(f"#{issue['number']} {issue['title']}  [{estado} · {severidade}]")
    total = f"{len(linhas)}{'+' if len(linhas) >= PRODUCAO_LIMITE else ''}"
    return [f"{total} issue(s) `alerta` aberta(s), {criticas} com crítico aberto", *linhas]


def painel(root: Path = ROOT, run=subprocess.run) -> str:
    """make estado: o CHEFE.md e o que se deriva por comando."""
    path = root / CHEFE
    partes = [path.read_text(encoding="utf-8").rstrip() if path.exists() else f"({CHEFE} não existe)"]
    frentes, _ = carregar_frentes(root)
    partes.append("\n== Frentes por tipo e estado")
    for tipo in TIPOS:
        estados = [f"{e} {n}" for e in ESTADOS if (n := len(contar(frentes, tipo, e)))]
        partes.append(f"{tipo:8} abertas {len(contar(frentes, tipo))}  {' · '.join(estados) or 'nenhuma'}")
    partes += ["\n== Travas (check_frentes.py)", *(checar(root) or ["ok"])]
    partes += ["\n== Produção (issues `alerta` da ponte de incidentes, só leitura)", *producao(run)]
    partes += ["\n== PRs abertos", *prs_abertos(run)]
    return "\n".join(partes) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--estado", action="store_true", help="só a T7 (CHEFE.md)")
    parser.add_argument("--painel", action="store_true", help="imprime o estado do Chefe (make estado)")
    args = parser.parse_args(argv)
    if args.painel:
        print(painel(args.root), end="")
        return 0
    erros = checar(args.root, so_estado=args.estado)
    for erro in erros:
        print(erro, file=sys.stderr)
    if not erros:
        print("frentes: travas ok")
    return 1 if erros else 0


if __name__ == "__main__":
    sys.exit(main())
