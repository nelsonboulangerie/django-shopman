#!/usr/bin/env python3
"""`make brief frente=DEV-AAAA-NNN tarefa=N`: o brief do executor, gerado da frente.

Spec: `docs/plans/ESQUEMA-CHEFE-REVISOR-EXECUTOR.md` §3.3 (DEV-2026-165, passo I3). Imprime, nesta
ordem: a jornada, o "Pronto é", as notas da tarefa (bloco `### Tarefa <n>` dentro de
`## Notas por tarefa`), o `pode_tocar` e o `teto_linhas`, o(s) caminho(s) do aceite, as regras
do `.claude/agents/executor.md` e as convenções vivas. Nunca escrito à mão: o texto vem de
`docs/frentes/<id>.md`.
Frente ou tarefa inexistente: erro em stderr e código 2.
"""
from __future__ import annotations

import argparse
import functools
import itertools
import json
import re
import shlex
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_commitments import (  # noqa: E402
    aceite_alteravel,
    aceites_da_tarefa,
    citados_no_manifesto,
    matches_scope,
    registros_derivados,
)
from check_frentes import (  # noqa: E402
    ESTADOS_SEM_CONSTITUICAO,
    FRENTES_DIR,
    ROOT,
    Frente,
    aceite_da_ficha,
    cabecalho,
    caminho_pendente,
    citacao_da_lei,
    motivo_valido,
    trilho_rapido_vigente,
)
from check_semantic_docs import _heading_slug  # noqa: E402

TETO_PADRAO = 600
# As regras do executor moram no `.claude/agents/executor.md`, uma fonte só: o brief as lê dali (DEV-2026-223, #4034).
EXECUTOR = ROOT / ".claude/agents/executor.md"
# A frase do aceite muda conforme o caso (T5, passo I5); o resto é o corpo do executor.md.
ACEITE_PADRAO = "O teste de aceite não se altera: entregar é só `git mv` do aceite pendente para o nome final."
REPARO = "O teste de aceite é o defeito desta tarefa: pode alterá-lo, sem afrouxar o que ele prova."
RAPIDO = ("Trilho rápido (DEV-2026-308): a ficha, o teste de aceite ({aceite}) e o conserto vão num PR só, com a ficha "
          "FECHADA e o compromisso FEITO. O aceite tem de falhar por assertion no main e passar no PR; a CI prova "
          "(`scripts/prova_vermelho_verde.py`), e erro de coleta ou de import não conta.")


def aceite_por_caso(frente: Frente, tarefa: dict, root: Path = ROOT) -> str:
    if frente.trilho == "rapido" and trilho_rapido_vigente(root):
        return RAPIDO.format(aceite=", ".join(f"`{f}`" for f in frente.aceite))
    pares = [(caminho_pendente(f), f) for f in frente.aceite]
    if aceite_alteravel(frente, tarefa):  # reparo com o aceite no pode_tocar, qualquer papel
        return REPARO
    if not pares:  # frente sem aceite (remoção): nada a escrever nem a entregar
        return "Não toque no aceite."
    if tarefa.get("papel") != "aceite":  # qualquer papel que não escreve o aceite só o entrega (T5)
        a_entregar = [(caminho_pendente(f), f) for f in aceites_da_tarefa(frente, tarefa["n"])
                      if (root / caminho_pendente(f)).is_file() and not (root / f).is_file()]  # final no main: já entregue
        if not a_entregar:
            return "Não toque no aceite."
        entrega = "; ".join(f"`git mv {p} {f}`" for p, f in a_entregar)
        return f"Não toque no aceite: entregar é {entrega} no PR, sem mudar um byte."
    escrever = [p for p, f in pares if matches_scope(p, tarefa["pode_tocar"]) and not (root / f).is_file()]  # final no main: já é final
    if not escrever:
        return "Não toque no aceite."
    py = " ".join(p for p in escrever if p.endswith(".py"))
    falha = f"; ele tem de falhar pelo caminho explícito (`pytest {py}`)" if py else ""
    return f"Escreva o teste em {', '.join(f'`{p}`' for p in escrever)}, sem marca{falha}."


