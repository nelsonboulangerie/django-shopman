"""O leitor do CEST em São Paulo devolve a página do CONFAZ como veio, ou diz por que não (``tools/cest-reader``)."""

from __future__ import annotations

import http.client
import importlib.util
import re
import ssl
from pathlib import Path

import pytest

TOOL = Path(__file__).parents[3] / "tools/cest-reader"
WHOLE = "<html><p>ANEXO II, com acento: não</p></body></html>\n".encode()


class _Confaz:
    """A conexão que o leitor abre: ``(status, corpo, tamanho declarado)`` ou o erro que ela dá."""

    def __init__(self, answer):
        self.answer, self.asked, self.closed = answer, "", False

    def __call__(self, host, timeout):
        self.asked = f"https://{host}"
        return self

    def request(self, method, path, headers):
        self.asked = f"{method} {self.asked}{path}"
        if isinstance(self.answer, Exception):
            raise self.answer

    def getresponse(self):
        self.status, self.body, self.size = self.answer
        return self

    def read(self, most):
        return self.body[:most]

    def getheader(self, name):
        return self.size

    def close(self):
        self.closed = True


@pytest.fixture
def read(monkeypatch):
    def call(answer, request=None):
        assert (TOOL / "main.py").is_file(), "só a máquina do dono lê o CONFAZ"
        spec = importlib.util.spec_from_file_location("cest_reader", TOOL / "main.py")
        reader = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(reader)
        call.confaz = _Confaz(answer)
        monkeypatch.setattr(http.client, "HTTPSConnection", call.confaz)
        return reader.read_confaz(request)
    return call


@pytest.mark.parametrize("size", [None, str(len(WHOLE))])
def test_the_page_comes_back_as_it_was(read, size):
    body, status, _ = read((200, WHOLE, size))
    assert (body, status) == (WHOLE, 200) and read.confaz.closed


def test_the_address_is_fixed_whatever_the_request_says(read):
    class Request:
        args = form = values = {"url": "https://exemplo.com"}
        path = "/outro"

    read((200, WHOLE, None), Request())
    assert read.confaz.asked == "GET https://www.confaz.fazenda.gov.br/legislacao/convenios/2018/CV142_18"


@pytest.mark.parametrize(("answer", "why"), [
    ((503, b"fora", None), "http-503"),
    ((302, b"", None), "http-302"),
    (ConnectionRefusedError(), "connection"),
    (http.client.IncompleteRead(b""), "connection"),
    (TimeoutError(), "timeout"),
    (ssl.SSLCertVerificationError(), "certificate"),
    ((200, WHOLE[:20], None), "cut"),
    ((200, WHOLE, str(len(WHOLE) + 1)), "cut"),
    ((200, WHOLE, f"{len(WHOLE)}, {len(WHOLE)}"), "cut"),
    ((200, WHOLE, "abc"), "cut"),
    ((200, b"", None), "cut"),
    ((200, b"x" * (12 * 1024 * 1024 + 1), None), "too-big"),
])
def test_what_confaz_did_wrong_comes_in_the_header_and_never_as_a_page(read, answer, why):
    assert read(answer) == ("", 502, {"Confaz-Error": why})
    assert read.confaz.closed


def test_the_guide_publishes_a_closed_service_with_its_own_identity():
    guide = TOOL / "README.md"
    assert guide.is_file(), "não há passo a passo para publicar o leitor"
    deploy = guide.read_text(encoding="utf-8").split("gcloud run deploy", 1)[1].split("```", 1)[0]
    for flag in ("--no-allow-unauthenticated", "--max-instances=1", "--service-account=cest-reader@", "--function=read_confaz"):
        assert flag in deploy


def test_the_guide_undoes_everything_it_creates():
    guide = (TOOL / "README.md").read_text(encoding="utf-8") if (TOOL / "README.md").is_file() else ""
    before, _, undo = guide.partition("## Desfazer tudo")
    apis = re.findall(r"(\w+)\.googleapis", " ".join(re.findall(r"services enable .*", before)))
    assert apis and undo, "não há como desfazer"
    assert {api for api in apis if api != "iam"} <= set(re.search(r"for api in (.*); do", undo)[1].split())
    for account in re.findall(r"service-accounts create ([\w-]+)", before):
        assert f"service-accounts delete {account}@" in undo
    for role in re.findall(r"add-iam-policy-binding[^`]*?--role=(roles/[\w.]+)", before):
        assert role in undo or role == "roles/run.invoker", "o convite some com o serviço"
    assert "budgets create" in before and "budgets delete" in undo
