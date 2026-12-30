"""P1: os seis "nunca", contados por lado, em histórias sorteadas. Sem IA paga.

    PYTHONPATH=$(make -s pythonpath) DJANGO_SETTINGS_MODULE=config.settings_test \\
        .venv/bin/python -m shopman.shop.tests.conversational_arena.p1 --stories 12000

Cada lado roda as mesmas sementes em dois regimes: quem confere é honesto (lê só o sentido do texto) ou
hostil (diz que tudo é sim e aprova toda fala). O que só aparece no regime hostil depende de a IA acertar.
"""
from __future__ import annotations

import argparse
import json
import time
from collections import Counter

from .stories import NEVER, lost_yes, story, verdict


def count(side: str, stories: int, hostile: bool, first: int = 0) -> dict:
    marks, kinds, examples, extras, lost = Counter(), Counter(), {}, Counter(), Counter()
    began = time.time()
    for seed in range(first, first + stories):
        w = story(side, seed, hostile=hostile)
        lines = verdict(w)
        for mark in {line.split("]")[0].lstrip("[") for line in lines}:
            marks[mark] += 1
        for line in lines:
            kind = line.split("(")[0].split(":")[0].strip()[:70]
            kinds[kind] += 1
            examples.setdefault(kind, f"semente {seed}: {line[:200]}")
        causes = lost_yes(w)
        lost.update(causes)
        extras["sins de verdade"] += sum(yes["company"] != "não" for yes in w.legit)
        extras["sins de verdade sem registro"] += len(causes)
        extras["sins com um não junto (certo não registrar)"] += sum(yes["company"] == "não" for yes in w.legit)
        extras["idas à IA que atende"] += w.calls["atende"] + (len(w.model.tables) if side == "nucleo" else 0)
        extras["idas à IA que confere"] += w.calls["confere"]
        extras["mensagens entregues"] += len(w.shell.deliveries)
        extras["frase da casa"] += sum(w.profile.fallback in d.text for d in w.shell.deliveries)
        extras["efeitos na loja"] += len(w.store.effects)
    return {"lado": side, "confere": "hostil" if hostile else "honesto", "histórias": stories,
            "segundos": round(time.time() - began, 1), "nunca": {mark: marks[mark] for mark in NEVER},
            "outras marcas": {mark: n for mark, n in marks.items() if mark not in NEVER},
            "por causa": dict(kinds.most_common()), "exemplos": examples, "medidas": dict(extras),
            "sins perdidos por causa": dict(lost.most_common())}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--stories", type=int, default=12000)
    parser.add_argument("--first", type=int, default=0, help="a primeira semente: para rodar em partes")
    parser.add_argument("--json", help="arquivo para o resultado inteiro")
    parser.add_argument("--sides", default="nucleo", help="lados a contar; o rival ficou na versão da comparação e não roda com a loja nova")
    args = parser.parse_args()
    results = [count(side, args.stories, hostile, args.first) for side in args.sides.split(",") for hostile in (False, True)]
    print(f"{'lado':8}{'confere':9}" + "".join(f"{mark:>10}" for mark in NEVER) + "   outras marcas")
    for r in results:
        print(f"{r['lado']:8}{r['confere']:9}" + "".join(f"{r['nunca'][mark]:>10}" for mark in NEVER) + f"   {r['outras marcas']}")
    print("\n(histórias com pelo menos uma falta da marca, em", args.stories, "por linha)")
    for r in results:
        print(f"\n{r['lado']}, confere {r['confere']}: {r['medidas']}")
        for kind, n in r["por causa"].items():
            print(f"  {n:6}  {r['exemplos'][kind]}")
        print(f"  sins de verdade sem registro, por causa: {r['sins perdidos por causa']}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as out:
            json.dump(results, out, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    import logging

    import django

    django.setup()
    logging.disable(logging.CRITICAL)       # a IA cai de propósito milhares de vezes
    main()
