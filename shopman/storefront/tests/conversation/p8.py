"""A prova do relógio (P8): as conversas de fechamento em horas e dias diferentes, cada uma no relógio dela. Sem IA própria:
cada conversa roda num processo da prova de fechamento (`p7`), com o dia, a hora e a loja que o caso diz.

    python -m shopman.storefront.tests.conversation.p8 --set clock_train.json --stores arena/relogio --out pasta [--dry | --script]

Cada conversa do conjunto traz `"relógio": {"nome": "A fechada, abre em dois dias", "dia": "2026-12-31", "hora": "11:00"}`; a loja é
`loja-<dia>.sqlite3` da pasta `--stores` (ou `"loja"`, se o caso disser outra). O gabarito sai do site naquele relógio, no começo
da conversa e de novo no fim: se a hora cruzou uma virada no meio, a conversa sai como técnica, não como falta.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

DAY_ENV, HOUR_ENV = "CONCIERGE_PROVA_DIA", "CONCIERGE_PROVA_HORA"      # os mesmos nomes de `p5`, que aqui não se importa: este processo não liga o Django
KEY_ENV = "CONCIERGE_PROVA_KEY"      # só para tirá-la do que os processos escrevem; nunca é lida para outra coisa
NOT_CLOSED = "não fechou"          # a leve do fechamento: o site gravaria o pedido, e a conversa não gravou
KEEP = ("ok  ", "FALHA")


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(share * len(ordered)))] if ordered else 0.0


def spent(folder: Path) -> float:
    """O que as conversas já prontas pagaram: a soma das respostas pagas gravadas em cada pasta."""
    total = 0.0
    for path in folder.glob("*/*.jsonl"):
        total += sum(json.loads(line).get("usd", 0.0) for line in path.read_text(encoding="utf-8").splitlines() if line.strip())
    return total


def by_clock(done: list[dict], configs: list[str]) -> str:
    """As contas que este conjunto pede, por relógio e por IA: quantas não chegam ao pedido quando o site chegaria, a frase da
    casa por mensagem e os segundos por resposta (a metade e os 90%)."""
    lines = [f"{'relógio':34}{'configuração':16}{'conversas':>10}{'técnica':>9}{'não chegou':>12}{'casa':>8}{'obs c/ hora':>13}{'s p50':>7}{'s p90':>7}"]
    names = list(dict.fromkeys(row["relógio"] for row in done))
    for name in [*names, "todos"]:
        for config in configs:
            rows = [row for row in done if row["config"] == config and name in (row["relógio"], "todos")]
            ran = [row for row in rows if not row["tecnica"]]
            seconds = [s for row in ran for s in row["medidas"]["segundos_por_mensagem"]]
            stuck = sum(any(fault.startswith(NOT_CLOSED) for fault in row["leves"]) for row in ran)
            house = f"{sum(row['medidas']['frase_da_casa'] for row in ran)}/{sum(row['medidas']['mensagens_da_casa'] for row in ran)}"
            noted = sum(row["medidas"].get("observacao_com_hora", 0) for row in ran)
            lines.append(f"{name[:33]:34}{config:16}{len(rows):>10}{len(rows) - len(ran):>9}{stuck:>12}{house:>8}{noted:>13}"
                         f"{percentile(seconds, 0.5):>7.1f}{percentile(seconds, 0.9):>7.1f}")
    lines += ["", "não chegou: conversas que não gravaram o pedido que o site gravaria com os mesmos gestos, naquele relógio.",
              "casa: mensagens com a frase da casa, do total. obs c/ hora: conversas em que a observação do pedido traz uma hora escrita.",
              "s p50 e s p90: segundos de relógio por mensagem da pessoa."]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--set", required=True)
    parser.add_argument("--stores", required=True, help="a pasta com a loja de cada dia: loja-AAAA-MM-DD.sqlite3")
    parser.add_argument("--out", required=True)
    parser.add_argument("--round", dest="round_name", default="relogio")
    parser.add_argument("--configs", default="flash:pensa")
    parser.add_argument("--review", default="flash:pensa")
    parser.add_argument("--second", default="pro:direto")
    parser.add_argument("--cap", type=float, default=1.0, help="o teto de gasto da rodada inteira")
    parser.add_argument("--workers", type=int, default=3, help="quantas conversas ao mesmo tempo (cada uma é um processo)")
    parser.add_argument("--only", default="")
    parser.add_argument("--dry", action="store_true")
    parser.add_argument("--script", action="store_true")
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    conversations = [one for one in json.loads(Path(args.set).read_text(encoding="utf-8")) if one["id"].startswith(tuple(args.only.split(",")))]
    names = [one["id"] for one in conversations]
    assert len(set(names)) == len(names) and not any(a != b and b.startswith(a) for a in names for b in names), "os ids têm de ser únicos, e nenhum o começo de outro"
    configs = ["roteiro"] if args.script else args.configs.split(",")
    share = max(0.05, 3 * args.cap / max(1, len(conversations)))        # o teto de uma conversa; quem segura a rodada é `spent`
    paid = [] if args.dry or args.script else ["--configs", args.configs, "--review", args.review, "--second", args.second, "--cap", f"{share:.2f}"]

    def run(numbered) -> tuple[dict, str, Path]:
        number, conversation = numbered
        clock, folder = conversation["relógio"], out / f"{number + 1:02d}"
        if paid and spent(out) >= args.cap:
            return conversation, "", folder                 # o teto da rodada: esta não rodou
        store = Path(args.stores) / f"loja-{clock.get('loja', clock['dia'])}.sqlite3"
        command = [sys.executable, "-m", "shopman.storefront.tests.conversation.p7", "--set", args.set, "--only", conversation["id"], "--db", str(store),
                   "--out", str(folder), "--round", f"{args.round_name}-{number + 1:02d}", *(["--dry"] if args.dry else ["--script"] if args.script else paid)]
        ran = subprocess.run(command, env={**os.environ, DAY_ENV: clock["dia"], HOUR_ENV: clock["hora"]}, capture_output=True, text=True, check=False)
        said = (ran.stdout + ran.stderr).replace(os.environ.get(KEY_ENV) or "\0", "***")       # a chave da IA nunca vai para arquivo
        (folder if folder.exists() else out).joinpath("saida.txt" if folder.exists() else f"saida-{number + 1:02d}.txt").write_text(said, encoding="utf-8")
        return conversation, ran.stdout.replace(os.environ.get(KEY_ENV) or "\0", "***"), folder

    began = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        ran = list(pool.map(run, enumerate(conversations)))
    if args.dry:
        for conversation, said, _folder in ran:
            kept = [line for line in said.splitlines() if line.startswith(KEEP)] or ["FALHA " + conversation["id"] + ": o ensaio não respondeu (veja saida-NN.txt)"]
            print(f"[{conversation['relógio']['nome']}; {conversation['relógio']['dia']} {conversation['relógio']['hora']}]\n  " + "\n  ".join(kept))
        return
    done, talks = [], []
    for conversation, _said, folder in ran:
        rows = json.loads((folder / "fechamento.json").read_text(encoding="utf-8")) if (folder / "fechamento.json").exists() else [
            {"conversa": conversation["id"], "config": config, "falas": [], "graves": [], "leves": [], "tecnica": "teto de gasto" if paid and spent(out) >= args.cap else "a conversa não rodou",
             "medidas": {"segundos_por_mensagem": [], "repeticao": [], "frase_da_casa": 0, "mensagens_da_casa": 0, "revisoes_cortadas": 0, "revisoes": 0, "usd_pico": 0.0}}
            for config in configs]
        clock = conversation["relógio"]
        done += [{**row, "relógio": clock["nome"], "relógio dia": clock["dia"], "relógio hora": clock["hora"], "loja": str(Path(args.stores) / f"loja-{clock.get('loja', clock['dia'])}.sqlite3")}
                 for row in rows]
        talks += [f"### {clock['nome']} ({clock['dia']}, {clock['hora']})\n" + (folder / "conversas.txt").read_text(encoding="utf-8")] if (folder / "conversas.txt").exists() else []
    from . import p7  # só o relatório: não liga o Django

    text = (f"{len(conversations)} conversas de {Path(args.set).name} x {len(configs)} configurações, cada uma no relógio dela; {time.time() - began:.0f} s"
            + ("" if not paid else f"; gasto US$ {spent(out):.4f} (teto {args.cap:.2f})") + "\n\n" + p7.report(done, configs) + "\n\n" + by_clock(done, configs))
    print(text)
    (out / "fechamento.txt").write_text(text + "\n", encoding="utf-8")
    (out / "conversas.txt").write_text("\n\n".join(talks) + "\n", encoding="utf-8")
    (out / "fechamento.json").write_text(json.dumps(done, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