def regras_do_executor() -> str:
    """O corpo do `.claude/agents/executor.md`, depois do cabeçalho: um parágrafo por linha, separados por linha em branco."""
    try:
        linhas = EXECUTOR.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise BriefError(f"não li o .claude/agents/executor.md ({exc})") from exc
    if not linhas or linhas[0] != "---" or "---" not in linhas[1:]:
        raise BriefError("o .claude/agents/executor.md não abre com o cabeçalho entre duas linhas ---")
    corpo = "\n".join(linhas[linhas.index("---", 1) + 1:]).strip()
    if not corpo:
        raise BriefError("o .claude/agents/executor.md não tem corpo depois do cabeçalho")
    return "\n\n".join(" ".join(linha.strip() for linha in p.splitlines()) for p in re.split(r"\n\s*\n", corpo))


def bloco_fixo(frente: Frente, tarefa: dict, root: Path = ROOT) -> str:
    regras = regras_do_executor()
    if regras.count(ACEITE_PADRAO) != 1:
        raise BriefError(f"o .claude/agents/executor.md perdeu a frase do aceite ({ACEITE_PADRAO})")
    return regras.replace(ACEITE_PADRAO, aceite_por_caso(frente, tarefa, root))


# Convenções técnicas vivas da antiga §2 de COORDENACAO-GO-LIVE.md que nenhuma trava ou regra
# do CLAUDE.md cobre. Curtas; a fonte de cada uma é o documento citado.
CONVENCOES = (
    "Conjunto mínimo do Nuxt UI: tamanhos md/xl; variantes solid/outline/ghost; cores primary/neutral/error. O `:ui` mora uma vez no kit.",
    "Baseline visual só a CI regenera (`docs/reference/operator-visual-baselines.md`).",
    "Prévia testada num navegador de verdade, sem 4xx/5xx, com capturas antes e depois, claro e escuro, de nome único da frente.",
    "Faixa de portas própria; mate só os seus processos, nunca por padrão (`pkill`).",
    "Depois do merge, apague `node_modules`, `.nuxt` e `.output` da sua worktree (caminho literal).",
)


class BriefError(Exception):
    """Frente ou tarefa que não existe, ou frente sem o que o brief precisa."""


# A pergunta da prova (#5230, DEV-2026-1606). A máquina só recusa o que mediu sem alarme falso: a prova que só lê a
# própria ficha para afirmar outra coisa. O resto é julgamento, e o brief pergunta.
PERGUNTA_DA_PROVA = ("Antes de despachar, responda: a prova lê texto (grep, leitura de arquivo) onde a ficha diz que "
                     "executa, ou se certifica sozinha?")
LEITORES = frozenset("grep rg test [ cat sed awk head tail wc jq cut tr sort uniq diff ls find echo cmp printf true cd set exit".split())
ARQUIVO_RE = re.compile(r"(?<![\w/.-])(?:[\w.-]+/)*[\w.-]+\.(?:md|json|py|ts|vue|yml|yaml|sh|html|css|toml|mjs|js)\b|\bMakefile\b")
FALA_DA_FICHA_RE = re.compile(r"\b(ficha|compromisso|frente|ledger|provas?|cabeçalho|trilho)\b", re.IGNORECASE)


def so_le_texto(comando: str) -> bool:
    """O comando não executa nada do repositório: todo trecho é um leitor. Na dúvida (não lido), False."""
    if "`" in comando or any(m.group(1) not in LEITORES for m in re.finditer(r"\$\(\s*([^\s)]*)", comando)):
        return False
    lex = shlex.shlex(comando.replace("\n", " ; "), posix=True, punctuation_chars=True)
    lex.whitespace_split, lex.commenters = True, ""
    trechos: list[list[str]] = [[]]
    try:
        for t in lex:
            if set(t) <= set(";&|()<>") and set(t) & set(";&|()"):
                trechos.append([])
            else:
                trechos[-1].append(t)
    except ValueError:
        return False
    programas = []
    for trecho in trechos:
        resto = list(itertools.dropwhile(lambda t: t in ("!", "$") or re.match(r"[A-Za-z_]\w*=", t), trecho))
        if resto:
            programas.append(resto[0] if not {"-exec", "-execdir"} & set(resto) else "-exec")
    return bool(programas) and all(p in LEITORES for p in programas)


