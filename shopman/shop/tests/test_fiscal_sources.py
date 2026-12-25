"""As fontes de CEST e NCM se buscam com as travas de quem recebe dado de fora (DEV-2026-1608)."""

from __future__ import annotations

import importlib
import importlib.util
import io
import ssl
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import requests
import urllib3
from django.core.cache import cache
from django.core.management import call_command

CONFAZ = "https://www.confaz.fazenda.gov.br/legislacao/convenios/2018/CV142_18"


def _module():
    name = "shopman.shop.services.fiscal_sources"
    assert importlib.util.find_spec(name), "não há buscador das fontes oficiais de CEST e NCM"
    return importlib.import_module(name)


class _Net(requests.adapters.BaseAdapter):
    """A rede de mentira: `{url: (status, cabeçalhos, corpo)}`, e os pedidos que saíram."""

    def __init__(self, pages):
        super().__init__()
        self.pages, self.sent = pages, []

    def send(self, request, **kwargs):
        self.sent.append((request, kwargs))
        page = self.pages[request.url]
        if isinstance(page, Exception):
            raise page
        status, headers, body = page
        response = requests.Response()
        response.status_code, response.url, response.request = status, request.url, request
        response.headers.update(headers)
        response.raw = urllib3.HTTPResponse(body if hasattr(body, "read") else io.BytesIO(body), headers=headers, preload_content=False)
        return response

    def close(self):
        pass


def _session(pages):
    session, net = requests.Session(), _Net(pages)
    session.mount("https://", net)
    return session, net


def _refused(pages, says, url=CONFAZ):
    sources = _module()
    session, net = _session(pages)
    with pytest.raises(sources.SourceUnavailable, match=says):
        sources.fetch(url, session=session)
    return net


def test_the_two_addresses_are_fixed_official_and_https():
    assert {name: url.split("/")[:3] for name, url in _module().SOURCES.items()} == {
        "cest": ["https:", "", "www.confaz.fazenda.gov.br"], "ncm": ["https:", "", "portalunico.siscomex.gov.br"]}


def test_the_request_is_anonymous_and_always_checks_the_certificate(monkeypatch, tmp_path):
    (tmp_path / "netrc").write_text("machine www.confaz.fazenda.gov.br login casa password segredo\n")
    monkeypatch.setenv("NETRC", str(tmp_path / "netrc"))
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.exemplo:3128")
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", str(tmp_path / "outra-cadeia.pem"))
    session, net = _session({CONFAZ: (200, {}, b"<html>")})

    assert _module().fetch(CONFAZ, session=session).body == b"<html>"

    ((request, sent),) = net.sent
    assert not {"Authorization", "Cookie", "Referer", "From"} & set(request.headers)
    assert request.headers["User-Agent"] == "fiscal-tables/1.0"
    assert sent["verify"] is True and not sent["proxies"]


def test_a_certificate_nobody_signed_is_refused_even_if_the_environment_trusts_it(monkeypatch, tmp_path):
    sources = _module()
    pem = tmp_path / "self.pem"
    pem.write_bytes(_self_signed())
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", str(pem))
    server = HTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(pem)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    server.handle_error = lambda *_: None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with pytest.raises(sources.SourceUnavailable, match="certificado recusado"):
            sources.fetch(f"https://localhost:{server.server_port}/")
    finally:
        server.shutdown()
        server.server_close()


def _self_signed() -> bytes:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key, name = ec.generate_private_key(ec.SECP256R1()), x509.Name.from_rfc4514_string("CN=localhost")
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(1).not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .sign(key, hashes.SHA256()))
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()) + certificate.public_bytes(serialization.Encoding.PEM)


def test_a_redirect_inside_the_same_host_is_followed():
    """O Siscomex responde 307 no primeiro pedido."""
    session, _ = _session({CONFAZ: (307, {"Location": "/nova"}, b""), "https://www.confaz.fazenda.gov.br/nova": (200, {}, b"ok")})
    assert _module().fetch(CONFAZ, session=session).body == b"ok"


