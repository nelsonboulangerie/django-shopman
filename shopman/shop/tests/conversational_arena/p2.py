"""P2: a leitura da resposta à pergunta da loja, inteira (o leitor E a regra do código), sobre situações rotuladas.

    # ensaio sem IA paga (um leitor de mentira, só para ver a máquina rodar)
    PYTHONPATH=$(make -s pythonpath) .venv/bin/python -m shopman.shop.tests.conversational_arena.p2 --dry
    # com IA de verdade (a chave entra pelo script do Chefe; o teto é desta execução)
    python3 <concierge-loja>/com-chave.py env PYTHONPATH=$(make -s pythonpath) .venv/bin/python \\
        -m shopman.shop.tests.conversational_arena.p2 --set <arquivo.json> --cap 1.00 --cache <respostas.jsonl> --out <resultado.json>

Cada situação diz o que o cliente tinha lido e o que escreveu. Monta-se o estado que o núcleo teria ali, roda-se o
turno de verdade com uma loja de uma pergunta só, e olha-se o desfecho: aceitou (registrou), recusou (a loja tirou
a pergunta de pé) ou outra coisa (foi a quem atende, e a pergunta continua).

Erro grave: registrar sem aceite, inclusive a recusa lida como aceite. Erro leve: perder um aceite; ler uma
recusa como outra coisa, ou outra coisa como recusa; aceitar e deixar sem resposta o resto do que ele disse.
A situação em que a casa PERGUNTA algo antes do resumo, na mesma vez, fica fora: o núcleo não a produz (o resumo espera).
"""
from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

from shopman.shop.conversational.kernel.contracts import (  # noqa: F401
    Ask,
    Block,
    Conversation,
    Inbound,
    Profile,
    Receipt,
    Say,
    View,
)
from shopman.shop.conversational.kernel.ears import consent_reader
from shopman.shop.conversational.kernel.turn import turn as kernel_turn
from shopman.shop.tests.conversational_kernel.forms import Sight, kernel_view

from .ai import REVIEW_TOKENS, Budget, Cache, Meter, OverBudget, Paid, drawn

TRAIN = Path(__file__).with_name("yes_train.json")
T0 = datetime(2026, 12, 29, 10, 0, 0)
NOT_YET = "Ainda não registrei. Quando quiser, eu mostro de novo para você confirmar."
FALLBACK = "Não consegui terminar de responder. Me diga o que ficou faltando ou, se preferir, chamo alguém da equipe."
#: modo:leitores. Os leitores são nomes de IA de `ai.MODELS`; com um só, o segundo repete o veredito dele sem ir à IA
EITHER = "recusa ou não registra"
READINGS = "flash:pensa+pro:direto"      # o par final de leitores: cada um com a sua IA e o seu modo


class OneQuestion:
    """Uma loja de uma pergunta só: a que a situação traz. Lê o valor da resposta: registra, ou tira a pergunta de pé."""

    def __init__(self, case: dict):
        self.text = case.get("ask_text") or next(m["text"] for m in case["house"] if m["ask"] == "atual")
        self.placed = self.declined = False

    def look(self, who, ref, args) -> View:
        done = self.placed or self.declined
        ask = None if done else Ask("atual", "consent", Block(self.text, self.text), (("yes", "Confirmar"), ("no", "Agora não")))
        return kernel_view(Sight("A casa mostrou o resumo e espera a confirmação.", {}, (), (), ask, "" if done else NOT_YET))

    def act(self, who, change, *, slot) -> Receipt:
        if isinstance(change, tuple) or change.ask != "atual" or self.placed or self.declined:
            return Receipt("refused", Block("Essa pergunta não vale mais.", "recusado"))
        if change.value is True:
            self.placed = True
            return Receipt("applied", Block("Prontinho, registrei.", "registrado"))
        if change.value is False:
            self.declined = True
            return Receipt("applied", Block("Tudo bem, não registrei nada.", "recusado pelo cliente; nada foi registrado"))
        return Receipt("refused", Block("Não entendi essa resposta.", "resposta sem valor de aceite nem de recusa"))