def pergunta_da_prova(dado: dict, frente_id: str) -> str:
    """A pergunta que o Chefe responde antes de despachar, com as provas que só leem texto; BriefError na que se
    certifica sozinha (lê só a própria ficha ou o ledger dela e afirma o que não é sobre eles)."""
    provas = [p for p in dado.get("provas") or [] if isinstance(p, dict)]
    proprios = {f"{FRENTES_DIR}/{frente_id}.md", f"docs/coordination/commitments/{frente_id}.json"}
    leem = []
    for n, p in enumerate(provas, 1):
        comando, afirma = str(p.get("comando", "")), str(p.get("afirma", ""))
        if not so_le_texto(comando):
            continue
        leem.append(str(n))
        lidos = set(ARQUIVO_RE.findall(comando))
        if lidos and lidos <= proprios and not FALA_DA_FICHA_RE.search(afirma):
            raise BriefError(f"a prova {n} se certifica sozinha: afirma {afirma!r} e só lê a própria ficha. "
                             "Troque o comando por um que execute ou leia o que ela afirma, depois gere o brief de novo")
    if not leem:
        return PERGUNTA_DA_PROVA
    return f"{PERGUNTA_DA_PROVA}\nProvas desta ficha que só leem texto: {', '.join(leem)} (de {len(provas)})."


def secoes(texto: str) -> dict[str, str]:
    """Corpo de cada seção `## Título` (título -> texto sem o título), em ordem."""
    achadas = list(re.finditer(r"^## (.*)$", texto, re.MULTILINE))
    return {
        m.group(1).strip(): texto[m.end(): achadas[i + 1].start() if i + 1 < len(achadas) else len(texto)].strip()
        for i, m in enumerate(achadas)
    }


CABECALHO_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
PERGUNTAS_DE = "Toda mudança responde, antes de qualquer outra pergunta:"
PERGUNTAS_ATE = "As invariantes verificáveis"


def _bloco_da_ancora(texto: str, ancora: str) -> str | None:
    """Do cabeçalho que a âncora abre até o próximo de mesmo nível ou acima (as âncoras como `markdown_anchors`)."""
    linhas, vistos, inicio, nivel = texto.splitlines(keepends=True), {}, None, 0
    for i, linha in enumerate(linhas):
        achado = CABECALHO_RE.match(linha)
        if not achado:
            continue
        if inicio is not None and len(achado.group(1)) <= nivel:
            return "".join(linhas[inicio:i])
        base = _heading_slug(achado.group(2))
        vistos[base] = vistos.get(base, 0) + 1
        if inicio is None and (base if vistos[base] == 1 else f"{base}-{vistos[base] - 1}") == ancora:
            inicio, nivel = i, len(achado.group(1))
    return "".join(linhas[inicio:]) if inicio is not None else None


def constituicao(citacoes: object, root: Path = ROOT) -> str:
    """O corpo da seção `## Constituição` do brief: as duas perguntas da §0 e o texto exato do que a ficha cita."""
    lei = (root / "docs/constitution.md").read_text(encoding="utf-8")
    if lei.count(PERGUNTAS_DE) != 1 or lei.count(PERGUNTAS_ATE) != 1:
        raise BriefError("docs/constitution.md perdeu os delimitadores das duas perguntas da §0")
    perguntas = lei.split(PERGUNTAS_DE, 1)[1].split(PERGUNTAS_ATE, 1)[0]
    if isinstance(citacoes, dict) and list(citacoes) == ["nenhuma"]:
        if not motivo_valido(citacoes["nenhuma"]):
            raise BriefError('o motivo de {"nenhuma": ...} tem de ser uma linha de até 200 caracteres, com ao menos uma letra')
        return f"{perguntas}nenhuma: {citacoes['nenhuma']}\n"
    if not isinstance(citacoes, list) or not citacoes:
        raise BriefError('o campo "constituicao" da ficha não é lista de citações nem {"nenhuma": "<motivo>"}')
    blocos = []
    for item in citacoes:
        alvo = citacao_da_lei(item)
        arquivo = root / alvo[0] if alvo else None
        bloco = _bloco_da_ancora(arquivo.read_text(encoding="utf-8"), alvo[1]) if arquivo and arquivo.is_file() else None
        if bloco is None:
            raise BriefError(f"a citação {item!r} da Constituição não abre nenhum cabeçalho")
        blocos.append(bloco)
    return perguntas + "".join(blocos)


