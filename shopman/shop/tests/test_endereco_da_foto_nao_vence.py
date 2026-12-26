"""Aceite DEV-2026-1691: com o balde ligado, o endereço gravado da foto não vence e a foto abre por ele.

O balde é simulado por um servidor S3 de mentira, fechado como o de verdade: quem pede sem assinatura leva 403.
"""

from __future__ import annotations

import base64
import io
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

import pytest
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from storages.backends.s3 import S3Storage

from config.media_storage import media_storage

STORE = "https://www.loja.test"
SERVED = "/api/v1/storefront/media/"


@pytest.fixture
def bucket(settings):
    stored: dict[str, bytes] = {}

    class S3(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _reply(self, status: int, body: bytes = b""):
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("ETag", '"x"')
            self.send_header("Last-Modified", "Sat, 26 Dec 2026 12:00:00 GMT")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def do_PUT(self):
            stored[unquote(urlsplit(self.path).path)] = self.rfile.read(int(self.headers["Content-Length"]))
            self._reply(200)

        def do_GET(self):
            if "Authorization" not in self.headers and "X-Amz-Signature" not in self.path:
                return self._reply(403)
            body = stored.get(unquote(urlsplit(self.path).path))
            return self._reply(404) if body is None else self._reply(200, body)

        do_HEAD = do_GET

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), S3)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    keys = {"R2_ACCOUNT_ID": "conta", "R2_BUCKET": "balde", "R2_ACCESS_KEY_ID": "teste", "R2_SECRET_ACCESS_KEY": "teste"}
    config = media_storage({"SHOPMAN_MEDIA_STORAGE": "r2", **keys})
    config["OPTIONS"]["endpoint_url"] = f"http://127.0.0.1:{server.server_port}"
    settings.STORAGES = {**settings.STORAGES, "default": config}
    settings.SHOPMAN_STOREFRONT_BASE_URL = STORE
    yield stored
    server.shutdown()
    server.server_close()


def _photo() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (640, 640), "#c96").save(out, "JPEG")
    return out.getvalue()


def _opens(client, address: str):
    """O que a loja responde em ``/media/…``: ela só repassa a esta rota."""
    assert address.startswith(f"{STORE}/media/") and "?" not in address, address
    return client.get(SERVED + address.removeprefix(f"{STORE}/media/"))


def test_a_foto_do_produto_grava_endereco_fixo_e_abre_por_ele(bucket, client, db):
    from shopman.backstage.services.catalog import store_product_photo
    from shopman.shop.adapters.catalog_projection_ifood import _storage_image
    from shopman.shop.services.marketing_url_policy import safe_browser_media_url

    photo = _photo()
    saved = store_product_photo(base64.b64encode(photo).decode(), filename="Pão francês.jpg")
    served = _opens(client, saved["url"])
    assert served.status_code == 200 and served.content == photo
    assert served["Content-Type"] == "image/jpeg" and served["Cache-Control"] == "public, max-age=31536000, immutable"
    assert safe_browser_media_url(saved["url"]) == saved["url"], "o Marketing recusa o endereço da própria loja"
    assert _storage_image(saved["url"]) == photo, "o iFood lê do balde, sem dar a volta pela loja"


def test_a_foto_do_anuncio_e_o_logotipo_tambem(bucket, client, db):
    from shopman.shop.models import Shop

    announcement = default_storage.save("marketing/announcements/1/a.jpg", ContentFile(_photo()))
    assert _opens(client, default_storage.url(announcement)).status_code == 200
    shop = Shop.objects.create(name="Casa", logo=SimpleUploadedFile("logo.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>"))
    assert _opens(client, Shop.objects.get(pk=shop.pk).logo.url)["Content-Type"] == "image/svg+xml"


def test_todo_formato_aceito_abre_sem_a_lista_de_tipos_do_sistema(bucket, client, db, monkeypatch):
    """A imagem do servidor não tem ``/etc/mime.types``: ali o Python não conhece WebP."""
    import mimetypes

    from shopman.backstage.services.catalog import _PHOTO_EXTENSIONS
    from shopman.shop.models.shop import LOGO_ALLOWED_EXTENSIONS

    monkeypatch.setattr(mimetypes, "_db", mimetypes.MimeTypes())
    for extension in {f".{e}" for e in _PHOTO_EXTENSIONS.values()} | LOGO_ALLOWED_EXTENSIONS:
        address = default_storage.url(default_storage.save(f"products/a{extension}", ContentFile(b"x")))
        answer = _opens(client, address)
        assert answer.status_code == 200 and answer["Content-Type"].startswith("image/"), extension


def test_metodo_errado_recusa_no_formato_da_api(bucket, db):
    from django.test import Client

    answer = Client(enforce_csrf_checks=True).post(f"{SERVED}products/a.jpg")
    assert answer.status_code == 405 and "só abre a imagem" in answer.json()["detail"]


def test_o_que_nao_e_foto_publica_segue_fechado(bucket, client, db):
    public = default_storage.save("products/a.jpg", ContentFile(_photo()))
    assert _opens(client, default_storage.url(public)).status_code == 200
    private = default_storage.save("receipts/cliente.jpg", ContentFile(_photo()))
    assert "X-Amz-Signature=" in default_storage.url(private)
    for name in (private, "products/../receipts/cliente.jpg", "products/nada.jpg", "products/planilha.csv"):
        answer = client.get(SERVED + name)
        assert answer.status_code == 404 and "immutable" not in answer.get("Cache-Control", ""), name


def test_balde_fora_do_ar_avisa_e_nao_fica_guardado_na_borda(bucket, client, db, monkeypatch):
    address = default_storage.url(default_storage.save("products/a.jpg", ContentFile(_photo())))
    assert _opens(client, address).status_code == 200

    def down(*args, **kwargs):
        raise ConnectionError("sem rede")

    monkeypatch.setattr(S3Storage, "_open", down)
    answer = _opens(client, address)
    assert answer.status_code == 503 and answer["Cache-Control"] == "no-store" and "Tente de novo" in answer.json()["detail"]
