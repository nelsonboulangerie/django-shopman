"""Leitor do CEST: devolve, como veio, a página do Convênio ICMS 142/2018 no CONFAZ.

Roda no Google Cloud, em São Paulo, porque o CONFAZ não aceita conexão do servidor da loja (medido em 24/12/2026).
O endereço é este, fixo; nada do pedido é lido. Só entra quem o Google deixou invocar (``README.md``). Quem confere e
decide é o ``fiscalman``. Falha do CONFAZ volta como 502 com o motivo em ``Confaz-Error``: sem esse cabeçalho, a falha é
do próprio leitor.
"""

import http.client
import ssl

HOST = "www.confaz.fazenda.gov.br"
PATH = "/legislacao/convenios/2018/CV142_18"
MAX_BYTES = 12 * 1024 * 1024  # hoje, 0,9 MB
TIMEOUT = 10  # cada espera; a função inteira tem o prazo do serviço


def read_confaz(request):
    source = http.client.HTTPSConnection(HOST, timeout=TIMEOUT)
    try:
        source.request("GET", PATH, headers={"User-Agent": "fiscal-tables/1.0"})
        answer = source.getresponse()
        if answer.status != 200:
            return _failed(f"http-{answer.status}")
        body = answer.read(MAX_BYTES + 1)
    except ssl.SSLError:
        return _failed("certificate")
    except TimeoutError:
        return _failed("timeout")
    except (OSError, http.client.HTTPException):
        return _failed("connection")
    finally:
        source.close()
    if len(body) > MAX_BYTES:
        return _failed("too-big")
    # Tamanho declarado que não se lê também conta como página que não chegou direito.
    if not body.rstrip().endswith(b"</html>") or answer.getheader("Content-Length") not in {None, str(len(body))}:
        return _failed("cut")
    return body, 200, {"Content-Type": "application/octet-stream"}


def _failed(why):
    return "", 502, {"Confaz-Error": why}