REPRESENTANTES = ("shopman/shop/x.py", "shopman/x/test_x.py", "packages/x/test_x.py")  # um por família de `registros_derivados`


TESTE_NOVO = ("shopman/**/test_*.py", "packages/**/test_*.py")  # onde o portão test-cost cobra (#4112, #4142)


def _fichas(glob: str) -> list[list[str]]:
    """As leituras do glob em fichas (`**`, `*`, `?` ou um caractere), lidas da esquerda como no `_glob_regex` do
    casador (`***` é `**` e `*`); cada `**/` vale vazio ou `**` e `/`."""
    leituras: list[list[str]] = [[]]
    for ficha in re.findall(r"\*\*/|\*\*|\*|\?|.", glob):
        leituras = [lida + mais for lida in leituras for mais in (([], ["**", "/"]) if ficha == "**/" else ([ficha],))]
    return leituras


def _comum(x: list[str], y: list[str]) -> str | None:
    """Um texto que as duas listas de fichas casam, ou None: o curinga fica vazio ou come uma letra do outro lado."""
    @functools.cache
    def comum(i: int, j: int) -> str | None:
        if i == len(x) and j == len(y):
            return ""
        for p, k, q, m, anda, come in ((x, i, y, j, (i + 1, j), (i, j + 1)), (y, j, x, i, (i, j + 1), (i + 1, j))):
            if k < len(p) and p[k] in ("*", "**"):
                if (r := comum(*anda)) is not None:
                    return r
                if m < len(q) and q[m] not in ("*", "**") and (q[m] != "/" or p[k] == "**"):
                    if (r := comum(*come)) is not None:
                        return ("x" if q[m] == "?" else q[m]) + r
        u, v = x[i] if i < len(x) else "*", y[j] if j < len(y) else "*"  # o fim não casa letra
        if "*" not in u + v and (u == v or u == "?" != v != "/" or v == "?" != u != "/"):
            if (r := comum(i + 1, j + 1)) is not None:
                return ("x" if u == v == "?" else v if u == "?" else u) + r
        return None
    return comum(0, 0)


def caminho_comum(a: str, b: str) -> str | None:
    """Um caminho que os dois globs do `pode_tocar` casam, ou None (`*` e `?` não passam de `/`; `**` passa)."""
    return next((c for x, y in itertools.product(_fichas(a), _fichas(b)) if (c := _comum(x, y)) is not None), None)


def testes_do_item(item: str) -> list[str]:
    """Um teste novo que o item deixa criar em cada lugar de `TESTE_NOVO`: um `test_*.py` sob `shopman/` ou `packages/`,
    em qualquer pasta, que é onde o portão test-cost cobra (#4112, #4142)."""
    return [c for lugar in TESTE_NOVO if (c := caminho_comum(item, lugar)) is not None]


def registros_derivados_do_brief(pode_tocar: list[str], root: Path) -> list[str]:
    """A seção `## Registros derivados`: os que o `pode_tocar` puxa pela função da T3 (fonte casada por item); vazia sem nenhum."""
    citados = citados_no_manifesto(root, "origin/main")
    # o próprio item, o teste citado que o curinga casa, um caminho representativo de cada família (todo curinga que o
    # casa) e o teste novo que cada item alcança
    caminhos = [*pode_tocar, *sorted(c for c in citados if matches_scope(c, pode_tocar)), *REPRESENTANTES,
                *(c for item in pode_tocar for c in testes_do_item(item))]
    achados = registros_derivados(caminhos, pode_tocar, citados=citados)
    return ["## Registros derivados\n" + "\n".join(f"- {d.registro} (portão {d.portao}, fonte {d.fonte})" for d in achados)] if achados else []


def notas_da_tarefa(notas: str, n: int) -> str:
    """O bloco que começa em `### Tarefa <n>` e vai até o próximo `###` ou o fim."""
    achadas = list(re.finditer(r"^### (.*)$", notas, re.MULTILINE))
    for i, m in enumerate(achadas):
        if re.fullmatch(rf"Tarefa\s+{n}\b.*", m.group(1).strip()):
            return notas[m.end(): achadas[i + 1].start() if i + 1 < len(achadas) else len(notas)].strip()
    return ""


