"""Aceite da lacuna #4663, parte 2: o aceite do drift prende os valores do vivo.

Falha no main de antes porque o teste montava o vivo copiando o próprio arquivo
e não exigia o merchant nem a ordem dos hosts do vivo. Passa quando o aceite do
drift usa os literais de 09/12, medidos no app 40b86e35. Os casos de
comportamento rodam o caso do vivo com um spec antigo (tem de cair) e com o spec
de 09/12 (tem de passar), em vez de procurar texto no arquivo.
"""

import copy
import importlib.util
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parents[2]
ACEITE_DO_DRIFT = RAIZ / "shopman/shop/tests/test_do_spec_drift_check.py"
EVIDENCE = RAIZ / "docs/coordination/EVIDENCE/DEV-2026-285/vivo-app-40b86e35-2026-12-10.txt"
MERCHANT = "0c7b8e5f-de76-42e5-b5b3-d24a726b66f7"
HOSTS = "img.nelsonboulangerie.com.br,sistema.boulangerie.com.br"
MERCHANT_ANTIGO = "f36a17d0-e10b-4fdd-a16d-c8ffd866e59b"
HOSTS_ANTIGOS = "sistema.boulangerie.com.br,img.nelsonboulangerie.com.br"


def _modulo():
    spec = importlib.util.spec_from_file_location("aceite_do_drift", ACEITE_DO_DRIFT)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def _spec_com(tmp_path: Path, merchant: str, hosts: str):
    modulo = _modulo()
    espec = copy.deepcopy(modulo._alpha_spec())
    app_envs = {entry["key"]: entry for entry in espec["envs"]}
    app_envs["IFOOD_MERCHANT_ID"]["value"] = merchant
    app_envs["SHOPMAN_MARKETING_MEDIA_HOSTS"]["value"] = hosts
    caminho = tmp_path / "spec.yaml"
    caminho.write_text(yaml.safe_dump(espec), encoding="utf-8")
    return modulo, caminho


def test_os_literais_do_vivo_estao_no_aceite():
    modulo = _modulo()
    assert getattr(modulo, "_LIVE_MERCHANT", None) == MERCHANT
    assert getattr(modulo, "_LIVE_MEDIA_HOSTS", None) == HOSTS


def test_o_caso_do_vivo_cai_se_o_arquivo_voltar_aos_valores_antigos(tmp_path, capsys, monkeypatch):
    modulo, caminho = _spec_com(tmp_path, MERCHANT_ANTIGO, HOSTS_ANTIGOS)
    monkeypatch.setattr(modulo, "_ALPHA_SPEC", caminho)
    try:
        modulo.test_main_is_clean_against_the_live_app_of_december_9(tmp_path, capsys)
    except AssertionError:
        return
    raise AssertionError("o caso do vivo passou com o merchant antigo")


def test_o_caso_do_vivo_passa_com_os_valores_de_09_12(tmp_path, capsys, monkeypatch):
    modulo, caminho = _spec_com(tmp_path, MERCHANT, HOSTS)
    monkeypatch.setattr(modulo, "_ALPHA_SPEC", caminho)
    modulo.test_main_is_clean_against_the_live_app_of_december_9(tmp_path, capsys)


def test_a_evidencia_do_vivo_tem_os_dois_literais():
    assert EVIDENCE.is_file()
    texto = EVIDENCE.read_text(encoding="utf-8")
    assert "app: 40b86e35" in texto
    assert MERCHANT in texto
    assert HOSTS in texto
