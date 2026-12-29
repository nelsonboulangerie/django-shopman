"""A conexão que o servidor de cache fecha no meio não derruba a leitura pública da loja (#5441, DEV-2026-1840).

Em 16/12/2026, 19h17 UTC, ``ConnectionError: Connection closed by server`` virou erro 500 em
``/api/v1/storefront/public/products/{sku}/`` (SHOPMAN-1F). Aqui o cliente de verdade fala com um servidor que fecha a
conexão ao receber o comando, como o Valkey fez: sem a repetição, o erro sobe.
"""

from __future__ import annotations

import socketserver
import threading

import pytest

from shopman.shop import cache as shared_cache


class _Servidor(socketserver.ThreadingTCPServer):
    """O mínimo do protocolo do Redis: guarda, responde e, quando mandado, executa e cai sem responder."""

    allow_reuse_address = daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Conexao)
        self.dados, self.comandos, self.cair_em = {}, [], set()


class _Conexao(socketserver.StreamRequestHandler):
    def handle(self):
        while linha := self.rfile.readline():
            partes = []
            for _ in range(int(linha[1:])):
                tamanho = int(self.rfile.readline()[1:])
                partes.append(self.rfile.read(tamanho))
                self.rfile.readline()
            nome = partes[0].decode().upper()
            if nome not in {"GET", "MGET", "SET", "EXISTS", "INCRBY"}:
                self.wfile.write(b"+OK\r\n")
                continue
            self.server.comandos.append(nome)
            resposta = self._executar(nome, partes[1:])
            if nome in self.server.cair_em:
                self.server.cair_em.discard(nome)
                return  # executou e fechou a conexão sem responder
            self.wfile.write(resposta)

    def _executar(self, nome, args) -> bytes:
        dados, chave = self.server.dados, args[0]
        texto = lambda v: b"$-1\r\n" if v is None else b"$%d\r\n%s\r\n" % (len(v), v)  # noqa: E731
        if nome == "GET":
            return texto(dados.get(chave))
        if nome == "MGET":
            return b"*%d\r\n" % len(args) + b"".join(texto(dados.get(a)) for a in args)
        if nome == "EXISTS":
            return b":%d\r\n" % (chave in dados)
        if b"NX" in args and chave in dados:
            return b"$-1\r\n"
        dados[chave] = args[1]
        return b"+OK\r\n"


@pytest.fixture
def servidor(monkeypatch):
    monkeypatch.setattr(shared_cache, "_pools", {})
    with _Servidor() as srv:
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        yield srv
        srv.shutdown()


@pytest.fixture
def cache(servidor):
    return shared_cache.SharedPoolRedisCache(f"redis://127.0.0.1:{servidor.server_address[1]}/0?protocol=2", {})


def _ou_erro(operacao):
    try:
        return operacao()
    except Exception as exc:  # noqa: BLE001  # o defeito é a exceção que sobe: vira valor para a conferência
        return type(exc).__name__


@pytest.mark.parametrize(
    ("comando", "operacao", "esperado"),
    [
        ("GET", lambda c: c.get("sku"), "pão"),
        ("MGET", lambda c: c.get_many(["sku", "outro"]), {"sku": "pão"}),
        ("EXISTS", lambda c: c.has_key("sku"), True),
        ("SET", lambda c: (c.set("sku", "bolo", 30), c.get("sku"))[1], "bolo"),
    ],
)
def test_a_conexao_que_caiu_se_repete_uma_vez_e_responde(servidor, cache, comando, operacao, esperado):
    cache.set("sku", "pão", 30)
    servidor.cair_em = {comando}
    assert _ou_erro(lambda: operacao(cache)) == esperado


def test_o_add_que_o_servidor_ja_executou_nao_se_repete(servidor, cache):
    """Repetido, o ``add`` diria "já existe" para quem acabou de reservar: o erro sobe, e quem chama decide."""
    servidor.cair_em = {"SET"}
    assert _ou_erro(lambda: cache.add("reserva", "eu", 30)) == "ConnectionError"
    assert servidor.comandos.count("SET") == 1


def test_servidor_que_segue_caindo_devolve_o_erro(servidor, cache, monkeypatch):
    cache.set("sku", "pão", 30)
    monkeypatch.setattr(servidor, "cair_em", type("Sempre", (set,), {"discard": lambda self, item: None})({"GET"}))
    servidor.comandos.clear()
    assert _ou_erro(lambda: cache.get("sku")) == "ConnectionError"
    assert servidor.comandos == ["GET", "GET"]
