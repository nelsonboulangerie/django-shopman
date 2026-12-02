#!/usr/bin/env python3
"""Dado de negócio não entra em docs: o repositório é público.

Decisão do dono (02/12/2026): limpar daqui para frente e travar os próximos PRs.
O histórico fica como está (reescrevê-lo é decisão dele). Esta trava olha só as
linhas que o PR ACRESCENTA em Markdown e em ``docs/``, e reprova quatro coisas:

1. **Faturamento**: valor em reais na escala de faturamento ("R$ 136 mil",
   "R$ 1,2 milhão", "R$ 86k"), ou palavra de resultado
   (faturamento, receita bruta, lucro, prejuízo, venda anual) com número em
   mil, milhão ou "k", ou com R$ 1.000 ou mais, na mesma linha. Preço de
   produto (R$ 12,90) e tarifa de fornecedor (R$ 683) passam.
2. **Dívida**: dívida, empréstimo ou financiamento com percentual, número em
   mil ou R$ 1.000 ou mais (dívida técnica, de código ou de qualidade não é
   dívida da casa; o estorno de R$ 10 de um pedido de teste também não).
3. **Comissão**: comissão, repasse ou remuneração variável com percentual,
   valor ou "metade".
4. **Nome de parceiro preso a um acordo** (rota, parceria, comissão, contrato,
   sócio, remuneração na mesma linha; o nome sozinho é persona do seed nos
   relatórios e passa). A lista mora aqui como hash SHA-256 do nome
   normalizado (minúsculo, sem acento), para que a própria trava não publique
   o nome. Não é segredo, é só não repetir o nome. Identificador entre crases
   (o usuário do seed) é código e passa. Nome novo:
   ``python3 scripts/check_business_data_in_docs.py --hash "Nome"`` e cole a
   linha em ``PARTNER_NAME_HASHES``.

O lugar desses números é o B.I. do dono e a carga no banco; no documento,
escreva "medido, no B.I. do dono". Se a linha é dado público de verdade (a
tabela de preço publicada de um fornecedor, por exemplo) ou número fictício (o
de um protótipo), marque-a com ``<!-- dado-publico: motivo -->`` na própria
linha.

Base do diff: ``check_adr015.resolve_diff_base`` (PR, fila e local). Base não
resolvida reprova: "não sei o que mudou" nunca vira "nada mudou".
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from check_adr015 import _git, resolve_diff_base  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

PARTNER_NAME_HASHES = {
    # Parceiro da rota do Tesouro esquecido (plano das diretrizes, 02/12/2026).
    "d714f8c2ff483b77f5d133e9e00a20ffc431d9a613b1f731f2c51538511ccb41",
}

PUBLIC_MARKER = re.compile(r"<!--\s*dado-publico\s*:\s*\S")

_NUM = r"\d+(?:[.,]\d+)*"
# "k" só minúsculo: "13K" é nome de WP, "86k" é valor.
_SCALE = r"(?:(?i:mil|milh(?:ão|ao|ões|oes)|bilh(?:ão|ao|ões|oes))|k)\b"
_BRL = rf"R\$\s*{_NUM}"
MONEY_AT_SCALE = re.compile(rf"R\$\s*{_NUM}\s*{_SCALE}")
BRL_AMOUNT = re.compile(r"R\$\s*(\d{1,3}(?:\.\d{3})+|\d{4,})(?:,\d+)?")
NUMBER_AT_SCALE = re.compile(rf"\b{_NUM}\s*{_SCALE}")
PERCENT = re.compile(rf"\b{_NUM}\s*%")
RESULT_WORDS = re.compile(
    r"\b(fatur(?:amento|ou|ar|am|aram|ado|ada)\w*|receita\s+(?:bruta|l[ií]quida|anual|mensal|do\s+ano|do\s+m[eê]s)|"
    r"lucr\w*|preju[ií]z\w*|venda\s+anual|vendas\s+anuais|ebitda)\b",
    re.IGNORECASE,
)
DEBT_WORDS = re.compile(r"\b(d[ií]vida\w*|endivid\w*|empr[eé]stim\w*|financiament\w*)\b", re.IGNORECASE)
# Dívida técnica (de código, de qualidade, de UX...) é dívida do sistema, não da casa.
NOT_HOUSE_DEBT = re.compile(
    r"\bd[ií]vida\s+(?:t[eé]cnica|de\s+(?:qualidade|c[oó]digo|ux|design|testes?|documenta\w+|ui))",
    re.IGNORECASE,
)
INLINE_CODE = re.compile(r"`[^`]*`")
COMMISSION_WORDS = re.compile(
    r"\b(comiss(?:ão|ao|ões|oes)|repasse\w*|remunera(?:ção|cao)\s+vari[aá]vel)\b", re.IGNORECASE
)
HALF = re.compile(r"\bmetade\b", re.IGNORECASE)
# O nome sozinho é persona do seed nos relatórios; o que não se publica é o nome
# preso a um acordo de negócio.
DEAL_WORDS = re.compile(
    r"\b(parceir\w*|parceria\w*|rota\w*|comiss\w*|contrat\w*|sociedade|s[oó]ci[oa]s?|remunera\w*|repasse\w*)\b",
    re.IGNORECASE,
)
WORD = re.compile(r"[^\W\d_]+", re.UNICODE)

RULE = (
    "O repositório é público: faturamento, dívida, comissão e nome de parceiro não entram em docs.\n"
    'Escreva "medido, no B.I. do dono" (o número mora no B.I. e na carga do banco). Dado público de\n'
    "verdade ou número fictício: marque a linha com <!-- dado-publico: motivo -->."
)


def normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold().strip()


def name_hash(name: str) -> str:
    return hashlib.sha256(" ".join(normalize(name).split()).encode()).hexdigest()


def _brl_at_least(line: str, floor: int) -> bool:
    return any(int(re.sub(r"\D", "", m.group(1))) >= floor for m in BRL_AMOUNT.finditer(line))


def line_problems(line: str) -> list[str]:
    """O que a linha publica de dado de negócio. Vazia = nada."""
    if PUBLIC_MARKER.search(line):
        return []
    problems: list[str] = []
    has_brl = re.search(_BRL, line) is not None
    if MONEY_AT_SCALE.search(line) or (
        RESULT_WORDS.search(line) and (NUMBER_AT_SCALE.search(line) or _brl_at_least(line, 1_000))
    ):
        problems.append("faturamento")
    house_debt = DEBT_WORDS.search(NOT_HOUSE_DEBT.sub("", line))
    if house_debt and (NUMBER_AT_SCALE.search(line) or PERCENT.search(line) or _brl_at_least(line, 1_000)):
        problems.append("dívida")
    if COMMISSION_WORDS.search(line) and (has_brl or PERCENT.search(line) or HALF.search(line)):
        problems.append("comissão")
    # Identificador entre crases (o usuário `x` do seed) é código, não nome em prosa.
    words = [normalize(w) for w in WORD.findall(INLINE_CODE.sub(" ", line))]
    grams = words + [f"{a} {b}" for a, b in zip(words, words[1:], strict=False)]
    named = any(hashlib.sha256(g.encode()).hexdigest() in PARTNER_NAME_HASHES for g in grams)
    if named and DEAL_WORDS.search(line):
        problems.append("nome de parceiro")
    return problems


def is_scanned(path: str) -> bool:
    return path.endswith(".md") or path.startswith("docs/")


def added_lines(diff_text: str) -> list[tuple[str, int, str]]:
    """``(arquivo, linha, texto)`` de cada linha acrescentada num diff ``-U0``."""
    out: list[tuple[str, int, str]] = []
    path: str | None = None
    lineno = 0
    for raw in diff_text.splitlines():
        if raw.startswith("+++ "):
            target = raw[4:]
            path = target[2:] if target.startswith("b/") else None
        elif raw.startswith("@@"):
            match = re.search(r"\+(\d+)", raw)
            lineno = int(match.group(1)) if match else 0
        elif raw.startswith("+") and path is not None:
            out.append((path, lineno, raw[1:]))
            lineno += 1
    return out


def findings(diff_text: str) -> list[str]:
    errors: list[str] = []
    for path, lineno, text in added_lines(diff_text):
        if not is_scanned(path):
            continue
        problems = line_problems(text)
        if problems:
            errors.append(f"{path}:{lineno}: {', '.join(problems)}")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--hash", metavar="NOME", help="imprime o hash de um nome de parceiro e sai")
    args = parser.parse_args(argv)
    if args.hash:
        print(f'    "{name_hash(args.hash)}",')
        return 0

    base, description = resolve_diff_base(ROOT)
    if base is None:
        print(f"✗ dado de negócio em docs: {description}")
        return 1
    diff = _git(["diff", "-U0", "--no-color", "--no-renames", "--diff-filter=AM", base, "HEAD"], cwd=ROOT)
    if diff.returncode != 0:
        print(f"✗ dado de negócio em docs: git diff falhou ({diff.stderr.strip()})")
        return 1
    errors = findings(diff.stdout)
    if errors:
        print(f"✗ dado de negócio em docs ({description}):")
        for error in errors:
            print(f"  {error}")
        print(RULE)
        return 1
    print(f"✓ dado de negócio em docs: nada nas linhas acrescentadas ({description})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