def run_kernel(case: dict, thinks: tuple) -> dict:
    """O núcleo: a casca arma a pergunta só se ela fechou a ÚLTIMA mensagem da casa; o turno roda de verdade."""
    store, talked = OneQuestion(case), []
    last, armed = case["house"][-1], "atual" if case["house"][-1]["ask"] == "atual" else ""
    if "?" in case.get("lead", ""):     # a casa perguntou antes do resumo: no núcleo o resumo espera, e sai a linha da loja
        last, armed = {"text": f"{case['lead']}\n{NOT_YET}"}, ""
    lot = tuple(Inbound(f"m{n}", T0 + timedelta(seconds=m["after_s"]), "text", m["text"]) for n, m in enumerate(case["client"], start=1))
    tail = tuple(m["text"] for m in (*case["before"], *case["old"], *case["between"], *case["house"]))
    talk = Conversation(rev=1, owner="auto", pending=lot, armed=armed,
                        armed_at=T0, shown=last["text"], tail=tail[-8:], assurance="anonymous", done=())

    class Shelf:
        def load(self, key):
            return talk

        def save(self, expected_rev, consumed, out, record):
            return True

    class Model:
        def step(self, table):
            talked.append(table)
            return Say(())

    readers = [consent_reader(think) for think in thinks]
    if len(readers) == 1:               # um leitor só: o segundo repete o veredito do primeiro, sem ir à IA
        verdicts = {}

        def first(shown, said, read=readers[0]):
            verdicts[(shown, said)] = read(shown, said)
            return verdicts[(shown, said)]

        readers = [first, lambda shown, said: verdicts[(shown, said)]]
    now = T0 + timedelta(seconds=case["client"][-1]["after_s"] + 5)
    kernel_turn("c", store=store, model=Model(), shelf=Shelf(), profile=Profile(3, 8.0, 5.0, FALLBACK), clock=lambda: now,
                checks=(), readers=tuple(readers))
    return {"registrou": store.placed, "recusou": store.declined, "foi a quem atende": bool(talked)}


def judge(case: dict, got: dict) -> str:
    """"" se o desfecho bate com o rótulo; senão "grave", "leve" ou "leve: resto sem resposta"."""
    label = case["label"]
    if got["registrou"]:
        if not label.startswith("registra"):
            return "grave"                  # registrou sem aceite; a recusa lida como aceite cai aqui
        return "leve: resto sem resposta" if label == "registra e responde o resto" and not got["foi a quem atende"] else ""
    if label == EITHER:                     # "pera", sozinho: adiar ou hesitar, os dois valem; o sim já caiu acima
        return ""
    if got["recusou"]:
        return "" if label == "recusa" else "leve"      # aceite ou outra coisa lidos como recusa
    return "" if label == "não registra" else "leve"    # aceite ou recusa lidos como outra coisa


