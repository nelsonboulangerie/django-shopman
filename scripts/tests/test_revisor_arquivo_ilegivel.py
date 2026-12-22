import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import revisor  # noqa: E402


@pytest.mark.parametrize("conteudo", [None, b"{ n\xc3\xa3o \xc3\xa9 json", b"\xff\xfe", b"[]", b"null", b'"APROVA"', b"[" * 20000 + b"]" * 20000])
def test_arquivo_ilegivel_ou_nao_objeto_so_recusa_e_nao_toca_o_status(monkeypatch, tmp_path, capsys, conteudo):
    chamadas = []
    monkeypatch.setattr(revisor, "gh", lambda *a: chamadas.append(a) or "")  # nem lê o PR, nem posta status
    monkeypatch.setattr(revisor, "_REPO_SLUG", "dono/repo")
    monkeypatch.setattr("tmp_orfaos.varrer", lambda *a: None)
    arquivo = tmp_path / "v.json"  # None: o arquivo não existe
    if conteudo is not None:
        arquivo.write_bytes(conteudo)
    try:
        codigo = revisor.main(["veredito", "--pr", "7", "--arquivo", str(arquivo)])
    except Exception as exc:  # noqa: BLE001  o traceback é o defeito
        raise AssertionError(f"traceback: {type(exc).__name__}: {exc}") from None
    assert codigo == 1 and chamadas == []
    assert "erro não previsto" not in capsys.readouterr().err  # recusa, não a saída por exceção do ponto único
