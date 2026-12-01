"""Link do push: o caminho da base do app fica (ADR-052, suíte em `sistema.`)."""

from shopman.shop.handlers.notification_push import _safe_action_url


def test_subdominio_de_hoje_segue_igual():
    assert (
        _safe_action_url("/orders/12", base_url="https://gestor.example.com")
        == "https://gestor.example.com/orders/12"
    )


def test_na_suite_o_link_fica_no_caminho_do_app():
    assert (
        _safe_action_url("/orders/12", base_url="https://sistema.example.com/gestor")
        == "https://sistema.example.com/gestor/orders/12"
    )
    assert (
        _safe_action_url("/orders/12#itens", base_url="https://sistema.example.com/gestor/")
        == "https://sistema.example.com/gestor/orders/12#itens"
    )


def test_o_que_nao_e_caminho_da_casa_continua_recusado():
    assert _safe_action_url("https://outro.example.com/x", base_url="https://sistema.example.com/gestor") == "/"
    assert _safe_action_url("//outro.example.com/x", base_url="https://sistema.example.com/gestor") == "/"
    assert _safe_action_url("/x?token=1", base_url="https://sistema.example.com/gestor") == "/"
    assert _safe_action_url("/x", base_url="http://sistema.example.com/gestor") == "/x"
