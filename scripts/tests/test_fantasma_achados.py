"""O validador de achados do cliente fantasma reprova o que sai do esquema."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fantasma"))

import validar_achados  # noqa: E402

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-210).
EXERCISES = ("scripts/fantasma/achados.schema.json", "scripts/fantasma/validar_achados.py")

BOM = {
    "papel": "cliente com pressa no celular",
    "url": "http://127.0.0.1:3765/pedido/NB-1",
    "passos": ["Abrir o cardápio", "Adicionar um item"],
    "esperado": "Prazo claro",
    "aconteceu": "Prazo sem unidade",
    "captura": "01.png",
    "gravidade": "detalhe",
    "principio": "O1",
}


def test_lista_vazia_e_achado_valido_passam():
    assert validar_achados.validar([]) == []
    assert validar_achados.validar([BOM, {**BOM, "principio": ""}]) == []


def test_reprova_campo_faltando_sobrando_e_valor_fora():
    sem = {k: v for k, v in BOM.items() if k != "esperado"}
    assert any("falta 'esperado'" in e for e in validar_achados.validar([sem]))
    assert any("fora do esquema" in e for e in validar_achados.validar([{**BOM, "extra": 1}]))
    assert validar_achados.validar([{**BOM, "gravidade": "grave"}])
    assert validar_achados.validar([{**BOM, "principio": "O7"}])
    assert validar_achados.validar([{**BOM, "passos": []}])
    assert validar_achados.validar([{**BOM, "passos": "um passo"}])
    assert validar_achados.validar([{**BOM, "captura": "log.txt"}])
    assert validar_achados.validar({"papel": "x"})


def test_main_e_capturas(tmp_path):
    arquivo = tmp_path / "2026-12-03.json"
    arquivo.write_text(json.dumps([BOM]), encoding="utf-8")
    assert validar_achados.main([str(arquivo)]) == 0
    assert validar_achados.main([str(arquivo), "--capturas"]) == 1
    (tmp_path / "01.png").write_bytes(b"x")
    assert validar_achados.main([str(arquivo), "--capturas"]) == 0
    arquivo.write_text("{", encoding="utf-8")
    assert validar_achados.main([str(arquivo)]) == 1