@pytest.mark.parametrize("target", [
    "https://outro.exemplo/tabela", "//outro.exemplo/tabela", "http://www.confaz.fazenda.gov.br/tabela",
    "https://www.confaz.fazenda.gov.br.outro.exemplo/", "https://www.confaz.fazenda.gov.br:8443/", "https://casa@www.confaz.fazenda.gov.br/",
    "https://:segredo@www.confaz.fazenda.gov.br/", "https://@www.confaz.fazenda.gov.br/", "https://www.confaz.fazenda.gov.br:abc/",
])
def test_a_redirect_to_another_host_or_without_https_is_refused_before_asking(target):
    net = _refused({CONFAZ: (302, {"Location": target}, b"")}, "redirecionou para fora")
    assert len(net.sent) == 1


def test_a_redirect_to_an_address_that_does_not_parse_is_refused():
    _refused({CONFAZ: (302, {"Location": "https://[torto/"}, b"")}, "a conexão falhou")


def test_a_redirect_loop_stops():
    _refused({CONFAZ: (302, {"Location": CONFAZ}, b"")}, "redirecionou mais de")


def test_a_giant_or_compressed_file_is_refused(monkeypatch):
    monkeypatch.setattr(_module(), "MAX_BYTES", 100_000)
    served = []

    class Endless(io.BytesIO):
        def read1(self, size=-1):
            served.append(size)
            return b"x" * size

    _refused({CONFAZ: (200, {}, Endless(b"x"))}, "teto de 100000 bytes")
    assert sum(served) < 300_000, "seguiu lendo depois do teto"
    _refused({CONFAZ: (200, {"Content-Encoding": "gzip"}, b"\x1f\x8b")}, "compactado")


def test_a_source_that_drips_bytes_is_cut_by_the_clock(monkeypatch):
    sources = _module()
    clock = iter(range(0, 100_000, 30))
    monkeypatch.setattr(sources.time, "monotonic", lambda: next(clock))

    class Drip(io.BytesIO):
        def read1(self, size=-1):
            return b"x"

    _refused({CONFAZ: (200, {}, Drip(b"x"))}, f"teto de {sources.MAX_SECONDS} s")


@pytest.mark.parametrize(("page", "says"), [
    ((503, {}, b"fora"), "HTTP 503"),
    ((200, {}, b""), "veio vazia"),
    ((200, {"Content-Length": "999"}, b"metade"), "a conexão falhou"),
    (requests.exceptions.ConnectTimeout(), "não aceitou conexão"),
    (requests.exceptions.ConnectionError(), "a conexão falhou"),
])
def test_what_does_not_answer_whole_says_why(page, says):
    _refused({CONFAZ: page}, says)


def test_the_check_records_each_source_and_waits_its_turn(monkeypatch, settings, capsys):
    sources = _module()
    settings.SHOPMAN_ENVIRONMENT = "staging"
    asked = []

    def fetch(url):
        asked.append(url)
        if "confaz" in url:
            raise sources.SourceUnavailable("não aceitou conexão em 15 s")
        return sources.Fetched(b"tabela", 2.6)

    monkeypatch.setattr(sources, "fetch", fetch)
    monkeypatch.setattr(sources, "fetch_cest", lambda: fetch(sources.SOURCES["cest"]))
    keys = [f"fiscal_sources:{kind}:{name}" for kind in ("ingest", "last") for name in sources.SOURCES]
    cache.delete_many(keys)
    try:
        call_command("check_fiscal_sources")
        call_command("check_fiscal_sources")
        assert len(asked) == 2, "fora da vez, não pede de novo"
        assert sources.last_check("cest")["reason"] == "não aceitou conexão em 15 s"
        last = sources.last_check("ncm")
        assert (last["reached"], last["bytes"], last["sha256"]) == (True, 6, sources.Fetched(b"tabela", 0).sha256)
        out = capsys.readouterr().out
        assert "cest (www.confaz.fazenda.gov.br) não respondeu" in out and "6 bytes" in out
    finally:
        cache.delete_many(keys)


def test_outside_a_deploy_nobody_asks_the_government_site(monkeypatch, settings):
    sources = _module()
    settings.SHOPMAN_ENVIRONMENT = "development"
    monkeypatch.setattr(sources, "fetch", lambda url: pytest.fail("pediu"))
    assert sources.check() == {}
