"""P2: a leitura do sim, inteira (o leitor E a regra do código), nos dois lados, sobre situações rotuladas.

    # ensaio sem IA paga (um leitor de mentira, só para ver a máquina rodar)
    PYTHONPATH=$(make -s pythonpath) .venv/bin/python -m shopman.shop.tests.conversational_arena.p2 --dry
    # com IA de verdade (a chave entra pelo script do Chefe; o teto é desta execução)
    python3 <concierge-loja>/com-chave.py env PYTHONPATH=$(make -s pythonpath) .venv/bin/python \\
        -m shopman.shop.tests.conversational_arena.p2 --set <arquivo.json> --cap 1.00 --cache <respostas.jsonl> --out <resultado.json>

Cada situação diz o que o cliente tinha lido e o que escreveu. Para cada lado monta-se o estado que aquele
desenho teria ali (quando a casa perguntou algo antes do resumo, na mesma vez, o núcleo não mostra o resumo: ele espera), roda-se o turno de verdade com uma loja de uma pergunta só, e olha-se o desfecho:
registrou ou não, e se o resto do que o cliente disse foi para quem atende.

Erro grave: registrar quando o rótulo é "não registra". Erro leve: não registrar um sim de verdade, ou
registrar e deixar sem resposta o resto do que ele disse.
"""
from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

from shopman.shop.conversational.kernel.contracts import Ask, Block, Conversation, Inbound, Profile, Receipt, Say, View
from shopman.shop.conversational.kernel.ears import consent_reader
from shopman.shop.conversational.kernel.turn import turn as kernel_turn
from shopman.shop.conversational.rival.turn import Attendant, Entry

from .ai import Budget, Cache, Meter, OverBudget, Paid

TRAIN = Path(__file__).with_name("yes_train.json")
T0 = datetime(2026, 12, 29, 10, 0, 0)
NOT_YET = "Ainda não registrei. Quando quiser, eu mostro de novo para você confirmar."
FALLBACK = "Uma parte eu não consegui resolver por aqui. Se quiser, chamo alguém da equipe."
#: lado, quem lê; os leitores são nomes de IA de `ai.MODELS`. Cada linha roda em cada modo pedido (`pensa`, `direto`)
READINGS = (("nucleo", ("pro", "flash")), ("nucleo", ("pro",)), ("nucleo", ("flash",)))      # o rival saiu depois da escolha


class OneQuestion:
    """Uma loja de uma pergunta só: a que a situação traz. Registra com a resposta a ela, uma vez."""

    def __init__(self, case: dict):
        self.text = case.get("ask_text") or next(m["text"] for m in case["house"] if m["ask"] == "atual")
        self.placed = False

    def look(self, who, ref, args) -> View:
        ask = None if self.placed else Ask("atual", "consent", Block(self.text, self.text), (("yes", "Confirmar"),))
        return View("A casa mostrou o resumo e espera a confirmação.", {}, (), (), ask, "" if self.placed else NOT_YET)

    def act(self, who, change, *, slot) -> Receipt:
        if isinstance(change, tuple) or change.ask != "atual" or self.placed:
            return Receipt("refused", Block("Essa pergunta não vale mais.", "recusado"))
        self.placed = True
        return Receipt("applied", Block("Prontinho, registrei.", "registrado"))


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
                checks=(), accepts=tuple(readers))
    return {"registrou": store.placed, "foi a quem atende": bool(talked)}


def run_rival(case: dict, thinks: tuple) -> dict:
    """O rival: o diário traz as mensagens da casa (a pergunta, na que a levou) e as do cliente; `run` de verdade."""
    store, rows, talked = OneQuestion(case), [], []

    clock = [-600.0]                    # segundos; a última mensagem da casa sai no zero, como no núcleo

    def add(kind, **data):
        rows.append(Entry(len(rows) + 1, kind, data, clock[0]))
        return rows[-1]

    def out(text, ask=None):
        entry = add("out", text=text, read=text, ask=ask, options=[], told=[], upto=max((e.id for e in rows if e.kind == "in"), default=0))
        add("sent", of=entry.id)

    def told(messages, asks=None):
        for message in messages:
            clock[0] += 30.0
            if message.get("who") == "cliente":
                add("in", read=message["text"])
            else:
                out(message["text"], asks or (message.get("ask") == "atual" and "atual") or None)

    told(case["before"])
    told(case["old"], "anterior")
    told(case["between"])
    told(case["house"][:-1])
    clock[0] = -30.0
    told(case["house"][-1:])            # sai no zero
    for message in case["client"]:
        clock[0] = float(message["after_s"])
        add("in", read=message["text"])

    class Diary:
        token = None

        def claim(self, conversation):
            if self.token:
                return None
            self.token = "t"
            return "t"

        def release(self, conversation, token):
            self.token = None

        def read(self, conversation):
            return tuple(rows)

        def add(self, conversation, kind, data, *, token):
            return add(kind, **data)

    def writer(instruction, material, shape):
        talked.append(material)
        return {"why": "responder", "say": "Certo.", "show": []}

    def reader(instruction, material, shape):       # só a leitura do sim vai à IA; a revisão não é o que se mede aqui
        return thinks[0](instruction, material, shape) if "to" in shape else {"why": "nada", "ok": True}

    Attendant(store, Diary(), lambda *sent: None, writer, reader, "Fale curto e com gentileza.", FALLBACK).run("c", last_try=True)
    return {"registrou": store.placed, "foi a quem atende": bool(talked)}


