"""Aceite do trilho rápido da documentação que diverge do código (DEV-2026-980).

Cada teste lê o arquivo real e afirma o que o código de hoje faz: o ADR-015 descreve o gate que
reprova só o PR que toca o arquivo marcado, os seis runbooks dizem que `make diagnose-*` e
`make deploy-*` são locais, a linha do `e2e_id` cita quem o lê no estorno e o `business-rules.md`
não tem mais a lista de tópicos de pipeline que o `ChannelConfig` não tem. Falha no main de antes
e passa no PR que alinha os quatro documentos (issues #2372, #2373, #2375 e #2376).
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

RUNBOOKS_COM_COMANDO_LOCAL = (
    "postgres-lento",
    "pagamento-divergente",
    "estoque-divergente",
    "loja-estado-incorreto",
    "pedido-pago-sem-confirmacao",
    "pedido-remoto-preso",
)


def texto(caminho: str) -> str:
    return (ROOT / caminho).read_text(encoding="utf-8")


def test_adr015_diz_que_o_prazo_vencido_reprova_so_o_pr_que_toca_o_arquivo():
    adr = texto("docs/decisions/adr-015-backward-compat-policy-post-prod.md")

    assert "data vencida" in adr
    assert "marcador" in adr
    assert "fora desse formato" in adr
    assert "reprova o PR que toca o arquivo" in adr
    assert "nos demais arquivos" in adr
    assert "O calendário sozinho não deixa a CI vermelha" in adr
    assert "reprovam a CI pós-go-live" not in adr


def test_runbooks_dizem_que_diagnose_e_deploy_sao_locais():
    for nome in RUNBOOKS_COM_COMANDO_LOCAL:
        runbook = texto(f"docs/runbooks/{nome}.md")

        assert "## Onde cada comando age" in runbook, nome
        assert "Os alvos `make diagnose-*` e `make deploy-*` são **locais**" in runbook, nome
        assert "não com o app vivo" in runbook, nome
        assert "target=1" in runbook, nome


def test_data_schemas_cita_payment_efi_refund_como_leitor_do_e2e_id():
    data_schemas = texto("docs/reference/data-schemas.md")
    linha = next(
        linha for linha in data_schemas.splitlines()
        if linha.startswith("| `e2e_id`") and "EfiPixWebhookView" in linha
    )

    assert "payment_efi.refund" in linha


def test_business_rules_nao_tem_mais_o_pipeline_antigo():
    regras = texto("docs/business-rules.md")

    assert "pipeline:" not in regras
    assert "payment_confirmed:" not in regras
    assert "### 4.4 Eventos e efeitos (lifecycle)" in regras
    for fase in (
        "on_commit", "on_accepted", "on_paid", "on_preparing", "on_ready",
        "on_dispatched", "on_delivered", "on_completed", "on_cancelled", "on_returned",
    ):
        assert f"| `{fase}` |" in regras, fase

    settings = texto("docs/reference/settings.md")
    assert "| `pipeline` |" not in settings
