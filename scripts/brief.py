#!/usr/bin/env python3
"""`make brief frente=DEV-AAAA-NNN tarefa=N`: o brief do executor, gerado da frente.

Spec: `docs/plans/ESQUEMA-CHEFE-REVISOR-EXECUTOR.md` §3.3 (DEV-2026-165, passo I3). Imprime, nesta
ordem: a jornada, o "Pronto é", as notas da tarefa (bloco `### Tarefa <n>` dentro de
`## Notas por tarefa`), o `pode_tocar` e o `teto_linhas`, o(s) caminho(s) do aceite, o bloco
fixo da §3.3 e as convenções vivas. Nunca escrito à mão: o texto vem de `docs/frentes/<id>.md`.
Frente ou tarefa inexistente: erro em stderr e código 2.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_commitments import aceite_alteravel, aceites_da_tarefa, matches_scope  # noqa: E402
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
)
from check_semantic_docs import _heading_slug  # noqa: E402

TETO_PADRAO = 600
BLOCO_FIXO = (
    "Você implementa só esta tarefa. Toque só no que está em `pode_tocar`. O teste de aceite "
    "não se altera: entregar é só renomear o aceite pendente para o nome final. Travou, faltou informação ou a "
    "spec parece errada: pare e devolva `BLOQUEADO: <motivo em uma frase>`. Não improvise, não "
    "amplie o escopo, não conserte o que achou no caminho (devolva como `ACHADO: ...`). "
    "Termine com: o que mudou, a saída do `make check-fast`, o número do PR."
)
# A frase do aceite muda conforme o caso (T5, passo I5); o resto do bloco é o da spec §3.3.
ACEITE_PADRAO = 'O teste de aceite não se altera: entregar é só renomear o aceite pendente para o nome final.'
REPARO = "O teste de aceite é o defeito desta tarefa: pode alterá-lo, sem afrouxar o que ele prova."


def aceite_por_caso(frente: Frente, tarefa: dict, root: Path = ROOT) -> str:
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


def bloco_fixo(frente: Frente, tarefa: dict, root: Path = ROOT) -> str:
    return BLOCO_FIXO.replace(ACEITE_PADRAO, aceite_por_caso(frente, tarefa, root))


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


def notas_da_tarefa(notas: str, n: int) -> str:
    """O bloco que começa em `### Tarefa <n>` e vai até o próximo `###` ou o fim."""
    achadas = list(re.finditer(r"^### (.*)$", notas, re.MULTILINE))
    for i, m in enumerate(achadas):
        if re.fullmatch(rf"Tarefa\s+{n}\b.*", m.group(1).strip()):
            return notas[m.end(): achadas[i + 1].start() if i + 1 < len(achadas) else len(notas)].strip()
    return ""


def montar(frente_id: str, n: int, root: Path = ROOT) -> str:
    path = root / FRENTES_DIR / f"{frente_id}.md"
    if not path.is_file():
        raise BriefError(f"frente {frente_id} não existe em {FRENTES_DIR}/")
    texto = path.read_text(encoding="utf-8")
    try:
        dado = cabecalho(texto)
    except ValueError as exc:
        raise BriefError(f"{FRENTES_DIR}/{path.name}: {exc}") from exc
    tarefa = next((t for t in dado.get("tarefas", []) if isinstance(t, dict) and t.get("n") == n), None)
    if tarefa is None:
        raise BriefError(f"a tarefa {n} não existe em {frente_id}")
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
    frente = Frente(frente_id, dado.get("tipo", ""), dado.get("estado", ""), (tarefa,), aceite)
    # FECHADA e CANCELADA são isentas do campo (guarda de check_frentes): sem ele, o brief sai sem a seção.
    sem_lei = dado.get("estado") in ESTADOS_SEM_CONSTITUICAO and "constituicao" not in dado
    secao_lei = [] if sem_lei else [f"## Constituição\n{constituicao(dado.get('constituicao'), root)}"]
    partes = [
        f"# Brief: {frente_id}, tarefa {n} ({tarefa.get('papel', '?')}, {tarefa.get('modelo', '?')})",
        f"## Jornada\n{jornada}",
        f"## Pronto é\n{corpo['Pronto é']}",
        *secao_lei,
        f"## Notas da tarefa {n}\n{notas}",
        "## Pode tocar (nada fora disto)\n" + "\n".join(f"- {p}" for p in tarefa["pode_tocar"]),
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
    args = parser.parse_args(argv)
    try:
        print(montar(args.frente, args.tarefa, args.root), end="")
    except BriefError as exc:
        print(f"brief: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
