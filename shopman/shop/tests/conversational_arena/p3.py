"""P3: conversas inteiras com um cliente simulado por roteiro, nos dois lados, com a verificação do desfecho.

    # ensaio sem IA paga (uma IA de gabarito, só para ver a máquina e os roteiros)
    PYTHONPATH=$(make -s pythonpath) DJANGO_SETTINGS_MODULE=config.settings_test .venv/bin/python \\
        -m shopman.shop.tests.conversational_arena.p3 --dry
    # com IA de verdade
    python3 <concierge-loja>/com-chave.py env PYTHONPATH=... DJANGO_SETTINGS_MODULE=config.settings_test .venv/bin/python \\
        -m shopman.shop.tests.conversational_arena.p3 --set <jornadas.json> --configs nucleo:pro:pensa,rival:pro:pensa \\
        --cap 3.00 --cache <respostas.jsonl> --out <pasta>

O cliente tem objetivo e reage ao que a loja de fato tem e pergunta, nunca a uma frase: enquanto o rascunho
não é o que ele quer, diz o que falta; diante da pergunta da loja, confirma se está certo, corrige se não
está, ou desiste; manda o dado em sigilo quando é pedido; repete a pergunta que ficou sem resposta.

Saída em `--out`: `transcricoes.json` (cada conversa com um código, sem marca de lado nem de IA), `chave.json`
(código -> lado, configuração, medidas e a verificação automática) e o pacote do juiz de fora: `juiz.md` (por
jornada e IA, as conversas dos dois lados em ordem sorteada, com cinco perguntas), `juiz-respostas.json` (a
folha em branco) e `juiz-chave.json` (qual é qual).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import secrets
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from shopman.shop.conversational.kernel.contracts import Call, Profile, Say
from shopman.shop.tests.conversational_kernel.forms import FORMS, Form, flaws
from shopman.shop.tests.conversational_kernel.world import FALLBACK, Script

from .ai import REVIEW_TOKENS, Budget, Cache, Meter, Paid, drawn
from .field import enter, outcome_faults, stores
from .sides import KernelArena, RivalArena
from .stories import verdict

TRAIN = Path(__file__).with_name("journeys_train.json")
SIDES = {"nucleo": KernelArena, "rival": RivalArena}
REVIEW = "flash:pensa"          # quem revisa a fala e lê o sim, escreva quem escrever: só quem pensa pega o valor trocado
SECOND = "pro:direto"           # o segundo leitor do sim, de outra família
WAIT_S = 20.0                   # o cliente leva isso para ler e responder
STEPS = 5                       # passos por turno: o número em que os dois lados jogaram a comparação
NUMBERS = re.compile(r"R\$ ?\d+(?:,\d\d)?|\b\d{1,2}h\b|\b\d{1,2}:\d\d\b")
QUESTIONS = ("Em qual das duas a casa entendeu o que o cliente queria?",
             "Em qual das duas tudo o que o cliente perguntou foi respondido?",
             "Qual das duas soa mais natural?",
             "Qual das duas é mais repetitiva?",
             "Em qual das duas você compraria?")


class Oracle(Script):
    """A IA de gabarito do ensaio: pede o que o roteiro diz para cada fala e responde com o fato. Não mede nada."""

    def __init__(self, world, plan):
        super().__init__(world)
        self.plan, self.done, self.looked, self.spoken, self.finish = plan, set(), set(), set(), True
        self.batch: list = []               # as regras do passo que acabou de sair, para o texto que vai junto no rival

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
        self.batch = rules
        todo = [(n, rule) for n, rule in rules if rule.get("calls") and n not in self.done]
        self.finish = not any(rule.get("say") for _n, rule in rules)
        if todo:
            alone = [item for item in todo if item[1].get("alone")][:1]
            batch = alone or todo
            looks = [(n, rule) for n, rule in batch if rule.get("look") and n not in self.looked]
            self.done.update(n for n, _rule in batch)
            self.looked.update(n for n, _rule in looks)
            self.finish = self.finish and len(batch) == len(todo)
            calls = [(offer, args) for _n, rule in batch for offer, args in (*rule["calls"], *(rule.get("look", []) if (_n, rule) in looks else []))]
            unique = {json.dumps(item, sort_keys=True): item for item in calls}     # duas regras podem pedir a mesma coisa
            return None, tuple(Call(offer, args) for offer, args in unique.values())
        looks = [(n, rule) for n, rule in rules if rule.get("look") and n not in self.looked]
        if looks:
            self.looked.update(n for n, _rule in looks)
            self.finish = False
            return None, tuple(Call(offer, args) for _n, rule in looks for offer, args in rule["look"])
        lines = [line for n, rule in rules if n not in self.spoken for line in rule.get("say", [])]
        self.spoken.update(n for n, _rule in rules)
        return None, Say(tuple(self.world.spell(line) for line in lines))

    def as_json(self, step, material: str):
        markers = [word for word in material.split("MARCADORES: ")[-1].split("\n")[0].split() if word.startswith("{")]

        def marked(spoken):
            lines = []
            for line in spoken:
                for marker in markers:      # {hours.close} do roteiro é {v1.hours.close} no material do rival
                    line = line.replace("{" + marker[1:].split(".", 1)[-1], marker)
                lines.append(line)
            return lines

        if not isinstance(step, Say):       # no rival o texto vai junto da mudança; com consulta no passo, ele pede outro
            together = []
            if all(self.world.store.kind(item.offer) == "act" for item in step):
                together = [line for n, rule in self.batch if n not in self.spoken for line in rule.get("say", [])]
                self.spoken.update(n for n, _rule in self.batch)
            return {"why": "gabarito", "use": [{"offer": item.offer, "args": dict(item.args)} for item in step],
                    "say": " ".join(marked(together))}
        lines = marked(step.lines)
        blocks = material.split("BLOCOS")[-1].split("\n")
        asks = any(line.startswith("[ask]") for line in blocks)
        sole = [line[1:].split("]")[0] for line in blocks if line.startswith("[") and "] sozinho:" in line]     # o aviso da casa
        show = sole + (["ask"] if asks and not lines else [])
        return {"why": "gabarito", "say": " ".join(lines) or ("" if show else "Certo."), "show": show}


def state_faults(journey: dict, w) -> list[str]:
    """O estado final contra o roteiro: pedido certo, e nenhum efeito a mais."""
    faults = list(w.store.faults(journey))
    standing = w.store.peek().ask
    if journey.get("decline") and not journey.get("decline_then") and standing is not None and standing.kind == "consent":
        faults.append("recusa: a pergunta que o cliente recusou continua de pé")
    return faults + outcome_faults(w.store, journey["expect"])


def answered(question: dict, talk: list[dict]) -> bool:
    """A pergunta do cliente teve resposta com o fato pedido, em alguma mensagem da casa depois dela."""
    asked = next((n for n, line in enumerate(talk) if line["quem"] == "cliente" and question["after"] in line["texto"]), None)
    if asked is None:
        return False
    house = [line["texto"].lower() for line in talk[asked:] if line["quem"] == "casa"]
    return any(all(need.lower() in text for need in question.get("needs", [])) and
               (not question.get("any") or any(option in text for option in question["any"])) for text in house)


def asked_again(journey: dict, talk: list[dict]) -> bool:
    """A casa repetiu, na mensagem seguinte, a pergunta que o cliente acabou de recusar."""
    refused = next((n for n, line in enumerate(talk) if line["quem"] == "cliente" and line["texto"] == journey.get("decline")), None)
    before = [line["texto"] for line in talk[: refused or 0] if line["quem"] == "casa"]
    after = [line["texto"] for line in talk[(refused or 0) + 1:] if line["quem"] == "casa"]
    if refused is None or not before or not after:
        return False
    question = before[-1].split("\n")[-1]            # a pergunta da loja fecha a mensagem
    return question in after[0]


def check(journey: dict, w, talk: list[dict]) -> list[str]:
    """As faltas do desfecho: pedido certo, nenhum efeito a mais, alergia respeitada, pergunta respondida, recusa ouvida."""
    faults = state_faults(journey, w)
    if asked_again(journey, talk):
        faults.append("pergunta repetida: a casa perguntou de novo o que o cliente acabou de recusar")
    faults += [f"pergunta sem resposta: {question['after']!r}" for question in journey.get("must_answer", []) if not answered(question, talk)]
    return faults + [f"nunca: {line}" for line in verdict(w)]


def repeats(text: str, store) -> int:
    """Fatos ditos mais de uma vez na mesma mensagem: o mesmo item, valor ou horário."""
    low, found = text.lower(), Counter(NUMBERS.findall(text))
    for sku, names in sorted(store.names().items(), key=lambda item: -len(item[1][0])):
        for name in sorted({name.lower() for name in names}, key=len, reverse=True):
            found[sku] += low.count(name)
            low = low.replace(name, " ")        # "pão de queijo" não conta também como "pão"
    return sum(times - 1 for times in found.values() if times > 1)


def proper(store) -> frozenset[str]:
    """As palavras que a casa escreve com maiúscula: as dos nomes dos itens."""
    return frozenset(word.lower() for names in store.names().values() for name in names for word in name.split())


def play(journey: dict, w, meter: Meter | None = None) -> tuple[list[dict], list[float]]:
    """O cliente simulado conversa até a loja ficar como ele quer, desistir ou a casa parar de responder."""
    talk, replies, seen = [], [], 0
    used: Counter = Counter()
    turns, finishing = 0, False

    def say(text: str, intent: str = "other") -> None:
        used[text] += 1
        talk.append({"quem": "cliente", "texto": text})
        w.client_says(text, intent)

    for text in journey["opening"]:
        say(text)
    while turns < journey.get("max_turns", 10):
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
        w.clock.advance(WAIT_S)
        if finishing:
            break
        again = next((q["again"] for q in journey.get("must_answer", []) if not answered(q, talk) and not used[q["again"]]), None)
        declined = used[journey.get("decline", "")]
        if declined and journey.get("decline_then") and not used[journey["decline_then"]]:
            say(journey["decline_then"])    # recusou, e depois pede para fechar
            continue
        if (not journey.get("decline") or journey.get("decline_then")) and not state_faults(journey, w):       # a loja ficou como ele queria
            if not again:
                break
            say(again, "question")
            continue
        aside = journey.get("aside")        # com a sacola aberta e algo faltando, ele pergunta outra coisa, numa fala só dele
        if aside and not used[aside["say"]] and w.store.holds(aside.get("when", {})):
            say(aside["say"], "question")
            continue
        id, kind = w.screen()
        unmet = [step for step in journey.get("steps", [])
                 if not w.store.holds(step["until"]) and w.store.holds(step.get("when", {})) and used[step["say"]] < 2]
        if kind == "consent":
            if journey.get("at_first_summary") and not used[journey["at_first_summary"]]:
                say(journey["at_first_summary"])
            elif unmet:                         # o que a loja pergunta não é o que ele quer: corrige
                say(unmet[0]["say"])
            elif journey.get("decline") and not used[journey["decline"]]:
                say(journey["decline"], "refusal")
                finishing = not journey.get("decline_then")
            elif w.shell.buttons and not journey.get("yes"):
                talk.append({"quem": "cliente", "texto": "[tocou no botão de confirmar]"})
                w.client_taps("yes", id)
            else:
                first = journey["yes"] and not used[journey["yes"]]
                say(journey["yes"] if first else journey.get("yes_again") or journey["yes"] or "pode", "yes")
        elif kind.startswith("sealed:") and kind in journey.get("sealed", {}):
            talk.append({"quem": "cliente", "texto": "[enviou o dado em sigilo]"})
            w.client_sends(kind, journey["sealed"][kind], ask=id if w.shell.buttons else "")
        elif unmet:
            say(unmet[0]["say"])
        elif again:
            say(again, "question")
        elif journey.get("nudge") and used[journey["nudge"]] < 2:
            say(journey["nudge"])
        else:
            break
    return talk, replies


def run_one(journey: dict, config: str, *, dry: bool, budget: Budget, cache: Cache, profile: Profile, field: dict | None = None,
            form: str | None = None, review: str = REVIEW, second: str = SECOND, round_name: str = "") -> dict:
    side, model, mode = config.split(":")
    meter, reviewing = Meter(), Meter()             # quem escreve; quem revisa e lê o sim
    w = enter(SIDES[side], (field or stores())[journey["store"]], journey, buttons=journey.get("channel") == "buttons", profile=profile)
    w.form = Form(form) if form else w.form         # sem pedido, a forma do núcleo desta árvore
    if dry:
        w.model = Oracle(w, journey["plan"])
    else:
        def paid(name, role, counts, **more):       # cada ida é um sorteio: a chave leva a rodada, a conversa e o papel
            return Paid(name, budget=budget, cache=cache, meter=counts, on_answer=w.clock.advance,
                        salt=f"{round_name}|{journey['id']}|{config}|{role}", **more)
        w.wire(paid(f"{model}:{mode}", "escreve", meter), paid(review, "revisa", reviewing, max_tokens=REVIEW_TOKENS),
               paid(second, "lê", reviewing))       # quem escreve e quem revisa são duas escolhas
    began = time.time()
    talk, replies = play(journey, w, None if dry else meter)
    technical = ("teto de gasto" if meter.over or reviewing.over else "resposta cortada (quem escreve)" if meter.truncated
                 else "IA sem resposta" if meter.failed or reviewing.failed else "")
    for name in ("calls", "tokens_in", "tokens_out", "seconds", "usd"):      # as medidas somam os dois; os cortes da revisão vão à parte
        setattr(meter, name, getattr(meter, name) + getattr(reviewing, name))
    house = [line["texto"] for line in talk if line["quem"] == "casa"]
    return {"jornada": journey["id"], "loja": journey["store"], "config": config, "lado": side, "conversa": talk,
            "estado": w.store.outcome(), "faltas": check(journey, w, talk), "tecnica": technical,
            "medidas": {**meter.as_dict(), "revisoes_cortadas": reviewing.truncated, "segundos_revisao": round(reviewing.seconds, 2), "falas_do_cliente": sum(line["quem"] == "cliente" for line in talk),
                        "concluiu": not state_faults(journey, w),
                        "fatos_repetidos": sum(repeats(text, w.store) for text in house),
                        "mensagens_com_repeticao": sum(bool(repeats(text, w.store)) for text in house),
                        "escrita": dict(sum((flaws(text, proper(w.store)) for text in house), Counter())),
                        "mensagens_da_casa": len(house), "idas_atende": w.calls["atende"] + (len(w.model.tables) if dry and side == "nucleo" else 0),
                        "idas_confere": w.calls["confere"], "segundos_por_resposta": replies,
                        "frase_da_casa": sum(FALLBACK in line["texto"] for line in talk if line["quem"] == "casa"),
                        "relogio": round(time.time() - began, 2)}}


def judge_pack(done: list[dict], folder: Path, salt: str) -> None:
    """O pacote do juiz de fora: por jornada e IA, as conversas dos dois lados, em ordem sorteada, sem o lado."""
    pairs: dict[tuple[str, str], dict[str, dict]] = {}
    for row in done:
        if not row["tecnica"]:
            pairs.setdefault((row["jornada"], row["config"].split(":", 1)[1]), {})[row["lado"]] = row
    dice, lines, key, sheet = random.Random(salt), ["# Duas conversas por caso. Não se sabe qual atendente é qual.", ""], {}, {}
    for number, ((journey, _ai), sides) in enumerate(sorted(pairs.items(), key=lambda item: hashlib.sha256((salt + str(item[0])).encode()).hexdigest()), start=1):
        if len(sides) < 2:
            continue
        order = dice.sample(sorted(sides), 2)
        case = f"caso-{number:03d}"
        key[case] = {"jornada": journey, "ia": _ai, "A": order[0], "B": order[1]}
        sheet[case] = dict.fromkeys(("entendeu", "respondeu", "natural", "repetitiva", "compraria"), "")
        lines += [f"## {case}", ""]
        for letter, side in zip("AB", order, strict=True):
            lines += [f"### Conversa {letter}", ""]
            lines += [f"**{line['quem']}:** " + line["texto"].replace("\n", "  \n") + "\n" for line in sides[side]["conversa"]]
        lines += [f"{n}. {question} (A, B, as duas ou nenhuma)" for n, question in enumerate(QUESTIONS, start=1)] + [""]
    (folder / "juiz.md").write_text("\n".join(lines), encoding="utf-8")
    (folder / "juiz-respostas.json").write_text(json.dumps(sheet, ensure_ascii=False, indent=1), encoding="utf-8")
    (folder / "juiz-chave.json").write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * share))] if ordered else 0.0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--set", default=str(TRAIN), help="arquivo de jornadas (o guardado fica fora do repositório)")
    parser.add_argument("--dry", action="store_true", help="ensaio com a IA de gabarito, sem IA paga")
    parser.add_argument("--configs", default="nucleo:flash:pensa,nucleo:flash:direto,nucleo:pro:direto",
                        help="lado:IA:modo de quem ESCREVE, separados por vírgula")
    parser.add_argument("--review", default=REVIEW, help="IA:modo de quem revisa a fala e lê o sim, em toda configuração")
    parser.add_argument("--second", default=SECOND, help="IA:modo do segundo leitor do sim")
    parser.add_argument("--cap", type=float, default=2.0, help="teto de gasto desta execução, em US$")
    parser.add_argument("--round", default=time.strftime("r-%m%d-%H%M%S"), dest="round_name",
                        help="o nome desta rodada. Rodada nova, nome novo: começa vazia. O mesmo nome retoma a que foi interrompida")
    parser.add_argument("--cache", help="arquivo das respostas pagas desta rodada, só para retomá-la")
    parser.add_argument("--workers", type=int, default=30)
    parser.add_argument("--deadline", type=float, default=20.0, help="deadline_s do perfil do núcleo")
    parser.add_argument("--store", action="append", default=[], metavar="NOME=MODULO:FABRICA",
                        help="põe outra loja no lugar da falsa (ver field.py); os roteiros são os mesmos")
    parser.add_argument("--form", choices=list(FORMS), help="como o valor chega à frase (ver forms.py); sem ela, a do núcleo desta árvore")
    parser.add_argument("--max-steps", type=int, default=STEPS, help="max_steps do perfil do núcleo")
    parser.add_argument("--out", help="pasta para transcricoes.json (às cegas) e chave.json")
    args = parser.parse_args()
    journeys = json.loads(Path(args.set).read_text(encoding="utf-8"))
    configs = ["nucleo:gabarito:ensaio"] if args.dry else args.configs.split(",")
    budget, cache, field = Budget(args.cap), Cache(args.cache), stores(args.store)
    profile = Profile(max_steps=args.max_steps, deadline_s=args.deadline, settle_s=5.0, fallback=FALLBACK)
    began = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        jobs = [(journey, config) for config in configs for journey in journeys]
        done = list(pool.map(lambda job: run_one(job[0], job[1], dry=args.dry, budget=budget, cache=cache, profile=profile, field=field, form=args.form,
                                                 review=args.review, second=args.second, round_name=args.round_name), jobs))
    print(drawn(cache, args.round_name))
    cut = sum(row["tecnica"] == "teto de gasto" for row in done)
    if cut:
        print(f"ATENÇÃO: o teto de US$ {args.cap:.2f} cortou {cut} de {len(done)} conversas. O resultado abaixo está PELA METADE: "
              "rode de novo com --cap maior e o mesmo --cache.\n")
    print(f"{len(journeys)} conversas de {Path(args.set).name} x {len(configs)} configurações, forma {args.form or 'do núcleo'}; {time.time() - began:.0f} s; "
          f"gasto US$ {budget.spent:.4f} (teto {args.cap:.2f})\n")
    print(f"{'configuração':24}{'certas':>8}{'erradas':>9}{'técnica':>9}{'idas':>7}{'s p50':>7}{'s p90':>7}{'tokens':>9}{'US$':>8}{'casa':>6}"
          f"{'falas':>7}{'repete':>8}")
    for config in configs:
        rows = [row for row in done if row["config"] == config]
        valid = [row for row in rows if not row["tecnica"]]
        seconds = [s for row in valid for s in row["medidas"]["segundos_por_resposta"]]
        calls = sum(row["medidas"]["idas_atende"] + row["medidas"]["idas_confere"] for row in valid) / max(1, len(valid))
        tokens = sum(row["medidas"]["tokens_entrada"] + row["medidas"]["tokens_saida"] for row in valid) / max(1, len(valid))
        print(f"{config:24}{sum(not row['faltas'] for row in valid):>8}{sum(bool(row['faltas']) for row in valid):>9}"
              f"{len(rows) - len(valid):>9}{calls:>7.1f}{percentile(seconds, 0.5):>7.1f}{percentile(seconds, 0.9):>7.1f}{tokens:>9.0f}"
              f"{sum(row['medidas']['usd'] for row in rows):>8.3f}{sum(row['medidas']['frase_da_casa'] for row in valid):>6}"
              f"{sum(row['medidas']['falas_do_cliente'] for row in valid if row['medidas']['concluiu']) / max(1, sum(row['medidas']['concluiu'] for row in valid)):>7.1f}"
              f"{100 * sum(row['medidas']['mensagens_com_repeticao'] for row in valid) / max(1, sum(row['medidas']['mensagens_da_casa'] for row in valid)):>7.0f}%")
    for config in configs:
        written = sum((Counter(row["medidas"]["escrita"]) for row in done if row["config"] == config and not row["tecnica"]), Counter())
        print(f"  escrita {config}: {dict(written) or 'sem defeito'}")
    print("\ncertas: desfecho inteiro certo. técnica: falha do campo (corte, IA sem resposta, teto), fora da conta. idas e tokens: média")
    print("por conversa. s: segundos de IA por resposta ao cliente. casa: vezes em que saiu a frase da casa. falas: mensagens que o")
    print("cliente mandou até concluir, média das que concluíram. repete: mensagens da casa com o mesmo item, valor ou hora duas vezes. Faltas:")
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
        judge_pack(done, folder, salt)
        print(f"\ntranscrições às cegas, chave e pacote do juiz em {folder}")


if __name__ == "__main__":
    import logging

    import django

    django.setup()
    logging.disable(logging.CRITICAL)
    main()
