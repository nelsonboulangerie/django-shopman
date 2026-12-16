"""Leitura segura do XML autorizado usado para compor o DANFE NFC-e."""

from __future__ import annotations

import hashlib
import logging
from urllib.parse import parse_qs, urlsplit

import requests
from defusedxml import ElementTree
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

MAX_XML_BYTES = 2_000_000
NS = {"n": "http://www.portalfiscal.inf.br/nfe"}


class DanfeSourceError(ValueError):
    """A fonte fiscal não pôde ser lida com segurança."""


def backend_authorized_xml(key: str):
    """O XML autorizado que o backend fiscal configurado guarda, quando ele guarda (#3124).

    Só o simulador da pilha de teste implementa ``authorized_xml`` (ele não sobe fora
    de DEBUG, ``SHOPMAN_E029``), e só backend que se declara homologação é ouvido:
    nota de produção vem sempre do provedor, pela URL (``read_authorized_xml``).
    ``None`` quando não há o que ler aqui. O XML passa pela mesma validação da Focus.
    """
    from shopman.shop.fiscal import fiscal_pool

    try:
        backend = fiscal_pool.get_backend()
    except Exception:  # silêncio-deliberado: sem backend, a DANFE segue pelo caminho do provedor, que diz o problema
        logger.debug("danfe_xml.backend_unavailable", exc_info=True)
        return None
    reader = getattr(backend, "authorized_xml", None)
    if getattr(backend, "is_homologation", False) is not True or not callable(reader):
        return None
    content = reader(key)
    if not isinstance(content, bytes | bytearray) or not content:
        return None
    return parse_authorized_xml(bytes(content), key)


def read_authorized_xml(url: str, key: str):
    """Busca limitada no provedor configurado, sem redirects nem credenciais na URL."""
    parsed = urlsplit(url)
    configured = urlsplit(str(getattr(settings, "SHOPMAN_FOCUS_NFE", {}).get("base_url") or ""))
    hosts = {"api.focusnfe.com.br", "homologacao.focusnfe.com.br"}
    if configured.hostname:
        hosts.add(configured.hostname)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in hosts
        or parsed.username
        or parsed.password
        or parsed.port not in (None, 443)
    ):
        raise DanfeSourceError("XML autorizado indisponível no provedor configurado.")

    cache_key = "danfe-xml:" + hashlib.sha256(f"{key}:{url}".encode()).hexdigest()
    content = cache.get(cache_key)
    if content is None:
        try:
            with requests.get(url, timeout=(3, 8), stream=True, allow_redirects=False) as response:
                if response.status_code != 200:
                    raise DanfeSourceError(
                        "Não foi possível obter o XML autorizado. Tente novamente ou abra o DANFE no Focus."
                    )
                chunks: list[bytes] = []
                length = 0
                for chunk in response.iter_content(65_536):
                    length += len(chunk)
                    if length > MAX_XML_BYTES:
                        raise DanfeSourceError("XML fiscal excede o limite de leitura.")
                    chunks.append(chunk)
                content = b"".join(chunks)
        except requests.RequestException as exc:
            raise DanfeSourceError("Provedor fiscal indisponível. Tente novamente ou abra o DANFE no Focus.") from exc

    root = parse_authorized_xml(content, key)
    if nfe_parts(root)[1] is not None:
        # A NFC-e de contingência ainda sem protocolo não fica no cache: o XML muda quando ela é autorizada.
        cache.set(cache_key, content, 86_400)
    return root


def value(node, path: str) -> str:
    return (node.findtext("/".join("n:" + part for part in path.split("/")), default="", namespaces=NS) or "").strip()


def nfe_parts(root):
    """``(NFe, infProt)`` do XML: o processado (``nfeProc``) ou a ``NFe`` sozinha.

    A NFC-e emitida em contingência off-line (``tpEmis`` 9) ainda não foi transmitida: o
    provedor publica a ``NFe`` assinada, sem ``protNFe``, e ``infProt`` volta ``None``.
    """
    nfe = root if root.tag == f"{{{NS['n']}}}NFe" else root.find("n:NFe", NS)
    return nfe, root.find("n:protNFe/n:infProt", NS)


