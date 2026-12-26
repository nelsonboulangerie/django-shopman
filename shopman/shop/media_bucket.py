"""O balde de arquivos (Cloudflare R2), fechado, com endereço fixo para a foto pública."""

from __future__ import annotations

from storages.backends.s3 import S3Storage

from shopman.shop.media_uploads import is_public, stable_address


class PrivateBucketStorage(S3Storage):
    """A URL assinada vence em uma hora; a da foto pública é gravada no banco e não pode vencer."""

    def url(self, name, parameters=None, expire=None, http_method=None):
        if is_public(name):
            return stable_address(name)
        return super().url(name, parameters=parameters, expire=expire, http_method=http_method)
