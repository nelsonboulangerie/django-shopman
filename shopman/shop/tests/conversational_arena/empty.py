"""A revisora que volta vazia: é o pedido, ou tentar de novo resolve?

Dois passos. O primeiro não gasta nada; o segundo é o único que fala com a IA paga, e quem o roda é o Chefe.

    # 1. separa os pedidos: os da revisora que bateram no teto na rodada, e mais 20 comuns (sem IA)
    python -m shopman.shop.tests.conversational_arena.empty pick --requests pedidos.jsonl --answers rodada.jsonl --out medida/
    # 2. refaz cada um 5 vezes com teto de 2000 e de 1000, e conta as que voltam vazias e os segundos (com a chave)
    python -m shopman.shop.tests.conversational_arena.empty run --out medida/ --cap 1.00

`pedidos.jsonl` é o que `ai.REQUESTS_ENV` anota; `rodada.jsonl` são as respostas guardadas da rodada. Vazia é a resposta
cortada no teto de saída (`stop == "max_tokens"`): o raciocínio comeu o teto e não sobrou texto."""

from __future__ import annotations

import argparse
import json
import statistics
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .ai import Budget, Cache, Paid, Truncated

CEILINGS, TIMES, COMMON = (2000, 1000), 5, 20


def pick(requests: list[dict], answers: dict[str, dict], common: int = COMMON) -> list[dict]:
    """Os pedidos da revisora que bateram no teto, todos, e `common` dos outros, espalhados pela rodada (sem sorteio)."""
    seen, review = set(), []
    for row in requests:
        answer = answers.get(row["key"])
        if row["who"].endswith("|revisa") and answer is not None and row["key"] not in seen:
            seen.add(row["key"])
            review.append({**row, "kind": "teto" if answer["stop"] == "max_tokens" else "comum",
                           "then": {"tokens_out": answer["tokens_out"], "seconds": answer["seconds"]}})
    cut = [row for row in review if row["kind"] == "teto"]
    rest = sorted((row for row in review if row["kind"] == "comum"), key=lambda row: row["key"])     # a chave é um hash: ordem sem viés
    step = max(1, len(rest) // common) if common else 1
    return cut + rest[::step][:common]


def measure(picked: list[dict], cache: Cache, budget: Budget, *, ceilings=CEILINGS, times=TIMES, think=None, workers: int = 8) -> list[dict]:
    """Refaz cada pedido `times` vezes em cada teto. Devolve uma linha por ida: pedido, teto, vazia, segundos, tokens de saída.

    `think` troca a IA paga (para o teste); sem ele, cada ida é um sorteio próprio de `Paid`, guardado para retomar."""
    def go(job):
        row, ceiling, attempt = job
        salt = f"vazia|{row['key']}|{ceiling}|{attempt}"
        ask = think(ceiling) if think else Paid(f"{row['model']}:{row['mode']}", budget=budget, cache=cache, max_tokens=ceiling, salt=salt)
        try:
            ask(row["instruction"], row["material"], json.loads(row["form"]))
            empty, broken = False, ""
        except Truncated:
            empty, broken = True, ""
        except Exception as error:        # teto de gasto, provedor fora, resposta fora de forma: fica dito, não conta como vazia
            empty, broken = False, f"{type(error).__name__}: {error}"[:120]
        kept = next((known for known in cache.known.values() if known.get("who") == salt), {})
        return {"key": row["key"], "who": row["who"], "kind": row["kind"], "ceiling": ceiling, "attempt": attempt, "empty": empty,
                "broken": broken, "seconds": kept.get("seconds"), "tokens_out": kept.get("tokens_out")}
    jobs = [(row, ceiling, attempt) for row in picked for ceiling in ceilings for attempt in range(1, times + 1)]
    with ThreadPoolExecutor(workers) as pool:
        return list(pool.map(go, jobs))


def table(picked: list[dict], rows: list[dict], ceilings=CEILINGS) -> str:
    """O que se lê: por pedido e por teto, quantas voltaram vazias e em quantos segundos; e a conta que responde à pergunta."""
    def cell(mine):
        done = [row for row in mine if not row["broken"]]
        seconds = [row["seconds"] for row in done if row["seconds"] is not None]
        if not done:
            return "sem resposta"
        return (f"{sum(row['empty'] for row in done)} de {len(done)} vazias, "
                f"{statistics.median(seconds):.1f} s (maior {max(seconds):.1f})" if seconds else f"{sum(row['empty'] for row in done)} de {len(done)} vazias")
    lines = ["pedido (conversa | quem escrevia | ida)".ljust(78) + "".join(f"teto {ceiling}".ljust(40) for ceiling in ceilings)]
    for kind in ("teto", "comum"):
        lines.append(f"-- {'bateram no teto na rodada' if kind == 'teto' else 'comuns'}")
        for request in (row for row in picked if row["kind"] == kind):
            name = " | ".join(request["who"].split("|")[1:3]) + f" | ida {request['draw']}"
            lines.append(name[:76].ljust(78) + "".join(
                cell([row for row in rows if row["key"] == request["key"] and row["ceiling"] == ceiling]).ljust(40) for ceiling in ceilings))
    lines.append("")
    for ceiling in ceilings:
        for kind in ("teto", "comum"):
            mine = [row for row in rows if row["kind"] == kind and row["ceiling"] == ceiling and not row["broken"]]
            keys = {row["key"] for row in mine}
            always = sum(all(row["empty"] for row in mine if row["key"] == key) for key in keys)
            never = sum(not any(row["empty"] for row in mine if row["key"] == key) for key in keys)
            lines.append(f"teto {ceiling}, {'bateram no teto' if kind == 'teto' else 'comuns'}: {sum(row['empty'] for row in mine)} de {len(mine)} idas vazias; "
                         f"pedidos sempre vazios {always}, nunca vazios {never}, às vezes {len(keys) - always - never} (de {len(keys)})")
    broken = [row for row in rows if row["broken"]]
    if broken:
        lines.append(f"sem resposta em {len(broken)} idas (fora da conta): {broken[0]['broken']}")
    lines += ["", "Como ler: pedido SEMPRE vazio é o pedido (tentar de novo não resolve); ÀS VEZES vazio é sorte da ida (tentar de novo resolve);",
              "comum que volta vazio diz que qualquer pedido pode cair. Os segundos da ida vazia são o que se perde antes de tentar de novo."]
    return "\n".join(lines)


def load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("step", choices=("pick", "run"))
    parser.add_argument("--requests", nargs="*", default=[], help="pedidos anotados (ai.REQUESTS_ENV), um arquivo por rodada")
    parser.add_argument("--answers", nargs="*", default=[], help="respostas guardadas das mesmas rodadas")
    parser.add_argument("--out", required=True, help="pasta da medida")
    parser.add_argument("--cap", type=float, default=1.0, help="teto de gasto, em US$")
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if args.step == "pick":
        requests = [row for path in args.requests for row in load(Path(path))]
        answers = {row["key"]: row for path in args.answers for row in load(Path(path))}
        picked = pick(requests, answers)
        (out / "pedidos.json").write_text(json.dumps(picked, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"separados {sum(row['kind'] == 'teto' for row in picked)} que bateram no teto e {sum(row['kind'] == 'comum' for row in picked)} comuns, "
              f"de {len({row['key'] for row in requests if row['who'].endswith('|revisa')})} pedidos da revisora: {out / 'pedidos.json'}")
        return
    picked = json.loads((out / "pedidos.json").read_text(encoding="utf-8"))
    cache, budget = Cache(out / "idas.jsonl"), Budget(args.cap)
    print(f"teto de gasto desta execução: US$ {args.cap:.2f}; {len(picked)} pedidos x {len(CEILINGS)} tetos x {TIMES} vezes = {len(picked) * len(CEILINGS) * TIMES} idas")
    rows = measure(picked, cache, budget)
    text = table(picked, rows)
    (out / "medida.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "medida.txt").write_text(text + "\n", encoding="utf-8")
    print(text)
    print(f"\npago agora US$ {cache.usd:.4f} ({cache.paid} idas novas, {cache.reused} retomadas); no pico seria US$ {cache.usd_peak:.4f}")


if __name__ == "__main__":
    main()
