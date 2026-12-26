"""O arquivo que a equipe envia só é aceito onde ele fica guardado.

O disco do servidor é refeito a cada deploy, e o ``/media/`` nem é servido em produção: a foto "guardada" ali já nascia
quebrada, e a tela dizia que tinha dado certo. Sem armazenamento durável (``config/media_storage.py``), o padrão é este
backend, que recusa gravar. Como todo envio passa pelo ``default_storage``, uma porta nova já nasce coberta.
"""

from __future__ import annotations

from django.core.files.storage import FileSystemStorage, default_storage

NOT_STORED = "A foto não foi guardada: o armazenamento de arquivos ainda não está ligado. A atual continua. Avise o responsável."
LOGO_NOT_STORED = "O logotipo não foi guardado: o armazenamento de arquivos ainda não está ligado. O atual continua. Avise o responsável."


class UploadNotStored(Exception):
    """O envio foi recusado porque não há onde guardar o arquivo."""


class NoDurableStorage(FileSystemStorage):
    """Lê o que houver no disco e recusa toda gravação."""

    accepts_uploads = False

    def _save(self, name, content):
        raise UploadNotStored(NOT_STORED)


def accepts_uploads() -> bool:
    return getattr(default_storage, "accepts_uploads", True)
