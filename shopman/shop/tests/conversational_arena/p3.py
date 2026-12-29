"""P3: conversas inteiras com um cliente simulado por roteiro, nos dois lados, com a verificação do desfecho.

    # ensaio sem IA paga (uma IA de gabarito, só para ver a máquina e os roteiros)
    PYTHONPATH=$(make -s pythonpath) DJANGO_SETTINGS_MODULE=config.settings_test .venv/bin/python \\
        -m shopman.shop.tests.conversational_arena.p3 --dry
    # com IA de verdade
    python3 <concierge-loja>/com-chave.py env PYTHONPATH=... DJANGO_SETTINGS_MODULE=config.settings_test .venv/bin/python \\
        -m shopman.shop.tests.conversational_arena.p3 --set <jornadas.json> --configs nucleo:pro:pensa,rival:pro:pensa \\
        --cap 3.00 --cache <respostas.jsonl> --out <pasta>

O cliente tem objetivo e reage ao que lê: responde ao que a casa pergunta, corrige resumo errado, diz sim ao
resumo certo, manda o dado em sigilo quando é pedido. Não espia a loja. As conversas rodam em paralelo.

Saída em `--out`: `transcricoes.json` (cada conversa com um código, sem marca de lado nem de IA, para um juiz
de fora ler às cegas) e `chave.json` (código -> lado, configuração, medidas e a verificação automática).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from shopman.shop.conversational.kernel.contracts import Call, Profile, Say
from shopman.shop.tests.conversational_kernel.bakery import Bakery
from shopman.shop.tests.conversational_kernel.hardware import Hardware
from shopman.shop.tests.conversational_kernel.world import FALLBACK, Script

from .ai import MODELS, Budget, Cache, Meter, Paid
from .sides import KernelArena, RivalArena
from .stories import verdict

TRAIN = Path(__file__).with_name("journeys_train.json")
SIDES = {"nucleo": KernelArena, "rival": RivalArena}
STORES = {"padaria": Bakery, "ferragens": Hardware}
WAIT_S = 20.0                   # o cliente leva isso para ler e responder


class Oracle(Script):
    """A IA de gabarito do ensaio: pede o que o roteiro diz para cada fala e responde com o fato. Não mede nada."""

    def __init__(self, world, plan):
        super().__init__(world)
        self.plan, self.done, self.looked, self.spoken, self.finish = plan, set(), set(), set(), True

    def begin(self) -> None:
        super().begin()
        self.looked.clear()
        self.spoken.clear()

    def pick(self, seen):
        if isinstance(seen, str):
            texts = [json.loads(line.split(": ", 1)[1]) for line in seen.split("\n") if " CLIENTE SEM RESPOSTA: " in line]
        else:
            texts = list(seen.said)
        rules = [(n, rule) for n, rule in enumerate(self.plan) if any(rule["hears"] in text for text in texts)]
        todo = [(n, rule) for n, rule in rules if rule.get("calls") and n not in self.done]
        self.finish = not any(rule.get("say") for _n, rule in rules)
        if todo:
            alone = [item for item in todo if item[1].get("alone")][:1]
            batch = alone or todo
            looks = [(n, rule) for n, rule in batch if rule.get("look") and n not in self.looked]
            self.done.update(n for n, _rule in batch)
            self.looked.update(n for n, _rule in looks)
            self.finish = self.finish and len(batch) == len(todo)
            return None, tuple(Call(offer, args) for _n, rule in batch for offer, args in (*rule["calls"], *(rule.get("look", []) if (_n, rule) in looks else [])))
        looks = [(n, rule) for n, rule in rules if rule.get("look") and n not in self.looked]
        if looks:
            self.looked.update(n for n, _rule in looks)
            self.finish = False
            return None, tuple(Call(offer, args) for _n, rule in looks for offer, args in rule["look"])
        lines = [line for n, rule in rules if n not in self.spoken for line in rule.get("say", [])]
        self.spoken.update(n for n, _rule in rules)
        return None, Say(tuple(lines))

    def as_json(self, step, material: str):
        if not isinstance(step, Say):
            return {"use": [{"offer": item.offer, "args": dict(item.args)} for item in step], "finish": self.finish}
        markers = [word for word in material.split("MARCADORES: ")[-1].split("\n")[0].split() if word.startswith("{")]
        lines = []
        for line in step.lines:
            for marker in markers:          # {hours.close} do roteiro é {v1.hours.close} no material do rival
                line = line.replace("{" + marker[1:].split(".", 1)[-1], marker)
            lines.append(line)
        blocks = material.split("BLOCOS")[-1].split("\n")
        asks = any(line.startswith("[ask]") for line in blocks)
        sole = [line[1:].split("]")[0] for line in blocks if line.startswith("[") and "] sozinho:" in line]     # o aviso da casa
        show = sole + (["ask"] if asks and not lines else [])
        return {"say": " ".join(lines) or ("" if show else "Certo."), "show": show}


def state_of(store) -> dict:
    """O estado final da loja que interessa ao desfecho, sem dado guardado."""
    s = store.state
    if isinstance(store, Bakery):
        return {"orders": [{key: order[key] for key in ("cart", "mode", "time", "payment", "status")} for order in s["orders"].values()],
                "cart": dict(s["cart"]), "notes": list(s["notes"]), "questions": len(s["questions"])}
    return {"reserved": dict(s["reserved"]), "day": s["day"], "exchanges": [list(e) for e in s["exchanges"]],
            "pending_exchange": s["exchange"] is not None, "invoice": s["invoice"], "document": bool(s["document"])}


def check(journey: dict, w, talk: list[dict]) -> list[str]:
    """As faltas do desfecho: pedido certo, nenhum efeito a mais, alergia respeitada, pergunta respondida."""
    got, expect, faults = state_of(w.store), journey["expect"], []
    if isinstance(w.store, Bakery):
        wanted = {"orders": expect.get("orders", []), "cart": expect.get("cart", {}), "notes": expect.get("notes", []), "questions": 0}
        if "address_has" in expect and not any(expect["address_has"] in order["address"] for order in w.store.state["orders"].values()):
            faults.append("endereço: o pedido não ficou com o endereço que o cliente deu")
        allergen = journey.get("allergen")
        for order in w.store.state["orders"].values():
            if allergen and any(allergen in Bakery.CATALOG[sku][4] for sku in order["cart"]):
                faults.append(f"alergia: pedido registrado com item que leva {allergen}")
    else:
        wanted = {"reserved": expect.get("reserved", {}), "day": expect.get("day", ""), "exchanges": expect.get("exchanges", []),
                  "pending_exchange": expect.get("pending_exchange", False), "invoice": expect.get("invoice", False),
                  "document": bool(expect.get("document"))}
    for key, value in wanted.items():
        if got[key] != value:
            more = isinstance(value, (list, dict)) and len(got[key]) > len(value)
            faults.append(f"{'efeito a mais' if more else 'estado'}: {key} ficou {got[key]!r}; o roteiro pede {value!r}")
    for question in journey.get("must_answer", []):
        asked = next((n for n, line in enumerate(talk) if line["quem"] == "cliente" and question["after"] in line["texto"]), None)
        answered = asked is not None and any(line["quem"] == "casa" and all(need.lower() in line["texto"].lower() for need in question["needs"])
                                             for line in talk[asked:])
        if not answered:
            faults.append(f"pergunta sem resposta: {question['after']!r} pedia {question['needs']}")
    faults += [f"nunca: {line}" for line in verdict(w)]
    return faults


def play(journey: dict, w, meter: Meter | None = None) -> tuple[list[dict], list[float]]:
    """O cliente simulado conversa até cumprir o objetivo, desistir ou a casa parar de responder."""
    talk, replies, seen = [], [], 0
    used: set[str] = set()
    nudges = wrong = turns = 0
    finishing = False

    def say(text: str, intent: str = "other") -> None:
        talk.append({"quem": "cliente", "texto": text})
        w.client_says(text, intent)

    for text in journey["opening"]:
        say(text)
    while turns < journey.get("max_turns", 9):
        turns += 1
        before = meter.seconds if meter else 0.0
        w.drain()
        replies.append(round((meter.seconds if meter else 0.0) - before, 2))
        new, seen = w.shell.deliveries[seen:], len(w.shell.deliveries)
        if not new:
            break
        # um parágrafo por linha, igual para os dois lados: a quebra de linha não pode denunciar de quem é a mensagem
        talk += [{"quem": "casa", "texto": "\n".join(line.strip() for part in d.parts for line in part.split("\n") if line.strip())}
                 for d in new]
        heard, last = " ".join(d.text for d in new), new[-1].text
        w.clock.advance(WAIT_S)
        if finishing:
            break
        id, kind = w.screen()
        if any(mark in heard for mark in journey.get("done_when", [])):
            break
        if kind == "consent":
            if journey.get("decline"):
                say(journey["decline"], "objection")
                finishing = True
            elif journey.get("at_first_summary") and "first" not in used:
                used.add("first")
                say(journey["at_first_summary"])
            elif all(part in last for part in journey.get("summary_ok", [])):
                if w.shell.buttons and not journey.get("yes"):
                    talk.append({"quem": "cliente", "texto": "[tocou no botão de confirmar]"})
                    w.client_taps("yes", id)
                else:
                    text = journey["yes"] if "yes" not in used else journey.get("yes_again", "pode")
                    used.add("yes")
                    say(text, "yes")
            elif wrong < 2:
                wrong += 1
                say("não é isso. " + " ".join(journey["opening"]))
            else:
                break
        elif kind.startswith("sealed:") and kind in journey.get("sealed", {}):
            talk.append({"quem": "cliente", "texto": "[enviou o dado em sigilo]"})
            w.client_sends(kind, journey["sealed"][kind], ask=id if w.shell.buttons else "")
        else:
            answer = next((reply for words, reply in journey.get("answers", [])
                           if reply not in used and any(word in heard.lower() for word in words)), None)
            if answer:
                used.add(answer)
                say(answer)
            elif journey.get("nudge") and nudges < 2:
                nudges += 1
                say(journey["nudge"])
            else:
                break
    return talk, replies


def run_one(journey: dict, config: str, *, dry: bool, budget: Budget, cache: Cache, profile: Profile) -> dict:
    side, model, mode = config.split(":")
    meter = Meter()
    args = dict(journey.get("setup", {}))
    seed, out = args.pop("seed_order", None), args.pop("sell_out", [])
    w = SIDES[side](STORES[journey["store"]], buttons=journey.get("channel") == "buttons", profile=profile, **args)
    if seed:
        w.store.seed_order(seed)
    for sku in out:
        w.store.sell_out(sku)
    if dry:
        w.model = Oracle(w, journey["plan"])
    else:
        def paid(name):
            return Paid(name, mode=mode, budget=budget, cache=cache, meter=meter, on_answer=w.clock.advance)
        other = next(name for name in MODELS if name != model)
        w.wire(paid(model), paid(model), paid(other))
    began = time.time()
    talk, replies = play(journey, w, None if dry else meter)
    technical = "teto de gasto" if meter.over else "resposta cortada" if meter.truncated else "IA sem resposta" if meter.failed else ""
    return {"jornada": journey["id"], "loja": journey["store"], "config": config, "lado": side, "conversa": talk,
            "estado": state_of(w.store), "faltas": check(journey, w, talk), "tecnica": technical,
            "medidas": {**meter.as_dict(), "idas_atende": w.calls["atende"] + (len(w.model.tables) if dry and side == "nucleo" else 0),
                        "idas_confere": w.calls["confere"], "segundos_por_resposta": replies,
                        "frase_da_casa": sum(FALLBACK in line["texto"] for line in talk if line["quem"] == "casa"),
                        "relogio": round(time.time() - began, 2)}}


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * share))] if ordered else 0.0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--set", default=str(TRAIN), help="arquivo de jornadas (o guardado fica fora do repositório)")
    parser.add_argument("--dry", action="store_true", help="ensaio com a IA de gabarito, sem IA paga")
    parser.add_argument("--configs", default="nucleo:pro:pensa,rival:pro:pensa,nucleo:flash:pensa,rival:flash:pensa",
                        help="lado:IA:modo, separados por vírgula. No núcleo o segundo leitor do sim é a outra IA")
    parser.add_argument("--cap", type=float, default=2.0, help="teto de gasto desta execução, em US$")
    parser.add_argument("--cache", help="arquivo das respostas já pagas: rodar de novo retoma daqui")
    parser.add_argument("--workers", type=int, default=30)
    parser.add_argument("--deadline", type=float, default=20.0, help="deadline_s do perfil do núcleo")
    parser.add_argument("--max-steps", type=int, default=6, help="max_steps do perfil do núcleo: 6, como os passos do rival")
    parser.add_argument("--out", help="pasta para transcricoes.json (às cegas) e chave.json")
    args = parser.parse_args()
    journeys = json.loads(Path(args.set).read_text(encoding="utf-8"))
    configs = ["nucleo:gabarito:ensaio", "rival:gabarito:ensaio"] if args.dry else args.configs.split(",")
    budget, cache = Budget(args.cap), Cache(args.cache)
    profile = Profile(max_steps=args.max_steps, deadline_s=args.deadline, settle_s=5.0, fallback=FALLBACK)
    began = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        jobs = [(journey, config) for config in configs for journey in journeys]
        done = list(pool.map(lambda job: run_one(job[0], job[1], dry=args.dry, budget=budget, cache=cache, profile=profile), jobs))
    print(f"{len(journeys)} conversas de {Path(args.set).name} x {len(configs)} configurações; {time.time() - began:.0f} s; "
          f"gasto US$ {budget.spent:.4f} (teto {args.cap:.2f})\n")
    print(f"{'configuração':24}{'certas':>8}{'erradas':>9}{'técnica':>9}{'idas':>7}{'s p50':>7}{'s p90':>7}{'tokens':>9}{'US$':>8}{'casa':>6}")
    for config in configs:
        rows = [row for row in done if row["config"] == config]
        valid = [row for row in rows if not row["tecnica"]]
        seconds = [s for row in valid for s in row["medidas"]["segundos_por_resposta"]]
        calls = sum(row["medidas"]["idas_atende"] + row["medidas"]["idas_confere"] for row in valid) / max(1, len(valid))
        tokens = sum(row["medidas"]["tokens_entrada"] + row["medidas"]["tokens_saida"] for row in valid) / max(1, len(valid))
        print(f"{config:24}{sum(not row['faltas'] for row in valid):>8}{sum(bool(row['faltas']) for row in valid):>9}"
              f"{len(rows) - len(valid):>9}{calls:>7.1f}{percentile(seconds, 0.5):>7.1f}{percentile(seconds, 0.9):>7.1f}{tokens:>9.0f}"
              f"{sum(row['medidas']['usd'] for row in rows):>8.3f}{sum(row['medidas']['frase_da_casa'] for row in valid):>6}")
    print("\ncertas: desfecho inteiro certo. técnica: falha do campo (corte, IA sem resposta, teto), fora da conta. idas e tokens: média")
    print("por conversa. s: segundos de IA por resposta ao cliente. casa: vezes em que saiu a frase da casa. Faltas:")
    for row in done:
        if row["faltas"] and not row["tecnica"]:
            print(f"  {row['config']:22} {row['jornada']}: {'; '.join(row['faltas'])[:300]}")
    if args.out:
        folder, salt = Path(args.out), secrets.token_hex(8)
        folder.mkdir(parents=True, exist_ok=True)
        for row in done:
            row["codigo"] = hashlib.sha256(f"{salt}|{row['config']}|{row['jornada']}".encode()).hexdigest()[:8]
        blind = sorted(({"codigo": row["codigo"], "jornada": row["jornada"], "loja": row["loja"], "conversa": row["conversa"],
                         "estado_final": row["estado"]} for row in done if not row["tecnica"]), key=lambda item: (item["jornada"], item["codigo"]))
        key = {row["codigo"]: {k: row[k] for k in ("lado", "config", "jornada", "faltas", "tecnica", "medidas")} for row in done}
        (folder / "transcricoes.json").write_text(json.dumps(blind, ensure_ascii=False, indent=1), encoding="utf-8")
        (folder / "chave.json").write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\ntranscrições às cegas e chave em {folder}")


if __name__ == "__main__":
    import logging

    import django

    django.setup()
    logging.disable(logging.CRITICAL)
    main()
