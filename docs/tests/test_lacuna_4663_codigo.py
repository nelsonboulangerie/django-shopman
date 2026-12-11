"""Aceite da lacuna #4663, parte 2: o aceite do drift prende os valores do vivo.

Falha no main de antes porque o teste montava o vivo copiando o próprio arquivo e
não exigia o merchant nem a ordem dos hosts do vivo. Passa quando o aceite do
drift usa os literais de 09/12, que é o que o gate mediu no app 40b86e35.
"""

from pathlib import Path

ACEITE_DO_DRIFT = Path(__file__).resolve().parents[2] / "shopman/shop/tests/test_do_spec_drift_check.py"
MERCHANT = "0c7b8e5f-de76-42e5-b5b3-d24a726b66f7"
HOSTS = "img.nelsonboulangerie.com.br,sistema.boulangerie.com.br"


def _texto() -> str:
    return ACEITE_DO_DRIFT.read_text(encoding="utf-8")


def test_o_aceite_do_drift_tem_os_literais_do_vivo():
    texto = _texto()
    assert MERCHANT in texto
    assert HOSTS in texto
    assert "_LIVE_MERCHANT" in texto
    assert "_LIVE_MEDIA_HOSTS" in texto


def test_o_vivo_de_dezembro_usa_os_literais_em_vez_de_copiar_o_arquivo():
    texto = _texto()
    assert 'live_envs["IFOOD_MERCHANT_ID"]["value"] = _LIVE_MERCHANT' in texto
    assert 'live_envs["SHOPMAN_MARKETING_MEDIA_HOSTS"]["value"] = _LIVE_MEDIA_HOSTS' in texto


def test_o_arquivo_e_preso_aos_valores_do_vivo():
    assert "def test_alpha_spec_pins_the_live_merchant_and_media_hosts_of_december_9" in _texto()
