"""Aceite da DEV-2026-1590 (#5705): o boot do maintenance_worker não roda os system checks.

Os checks carregam o URLconf inteiro (views, DRF, esquema da API), que nenhum passo do ciclo usa: no boot
medido em 23/12 (macOS) eles somaram 68 MB ao pico, num contêiner de 512 MB cujo pai já nasce com 321 MB
de pico. Quem confere o projeto antes de cada deploy é o job `release` (`check --deploy`).
"""

from __future__ import annotations

from django.core.management import ManagementUtility

from shopman.shop.management.commands import maintenance_worker


def test_o_boot_do_worker_pelo_manage_py_nao_roda_os_system_checks(monkeypatch):
    rodados: list[object] = []
    ciclos: list[bool] = []
    monkeypatch.setattr("django.core.checks.run_checks", lambda *args, **kwargs: rodados.append(kwargs) or [])
    monkeypatch.setattr(maintenance_worker.Command, "_loop", lambda self, interval, once: ciclos.append(once))

    ManagementUtility(["manage.py", "maintenance_worker", "--once"]).execute()

    assert ciclos == [True], "o comando não chegou ao ciclo pelo caminho do manage.py"
    assert rodados == [], (
        "o boot do worker rodou os system checks: carrega o URLconf inteiro, que o ciclo não usa, "
        "num contêiner de 512 MB"
    )
