#!/usr/bin/env python3
"""Abre N páginas de produto em S segundos contra uma loja LOCAL e conta os erros (#6031).

Cada página são as duas leituras que o servidor da loja faz ao Django: o produto e as
sugestões, ao mesmo tempo. Sem borda na frente, as páginas chegam ao Django: é o caso do
robô que abre cada endereço uma vez. ``--origens`` divide as páginas entre N endereços IP; o
padrão é um por página. A recusa pelo limite por IP (429) aparece no status e não é falha.
Sai com 1 se alguma resposta for 5xx ou não vier.

    daphne -p 8066 config.asgi:application   # com Postgres e DATABASE_CONN_MAX_AGE=0 (liga o pool)
    python3 scripts/rajada_paginas_produto.py --base http://127.0.0.1:8066 --paginas 160 --segundos 30

A máquina local é várias vezes mais rápida que a do ar: limite a CPU do daphne (cerca de um
sétimo de núcleo) antes de comparar, ou a rajada passa sem provar nada.
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, urlsplit

PUBLICO = "/api/v1/storefront/public"
#: O prazo do servidor da loja para o Django (``UPSTREAM_TIMEOUT_MS`` do djangoProxy.ts).
PRAZO_S = 25


def ler(url: str, visitante: int) -> tuple[int, float, bytes]:
    ip = f"10.{visitante >> 16 & 255}.{visitante >> 8 & 255}.{visitante & 255}"
    pedido = urllib.request.Request(url, headers={"X-Forwarded-For": ip, "Accept": "application/json"})
    inicio = time.perf_counter()
    try:
        with urllib.request.urlopen(pedido, timeout=PRAZO_S) as resposta:
            status, corpo = resposta.status, resposta.read()
    except urllib.error.HTTPError as erro:
        status, corpo = erro.code, b""
    except OSError:
        status, corpo = 0, b""
    return status, time.perf_counter() - inicio, corpo


def main() -> int:
    args = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    args.add_argument("--base", default="http://127.0.0.1:8000")
    args.add_argument("--paginas", type=int, default=160)
    args.add_argument("--segundos", type=float, default=30)
    args.add_argument("--origens", type=int, default=0, help="de quantos IPs as páginas saem (0 = um por página)")
    opcoes = args.parse_args()
    if urlsplit(opcoes.base).hostname not in {"127.0.0.1", "localhost", "::1"}:
        args.error("carga só contra a máquina local, nunca contra o ar")

    status, _, corpo = ler(f"{opcoes.base}{PUBLICO}/catalog/", 0)
    if status != 200:
        args.error(f"o cardápio respondeu {status}: suba a loja e semeie o banco antes")
    origens = opcoes.origens or opcoes.paginas
    skus = [item["sku"] for item in json.loads(corpo)["catalog"]["items"]]

    def abrir(numero: int, rota: str) -> tuple[str, int, float]:
        time.sleep(max(0.0, inicio + numero * opcoes.segundos / opcoes.paginas - time.monotonic()))
        sku = quote(skus[numero % len(skus)], safe="")
        status, duracao, _ = ler(f"{opcoes.base}{PUBLICO}/products/{sku}/{rota}", 1 + numero % origens)
        return rota or "produto/", status, duracao

    with ThreadPoolExecutor(max_workers=opcoes.paginas * 2) as pool:
        inicio = time.monotonic() + 1
        tarefas = [pool.submit(abrir, n, rota) for n in range(opcoes.paginas) for rota in ("", "recommendations/")]
        leituras = [tarefa.result() for tarefa in tarefas]
    print(f"{opcoes.paginas} páginas em {opcoes.segundos:g} s, {origens} origens, {len(skus)} produtos; terminou em {time.monotonic() - inicio:.1f} s")
    for rota in ("produto/", "recommendations/"):
        tempos = sorted(duracao for nome, _, duracao in leituras if nome == rota)
        contagem = dict(Counter(status for nome, status, _ in leituras if nome == rota))
        print(f"{rota:17} status={contagem} mediana={tempos[len(tempos) // 2]:.2f} s p95={tempos[int(len(tempos) * 0.95)]:.2f} s máx={tempos[-1]:.2f} s")
    falhas = sum(1 for _, status, _ in leituras if status == 0 or status >= 500)
    print(f"falhas (5xx ou sem resposta): {falhas}")
    return 1 if falhas else 0


if __name__ == "__main__":
    raise SystemExit(main())