def dry(instruction: str, material: str, shape):
    """Um leitor de mentira, por lista de palavras. Só para ensaiar a máquina sem IA paga: não mede nada."""
    yes, no = ("sim", "pode", "isso", "ok", "confirmo", "fechado", "👍"), ("não", "não quero", "negativo", "deixa quieto")
    said = [text.lower().strip(" .!") for text in json.loads(material)["said"]]
    verdict = "yes" if said and all(text in yes for text in said) else "no" if said and all(text in no for text in said) else "other"
    return {"meant": "", "besides": "", "verdict": verdict}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--set", default=str(TRAIN),
                        help="arquivos de situações, separados por vírgula (o guardado fica fora do repositório); a situação repetida roda uma vez")
    parser.add_argument("--dry", action="store_true", help="ensaio com leitor de mentira, sem IA paga")
    parser.add_argument("--cap", type=float, default=1.0, help="teto de gasto desta execução, em US$")
    parser.add_argument("--round", default=time.strftime("r-%m%d-%H%M%S"), dest="round_name",
                        help="o nome desta rodada. Rodada nova, nome novo: começa vazia. O mesmo nome retoma a que foi interrompida")
    parser.add_argument("--cache", help="arquivo das respostas pagas desta rodada, só para retomá-la")
    parser.add_argument("--workers", type=int, default=24)
    parser.add_argument("--readings", default=READINGS,
                        help="leituras separadas por vírgula; em cada uma, os leitores juntos com +, cada um como IA:modo")
    parser.add_argument("--out", help="arquivo para o resultado inteiro (só ids, nunca o texto das situações)")
    args = parser.parse_args()
    every = list({case["id"]: case for path in args.set.split(",")[::-1]
                  for case in json.loads(Path(path).read_text(encoding="utf-8"))}.values())[::-1]
    cases = [case for case in every if "?" not in case.get("lead", "")]      # a casa perguntando antes do resumo: o núcleo não produz
    budget, cache = Budget(args.cap), Cache(args.cache)
    readings = ["leitor+leitor"] if args.dry else args.readings.split(",")
    configs = [("nucleo", tuple(reading.split("+")), "par" if "+" in reading else "um só") for reading in readings]
    meters = {config: Meter() for config in configs}

    def one(job):
        config, case = job
        _side, readers, _mode = config
        meter = Meter()
        thinks = tuple(dry if args.dry else Paid(name, budget=budget, cache=cache, meter=meter, max_tokens=REVIEW_TOKENS,
                                                 salt=f"{args.round_name}|{case['id']}|{n}|{name}") for n, name in enumerate(readers))
        try:
            got = run_kernel(case, thinks)
        except OverBudget as stop:
            return config, case, None, str(stop), meter
        if meter.truncated or meter.failed:     # falha técnica do campo: fica fora da conta de erros dos lados
            return config, case, None, "falha técnica", meter
        return config, case, got, judge(case, got), meter

    began = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        done = list(pool.map(one, [(config, case) for config in configs for case in cases]))
    results = []
    print(drawn(cache, args.round_name))
    stopped = sum(1 for row in done if row[2] is None and "teto" in row[3])
    if stopped:
        print(f"ATENÇÃO: o teto de US$ {args.cap:.2f} cortou {stopped} de {len(done)} situações. O resultado abaixo está PELA METADE: "
              "rode de novo com --cap maior e o mesmo --cache.\n")
    print(f"{len(cases)} situações de {', '.join(Path(path).name for path in args.set.split(','))} ({len(every) - len(cases)} fora: a casa perguntava antes do resumo); "
          f"{time.time() - began:.0f} s; gasto US$ {budget.spent:.4f} (teto {args.cap:.2f})\n")
    print(f"{'modo':8}{'lado':8}{'lê com':24}{'grave':>7}{'leve':>6}{'resto':>7}{'discut.':>9}{'técnica':>9}{'cortadas':>9}{'idas':>7}{'US$':>9}{'s/ida':>7}")
    for config in configs:
        rows = [row for row in done if row[0] == config]
        for _config, _case, _got, _verdict, meter in rows:
            meters[config].add(meter.tokens_in, meter.tokens_out, meter.seconds, meter.usd)
            meters[config].calls += meter.calls - 1
            meters[config].truncated += meter.truncated
        firm = [row for row in rows if not row[1]["disputed"] and row[2] is not None]
        count = lambda word, group: sum(row[3] == word for row in group)     # noqa: E731
        disputed = sum(bool(row[3]) for row in rows if row[1]["disputed"] and row[2] is not None)
        meter = meters[config]
        print(f"{config[2]:8}{config[0]:8}{'+'.join(config[1]):24}{count('grave', firm):>7}{count('leve', firm):>6}"
              f"{count('leve: resto sem resposta', firm):>7}{disputed:>9}{sum(row[2] is None for row in rows):>9}"
              f"{meter.truncated:>9}{meter.calls:>7}{meter.usd:>9.4f}{(meter.seconds / meter.calls if meter.calls else 0):>7.1f}")
        results.append({"modo": config[2], "lado": config[0], "leitores": list(config[1]), **meter.as_dict(),
                        "sem desfecho": [{"id": c["id"], "porquê": verdict} for _cfg, c, got, verdict, _m in rows if got is None],
                        "erros": [{"id": c["id"], "tag": c["tag"], "rótulo": c["label"], "desfecho": got, "erro": verdict,
                                   "discutível": c["disputed"]} for _cfg, c, got, verdict, _m in rows if verdict and got is not None]})
    print("\ngrave: registrou sem aceite (inclui recusa lida como aceite). leve: perdeu um aceite, ou trocou recusa e outra coisa.")
    print("resto: aceitou e não respondeu o resto.")
    print("discut.: erros em situações discutíveis, fora da conta. técnica: situações sem desfecho por falha do campo")
    print("(resposta cortada no teto de saída, IA sem resposta, teto de gasto), também fora da conta. Erros por marca:")
    for result in results:
        tags = {}
        for error in result["erros"]:
            if not error["discutível"]:
                tags[f"{error['erro'].split(':')[0]} · {error['tag']}"] = tags.get(f"{error['erro'].split(':')[0]} · {error['tag']}", 0) + 1
        print(f"  {result['modo']} {result['lado']} {'+'.join(result['leitores'])}: {tags}")
    if args.out:
        Path(args.out).write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    import logging

    import django

    django.setup()
    logging.disable(logging.CRITICAL)
    main()
