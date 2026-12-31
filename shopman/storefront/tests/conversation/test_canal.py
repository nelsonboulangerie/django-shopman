"""A prova roda no canal de venda em que o produto atende. O erro que esta trava segura passou por duas pessoas: a conversa da
prova de fechamento nascia em `web`, o produto atende em `whatsapp`, e os dois canais aceitam pedidos de modos diferentes."""
from __future__ import annotations

import re
from pathlib import Path

from django.conf import settings

from . import gemea, p5

HERE = Path(__file__).parent
PROOFS = ("p5.py", "p6.py", "p7.py", "p8.py", "cegas.py", "gemea.py", "net.py", "review.py")


def test_the_proof_sells_in_the_channel_the_product_serves():
    assert settings.SHOPMAN_CONCIERGE["channel_ref"] == p5.CHANNEL, "o padrão do produto mudou de canal: a prova tem de mudar junto"


def test_no_proof_names_a_channel_by_hand():
    """Quem precisa do canal usa `p5.CHANNEL`. Um nome de canal escrito à mão numa prova é como o erro voltaria."""
    named = re.compile(r"""channel_ref["']?\s*[=:]\s*["'](\w+)["']""")
    found = {name: named.findall((HERE / name).read_text(encoding="utf-8")) for name in PROOFS}
    assert not any(found.values()), found
    assert 'CHANNEL = "whatsapp"' in (HERE / "p5.py").read_text(encoding="utf-8"), "o canal da prova mora num lugar só"


def test_the_site_twin_runs_the_site_in_the_channel_of_the_conversation():
    """O esperado sai das portas do site com o canal do site igual ao da conversa; a variável é a que a configuração lê."""
    assert gemea.SITE_CHANNEL_ENV in (HERE.parents[3] / "config" / "settings.py").read_text(encoding="utf-8")
    source = (HERE / "gemea.py").read_text(encoding="utf-8")
    assert "SITE_CHANNEL_ENV: p5.CHANNEL" in source and "assert STOREFRONT_CHANNEL_REF == p5.CHANNEL" in source
