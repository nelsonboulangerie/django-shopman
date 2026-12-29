"""Os runbooks da virada dizem o que o código faz (DEV-2026-1832).

Quem comanda o dia lê o runbook, não o código. Cada caso amarra uma frase do runbook à linha que a
decide: mudou o código, o runbook reprova aqui, e não na frente do caixa. Lê texto; não toca banco,
rede nem Django.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNBOOKS = ROOT / "docs/runbooks"


def _read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def _line(name: str, start: str) -> str:
    found = [line for line in (RUNBOOKS / name).read_text(encoding="utf-8").splitlines() if line.startswith(start)]
    return found[0] if found else ""


def test_prazo_para_cancelar_a_venda_do_canario_e_o_do_pdv():
    minutes = re.search(r"^RECENT_SALE_MAX_AGE_MINUTES = (\d+)$", _read("shopman/shop/services/pos.py"), re.M).group(1)
    assert f"{minutes} min" in _line("qa-fisica-e-canario.md", "- [ ] **N3.6**")
    assert f"{minutes} min" in _line("go-live-cutover.md", "| Dia D · canário de um |")


def test_serie_da_nota_se_confere_antes_de_gravar_as_chaves():
    assert "FOCUS_NFE_NFCE_SERIE" in _read("config/settings.py")
    assert "FOCUS_NFE_NFCE_SERIE" in _read("docs/runbooks/ativar-focus-nfe.md")
    keys = _line("go-live-cutover.md", "| Dia D · chaves |")
    assert "ativar-focus-nfe.md#série-e-numeração" in keys.split("Pablo cola no painel")[0]


def test_frase_do_log_que_prova_a_credencial_do_pix_existe_no_comando():
    command = _read("shopman/shop/management/commands/efi_webhook.py")
    deploy = _line("go-live-cutover.md", "| Dia D · deploy |")
    assert "webhook do Pix cadastrado" in command and "webhook do Pix já cadastrado" in command
    assert "webhook do Pix cadastrado" in deploy and "já cadastrado" in deploy


def test_segundo_fator_fecha_so_o_admin():
    row = _line("go-live-delta-do-spec.md", "| `SHOPMAN_ADMIN_REQUIRE_2FA` |")
    assert "Fecha **só** `/admin/`" in row
    assert "/admin/" in _read("shopman/backstage/middleware_2fa.py")
