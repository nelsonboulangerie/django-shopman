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
from check_commitments import aceite_alteravel  # noqa: E402
from check_frentes import FRENTES_DIR, ROOT, Frente, cabecalho, normalizar_caminho  # noqa: E402

TETO_PADRAO = 600
BLOCO_FIXO = (
    "Você implementa só esta tarefa. Toque só no que está em `pode_tocar`. O teste de aceite "
    "não se altera: você só remove a marca de \"falha esperada\". Travou, faltou informação ou a "
    "spec parece errada: pare e devolva `BLOQUEADO: <motivo em uma frase>`. Não improvise, não "
    "amplie o escopo, não conserte o que achou no caminho (devolva como `ACHADO: ...`). "
    "Termine com: o que mudou, a saída do `make check-fast`, o número do PR."
)
# A frase do aceite muda conforme o caso (T5, passo I5); o resto do bloco é o da spec §3.3.
ACEITE_PADRAO = 'O teste de aceite não se altera: você só remove a marca de "falha esperada".'
ACEITE_POR_CASO = {
    "execucao": "O teste de aceite não se altera: você só remove a marca de falha estrita.",
    "reparo": "O teste de aceite é o defeito desta tarefa: pode alterá-lo, sem afrouxar o que ele prova.",
    "aceite": 'O teste de aceite nasce marcado como falha estrita (`xfail(strict=True, reason="<id da frente>")`, '
              "`it.fails` ou `test.fail();`): a execução é que tira a marca.",
}


def caso_do_aceite(frente: Frente, tarefa: dict) -> str:
    if tarefa.get("papel") == "execucao":
        return "reparo" if aceite_alteravel(frente, tarefa) else "execucao"
    return "aceite"


def bloco_fixo(caso: str) -> str:
    return BLOCO_FIXO.replace(ACEITE_PADRAO, ACEITE_POR_CASO[caso])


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
    aceite = dado.get("aceite") or []
    frente = Frente(frente_id, dado.get("tipo", ""), dado.get("estado", ""), (), tuple(normalizar_caminho(c) for c in aceite))
    partes = [
        f"# Brief: {frente_id}, tarefa {n} ({tarefa.get('papel', '?')}, {tarefa.get('modelo', '?')})",
        f"## Jornada\n{jornada}",
        f"## Pronto é\n{corpo['Pronto é']}",
        f"## Notas da tarefa {n}\n{notas}",
        "## Pode tocar (nada fora disto)\n" + "\n".join(f"- {p}" for p in tarefa["pode_tocar"]),
        f"## Teto de linhas adicionadas\n{tarefa.get('teto_linhas', TETO_PADRAO)}",
        "## Aceite\n" + ("\n".join(f"- {p}" for p in aceite) or "(a frente não declara aceite)"),
        f"## Regras do executor\n{bloco_fixo(caso_do_aceite(frente, tarefa))}",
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