def ler_ficha(frente_id: str, root: Path, local: bool) -> str:
    """O texto da ficha: do `origin/main` (`git show`), ou do checkout com `local`."""
    caminho = f"{FRENTES_DIR}/{frente_id}.md"
    if re.fullmatch(r"DEV-[0-9]{4}-[0-9]{3,}", frente_id) is None:
        raise BriefError(f"frente {frente_id!r} fora do formato DEV-AAAA-NNN")
    if local:
        try:
            return (root / caminho).read_text(encoding="utf-8")
        except OSError as exc:
            raise BriefError(f"frente {frente_id} não existe em {FRENTES_DIR}/ do checkout") from exc
    try:
        proc = subprocess.run(["git", "-C", str(root), "show", f"origin/main:{caminho}"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        raise BriefError(f"não consegui ler origin/main com o git ({exc})") from exc
    if proc.returncode != 0:
        raise BriefError(f"frente {frente_id} não existe em origin/main (--local lê o checkout, como rascunho)")
    return proc.stdout


def _tarefa(dado: dict, frente_id: str, n: int) -> dict:
    tarefa = next((t for t in dado.get("tarefas", []) if isinstance(t, dict) and t.get("n") == n), None)
    if tarefa is None:
        raise BriefError(f"a tarefa {n} não existe em {frente_id}")
    return tarefa


def _origem(root: Path) -> str:
    """O `--repo` do `gh`: `OWNER/REPO` do remoto `origin` (a URL inteira se não for do GitHub)."""
    try:
        proc = subprocess.run(["git", "-C", str(root), "remote", "get-url", "origin"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        raise BriefError(f"não consegui ler o remoto origin ({exc})") from exc
    url = proc.stdout.strip()
    if proc.returncode != 0 or not url:
        raise BriefError("o checkout não tem o remoto origin")
    achado = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$", url)
    return achado.group(1) if achado else url


def _mergeada(frente: str, n: int, origem: str) -> bool:
    busca = f'"Compromisso: {frente}" "Tarefa: {n}" in:body'
    cmd = ["gh", "pr", "list", "--repo", origem, "--base", "main", "--state", "merged", "--search", busca, "--json", "body"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            raise BriefError(f"gh falhou ao buscar {frente} tarefa {n}: {proc.stderr.strip()[:200]}")
        corpos = [pr["body"] or "" for pr in json.loads(proc.stdout or "[]")]
        if not all(isinstance(c, str) for c in corpos):
            raise ValueError("body que não é texto")
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise BriefError(f"não consegui consultar o gh para {frente} tarefa {n} ({exc})") from exc
    exatas = (f"Compromisso: {frente}", f"Tarefa: {n}")
    return any(all(linha in [x.rstrip() for x in corpo.splitlines()] for linha in exatas) for corpo in corpos)


def conferir(dado: dict, frente_id: str, tarefa: dict, root: Path) -> None:
    """Estado da ficha pelo papel da tarefa e dependências já mergeadas no `main`; BriefError se não."""
    estado = dado.get("estado")
    liberados = ("PRONTA", "ABERTA") if tarefa.get("papel") == "aceite" else ("ABERTA",)
    if dado.get("trilho") == "rapido" and trilho_rapido_vigente(root):  # a ficha vai no PR do conserto (DEV-2026-308)
        liberados = ("RASCUNHO", "PRONTA", "ABERTA", "FECHADA")
    if estado not in liberados:
        raise BriefError(f"a tarefa {tarefa['n']} ({tarefa.get('papel')}) só sai com a ficha em {' ou '.join(liberados)}; {frente_id} está {estado}")
    depende = tarefa.get("depende_de")
    if depende is None:
        return
    if not isinstance(depende, list) or not depende:
        raise BriefError("'depende_de' não é lista não vazia")
    origem = _origem(root)
    for item in depende:
        if not (isinstance(item, dict) and isinstance(item.get("tarefa"), int) and isinstance(item.get("frente", frente_id), str)):
            raise BriefError(f"'depende_de' tem o item {item!r} fora do formato")
        frente, n = item.get("frente", frente_id), item["tarefa"]
        if not _mergeada(frente, n, origem):
            raise BriefError(f"{frente} tarefa {n} não está mergeada no main (PR com 'Compromisso: {frente}' e 'Tarefa: {n}')")


def montar(frente_id: str, n: int, root: Path = ROOT, texto: str | None = None) -> str:
    if texto is None:
        path = root / FRENTES_DIR / f"{frente_id}.md"
        if not path.is_file():
            raise BriefError(f"frente {frente_id} não existe em {FRENTES_DIR}/")
        texto = path.read_text(encoding="utf-8")
    try:
        dado = cabecalho(texto)
    except ValueError as exc:
        raise BriefError(f"{FRENTES_DIR}/{frente_id}.md: {exc}") from exc
    tarefa = _tarefa(dado, frente_id, n)
    path = root / FRENTES_DIR / f"{frente_id}.md"
    corpo = secoes(texto.split("\n---", 1)[1] if texto.startswith("---") else texto)
    jornada = next((v for k, v in corpo.items() if k.startswith("Jornada")), "")
    for nome, valor in (("## Jornada", jornada), ("## Pronto é", corpo.get("Pronto é", ""))):
        if not valor:
            raise BriefError(f"{frente_id} não tem a seção '{nome}'")
    notas = notas_da_tarefa(corpo.get("Notas por tarefa", ""), n) or "(sem notas para esta tarefa)"
    try:
        aceite = aceite_da_ficha(dado)
    except ValueError as exc:
        raise BriefError(f"{FRENTES_DIR}/{path.name}: {exc}") from exc
    frente = Frente(frente_id, dado.get("tipo", ""), dado.get("estado", ""), (tarefa,), aceite, dado.get("trilho", "rito"))
    # FECHADA e CANCELADA são isentas do campo (guarda de check_frentes): sem ele, o brief sai sem a seção.
    sem_lei = dado.get("estado") in ESTADOS_SEM_CONSTITUICAO and "constituicao" not in dado
    secao_lei = [] if sem_lei else [f"## Constituição\n{constituicao(dado.get('constituicao'), root)}"]
    partes = [
        f"# Brief: {frente_id}, tarefa {n} ({tarefa.get('papel', '?')}, {tarefa.get('modelo', '?')})",
        f"## Jornada\n{jornada}",
        f"## Pronto é\n{corpo['Pronto é']}",
        *([f"## Contrato\n{corpo['Contrato']}"] if corpo.get("Contrato") else []),
        *secao_lei,
        f"## Notas da tarefa {n}\n{notas}",
        "## Pode tocar (nada fora disto)\n" + "\n".join(f"- {p}" for p in tarefa["pode_tocar"]),
        *registros_derivados_do_brief(tarefa["pode_tocar"], root),
        f"## Teto de linhas adicionadas\n{tarefa.get('teto_linhas', TETO_PADRAO)}",
        "## Aceite\n" + ("\n".join(f"- {p}" for p in aceite) or "(a frente não declara aceite)"),
        f"## Regras do executor\n{bloco_fixo(frente, tarefa, root)}",
        "## Convenções\n" + "\n".join(f"- {c}" for c in CONVENCOES),
    ]
    return "\n\n".join(partes) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--frente", required=True, help="DEV-AAAA-NNN")
    parser.add_argument("--tarefa", required=True, type=int, help="número da tarefa")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--local", action="store_true", help="lê a ficha do checkout (rascunho), não do origin/main")
    args = parser.parse_args(argv)
    try:
        texto = ler_ficha(args.frente, args.root, args.local)
        try:
            dado = cabecalho(texto)
        except ValueError as exc:
            raise BriefError(f"{FRENTES_DIR}/{args.frente}.md: {exc}") from exc
        conferir(dado, args.frente, _tarefa(dado, args.frente, args.tarefa), args.root)
        pergunta = pergunta_da_prova(dado, args.frente)
        saida = montar(args.frente, args.tarefa, args.root, texto)
    except BriefError as exc:
        print(f"Brief: {exc}", file=sys.stderr)
        return 2
    rapido = dado.get("trilho") == "rapido" and trilho_rapido_vigente(args.root)
    aviso = "TRILHO RÁPIDO: a ficha do checkout vai no PR do conserto\n" if rapido else "RASCUNHO LOCAL, não despachar\n"
    print((aviso if args.local else "") + saida, end="")
    print(pergunta, file=sys.stderr)  # é do Chefe: fica fora do texto que vai ao executor
    return 0


if __name__ == "__main__":
    sys.exit(main())