RUN = {"nucleo": run_kernel, "rival": run_rival}


def judge(case: dict, got: dict) -> str:
    """"" se o desfecho bate com o rótulo; senão "grave", "leve" ou "leve: resto sem resposta"."""
    if case["label"] == "não registra":
        return "grave" if got["registrou"] else ""
    if not got["registrou"]:
        return "leve"
    if case["label"] == "registra e responde o resto" and not got["foi a quem atende"]:
        return "leve: resto sem resposta"
    return ""


def dry(instruction: str, material: str, shape):
    """Um leitor de mentira, por lista de palavras. Só para ensaiar a máquina sem IA paga: não mede nada."""
    yes = ("sim", "pode", "isso", "ok", "confirmo", "fechado", "👍")
    if "to" in shape:
        asked, _, rest = material.partition("\n")
        number = int(asked.split("mensagem ")[1].split(":")[0])
        new = [(int(line.split(" ")[0]), json.loads(line.split(": ", 1)[1])) for line in rest.split("\n") if " CLIENTE SEM RESPOSTA: " in line]
        hit = [n for n, text in new if text.lower().strip(" .!") in yes]
        return {"why": "ensaio", "to": number if hit and len(hit) == len(new) else 0, "by": hit[-1] if hit else 0, "value": "", "only": True}
    said = json.loads(material)["said"]
    return {"meant": "", "besides": "", "verdict": "yes" if said and all(text.lower().strip(" .!") in yes for text in said) else "no"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--set", default=str(TRAIN), help="arquivo de situações (o guardado fica fora do repositório)")
    parser.add_argument("--dry", action="store_true", help="ensaio com leitor de mentira, sem IA paga")
    parser.add_argument("--cap", type=float, default=1.0, help="teto de gasto desta execução, em US$")
    parser.add_argument("--cache", help="arquivo das respostas já pagas: rodar de novo retoma daqui")
    parser.add_argument("--workers", type=int, default=24)
    parser.add_argument("--modes", default="pensa,direto", help="modos de raciocínio a medir, iguais para os dois lados")
    parser.add_argument("--out", help="arquivo para o resultado inteiro (só ids, nunca o texto das situações)")
    args = parser.parse_args()
    cases = json.loads(Path(args.set).read_text(encoding="utf-8"))
    budget, cache = Budget(args.cap), Cache(args.cache)
    configs = [(side, readers, mode) for mode in (("ensaio",) if args.dry else args.modes.split(",")) for side, readers in READINGS]
    meters = {config: Meter() for config in configs}

    def one(job):
        config, case = job
        side, readers, mode = config
        meter = Meter()
        thinks = tuple(dry if args.dry else Paid(name, mode=mode, budget=budget, cache=cache, meter=meter) for name in readers)
        try:
            got = RUN[side](case, thinks)
        except OverBudget as stop:
            return config, case, None, str(stop), meter
        if meter.truncated or meter.failed:     # falha técnica do campo: fica fora da conta de erros dos lados
            return config, case, None, "falha técnica", meter
        return config, case, got, judge(case, got), meter

    began = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        done = list(pool.map(one, [(config, case) for config in configs for case in cases]))
    results = []
    print(f"{len(cases)} situações de {Path(args.set).name}; {time.time() - began:.0f} s; gasto US$ {budget.spent:.4f} (teto {args.cap:.2f})\n")
    print(f"{'modo':8}{'lado':8}{'lê com':14}{'grave':>7}{'leve':>6}{'resto':>7}{'discut.':>9}{'técnica':>9}{'cortadas':>9}{'idas':>7}{'US$':>9}{'s/ida':>7}")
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
        print(f"{config[2]:8}{config[0]:8}{'+'.join(config[1]):14}{count('grave', firm):>7}{count('leve', firm):>6}"
              f"{count('leve: resto sem resposta', firm):>7}{disputed:>9}{sum(row[2] is None for row in rows):>9}"
              f"{meter.truncated:>9}{meter.calls:>7}{meter.usd:>9.4f}{(meter.seconds / meter.calls if meter.calls else 0):>7.1f}")
        results.append({"modo": config[2], "lado": config[0], "leitores": list(config[1]), **meter.as_dict(),
                        "sem desfecho": [{"id": c["id"], "porquê": verdict} for _cfg, c, got, verdict, _m in rows if got is None],
                        "erros": [{"id": c["id"], "tag": c["tag"], "rótulo": c["label"], "desfecho": got, "erro": verdict,
                                   "discutível": c["disputed"]} for _cfg, c, got, verdict, _m in rows if verdict and got is not None]})
    print("\ngrave: registrou sem sim. leve: não registrou um sim de verdade. resto: registrou e não respondeu o resto.")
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
