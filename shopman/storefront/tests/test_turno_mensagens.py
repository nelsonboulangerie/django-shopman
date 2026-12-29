"""O canal de texto do turno (DEV-2026-2004): a resposta neutra vira mensagens."""
from importlib.util import find_spec


def test_as_mensagens_saem_na_ordem_e_a_ia_rele_sem_o_codigo():
    assert find_spec("shopman.storefront.concierge.turn_text"), "o canal de texto do turno ainda não mora no repositório"
    from shopman.shop.conversational.turn import Block, Choices, Option, Reply
    from shopman.storefront.concierge.turn_text import messages
    reply = Reply(parts=["Tem complemento?"], house=["Aviso."], blocks=[
        Block("order", "Pedido registrado."), Block("payment_code", "000201ABC", alone=True, read="(código)"), Block("review", "Posso registrar?", asks=True)],
        choices=Choices("days", "Que dia?", (Option("a", "hoje"), Option("b", "amanhã"))))
    assert messages(reply) == ["Pedido registrado.\n\nAviso.\n\nTem complemento?\n\nPosso registrar?\n\n1. hoje\n2. amanhã", "000201ABC"]
    assert messages(reply, str.upper)[1] == "(código)" and "TEM COMPLEMENTO?" in messages(reply, str.upper)[0]
    assert messages(Reply(choices=reply.choices)) == ["Que dia?\n1. hoje\n2. amanhã"]
    assert messages(Reply()) == []


def test_a_ia_nao_rele_o_codigo_nem_o_que_e_pessoal_em_parte_nenhuma():
    assert find_spec("shopman.storefront.concierge.turn_text"), "o canal de texto do turno ainda não mora no repositório"
    from shopman.shop.conversational.turn import Block, Choices, Option, Reply
    from shopman.storefront.concierge.turn_text import messages
    code = Reply(parts=["Pague aqui"], blocks=[Block("payment_code", "000201ABC")])  # quem cria não disse nada: vai sozinho, e a IA lê o aviso
    assert messages(code) == ["Pague aqui", "000201ABC"] and messages(code, str.strip) == ["Pague aqui", "(código para copiar)"]
    place = Reply(house=["Entregar na Rua A"], blocks=[Block("order", "Vai para a Rua A")], choices=Choices("x", "Confirma Rua A?", (Option("1", "Rua A"),)))
    assert "Rua A" not in messages(place, lambda text: text.replace("Rua A", "[endereço 1]"))[0]


def test_os_tipos_so_usam_a_biblioteca_padrao():
    spec = find_spec("shopman.shop.conversational.turn")
    assert spec, "os tipos do turno ainda não moram no repositório"
    import ast
    import sys
    from pathlib import Path
    tree = ast.parse((Path(spec.origin).parent / "types.py").read_text(encoding="utf-8"))
    used = {name.split(".")[0] for node in ast.walk(tree) for name in (
        [alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module] if isinstance(node, ast.ImportFrom) and not node.level else [])}
    assert used <= sys.stdlib_module_names | {"__future__"}
