"""A gêmea do site: o processo que diz o que o site grava com os mesmos gestos, NO CANAL DA CONVERSA.

A loja aceita pedidos de modos diferentes em cada canal de venda (prazo de confirmação, pagamento, estoque). O site tem o canal
dele fixo na configuração, lido quando o Django sobe. A conversa vende em `p5.CHANNEL`. Para o esperado ser o que a loja aceita
naquele canal, as portas do site rodam aqui, num processo à parte em que o canal do site É o da conversa. A prova pergunta por
uma linha de JSON e lê a resposta em outra. Sem IA.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading

from . import p5

SITE_CHANNEL_ENV = "SHOPMAN_STOREFRONT_CHANNEL_REF"     # o nome que `config/settings.py` lê
MARK = "\x1e"                    # o começo de uma linha de resposta: o resto do que o processo escreve é ruído


class Remote:
    """O lado da prova: liga a gêmea na primeira pergunta e conversa com ela, uma pergunta por vez."""

    def __init__(self, db: str | None, folder: str | None, pace: float):
        self.args, self.process, self.lock = (db, folder, pace), None, threading.Lock()

    def ask(self, **request):
        with self.lock:
            if self.process is None:
                db, folder, pace = self.args
                command = [sys.executable, "-m", __name__, "--pace", str(pace), *(["--db", db] if db else []), *(["--out", folder] if folder else [])]
                self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                                env={**os.environ, SITE_CHANNEL_ENV: p5.CHANNEL})
            self.process.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
            self.process.stdin.flush()
            for line in self.process.stdout:
                if line.startswith(MARK):
                    answer = json.loads(line[len(MARK):])
                    if "erro" in answer:
                        raise RuntimeError(f"a gêmea do site falhou: {answer['erro']}")
                    return answer["ok"]
            raise RuntimeError("a gêmea do site parou sem responder")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--db")
    parser.add_argument("--out")
    parser.add_argument("--pace", type=float, default=1.0)
    args = parser.parse_args()
    assert os.environ.get(SITE_CHANNEL_ENV) == p5.CHANNEL, "a gêmea só vale com o canal do site igual ao da conversa"
    p5.isolate(p5.boot(args.db), f"gemea-{os.getpid()}", args.out)
    from django.conf import settings
    from django.test.utils import setup_test_environment

    setup_test_environment()
    settings.RATELIMIT_ENABLE = False
    p5.service_clock(pace=args.pace)
    from shopman.shop.models import Shop
    from shopman.storefront.constants import STOREFRONT_CHANNEL_REF

    from . import p6, p7

    assert STOREFRONT_CHANNEL_REF == p5.CHANNEL, f"o site subiu no canal {STOREFRONT_CHANNEL_REF!r}, e a conversa vende em {p5.CHANNEL!r}"
    shop = Shop.load()
    p6.ATLAS = p6.Atlas((float(shop.latitude), float(shop.longitude)))
    p6.ATLAS.install()
    site = p5.Site()
    for line in sys.stdin:
        request = json.loads(line)
        try:
            if request["faz"] == "sacola":
                answer = p6.twin(site, request["gestos"])
            elif request["faz"] == "pedido":
                answer = p7.site_order(site, request["conversa"], request["número"])
            elif request["faz"] == "mundo":
                answer = p7.world_does(request["o que"], None)
            elif request["faz"] == "mapa":
                p6.ATLAS.known += request["ruas"]
                answer = None
            else:
                raise ValueError(f"pergunta desconhecida: {request['faz']!r}")
            reply = {"ok": answer}
        except Exception as error:      # a prova precisa saber que não houve resposta, e por quê
            reply = {"erro": f"{type(error).__name__}: {error}"}
        print(MARK + json.dumps(reply, ensure_ascii=False, default=str), flush=True)


if __name__ == "__main__":
    main()