def pending_authorization(root) -> bool:
    """NFC-e de contingência off-line ainda sem autorização da SEFAZ (sem protocolo)."""
    nfe, protocol = nfe_parts(root)
    return protocol is None and nfe is not None and value(nfe, "infNFe/ide/tpEmis") == "9"


def parse_authorized_xml(content: bytes, key: str):
    try:
        root = ElementTree.fromstring(content)
    except Exception as exc:
        raise DanfeSourceError("XML fiscal inválido.") from exc

    nfe, protocol = nfe_parts(root)
    info = nfe.find("n:infNFe", NS) if nfe is not None else None
    # Sem protocolo, só a contingência off-line (tpEmis 9) tem DANFE: a lei manda entregá-la ao
    # consumidor antes da autorização, com o aviso de contingência (Manual do DANFE NFC-e, v6.0).
    pending = pending_authorization(root)
    if (
        info is None
        or info.get("Id") != f"NFe{key}"
        or (protocol is None and not pending)
        or (protocol is not None and value(protocol, "chNFe") != key)
    ):
        raise DanfeSourceError("XML e chave de acesso não correspondem ao pedido.")
    if value(info, "ide/mod") != "65" or (not pending and value(protocol, "cStat") not in {"100", "150"}):
        raise DanfeSourceError("O XML não é uma NFC-e autorizada.")
    for path in ("ide/dhEmi", "ide/tpAmb", "ide/nNF", "ide/serie", "emit/xNome", "total/ICMSTot/vNF"):
        if not value(info, path):
            raise DanfeSourceError("XML fiscal incompleto para impressão.")
    if not pending and (not value(protocol, "nProt") or not value(protocol, "dhRecbto")):
        raise DanfeSourceError("Protocolo de autorização incompleto.")
    if len(key) != 44 or not key.isdigit():
        raise DanfeSourceError("Chave de acesso inválida.")
    if value(info, "ide/tpAmb") not in {"1", "2"} or (not pending and value(info, "ide/tpAmb") != value(protocol, "tpAmb")):
        raise DanfeSourceError("Ambiente do protocolo difere do XML.")
    if not value(nfe, "infNFeSupl/qrCode") or not value(nfe, "infNFeSupl/urlChave"):
        raise DanfeSourceError("XML sem QR Code ou endereço de consulta.")

    qr = urlsplit(value(nfe, "infNFeSupl/qrCode"))
    query = urlsplit(value(nfe, "infNFeSupl/urlChave"))
    fields = parse_qs(qr.query).get("p", [""])[0].split("|")
    if (
        qr.scheme not in {"http", "https"}
        or query.scheme not in {"http", "https"}
        or len(fields) < 3
        or fields[0] != key
        or fields[2] != value(info, "ide/tpAmb")
    ):
        raise DanfeSourceError("QR Code não corresponde à chave e ao ambiente do XML.")
    if not (value(info, "emit/CNPJ") or value(info, "emit/CPF")) or not value(info, "emit/enderEmit/xLgr"):
        raise DanfeSourceError("Identificação do emitente incompleta.")
    for item in info.findall("n:det", NS):
        if any(not value(item, f"prod/{tag}") for tag in ("cProd", "xProd", "qCom", "uCom", "vUnCom", "vProd")):
            raise DanfeSourceError("Item fiscal incompleto.")
    if value(info, "ide/indPres") == "4" and not (value(info, "dest/xNome") and value(info, "dest/enderDest/xLgr")):
        raise DanfeSourceError("XML de entrega sem destinatário/endereço para imprimir.")
    # Os totais da Reforma Tributária (``vProdLiqTot``, ``ISTot``, ``IBSCBSTot``, ``vNFTot``; NT 2025.002)
    # são opcionais no leiaute 4.00 e não mudam nada do que se valida aqui: a DANFE os imprime
    # (``fiscal_danfe.document_from_xml``). Recusar a nota por eles derrubava a bobina de nota válida.
    return root
