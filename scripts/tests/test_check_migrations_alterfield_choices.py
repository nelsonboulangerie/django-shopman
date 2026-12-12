"""Aceite da #2371: AlterField que só muda `choices` não exige o marcador expand-contract.

O check 5 do `check_migrations.py` (ADR-015) tira das violações o AlterField que não muda a coluna, com a
mesma régua do gate de deploy (`shopman.shop.migration_safety`). Tipo, null e max_length seguem exigindo.
"""
from __future__ import annotations

from django.db import migrations, models
from django.db.migrations.state import ModelState, ProjectState

from scripts import check_migrations

PATH = "shopman/shop/migrations/0007_alter.py"


def _campo(**kw) -> models.CharField:
    return models.CharField(**{"max_length": 10, **kw})


def _loader(novo: models.Field, antigo: models.Field):
    estado = ProjectState()
    estado.add_model(ModelState("shop", "Pedido", [("id", models.AutoField(primary_key=True)), ("status", antigo)]))
    op = migrations.AlterField("pedido", "status", novo)
    mig = type("Migration", (migrations.Migration,), {"__module__": "shopman.shop.migrations.0007_alter"})(
        "0007_alter", "shop"
    )
    mig.operations = [op]

    class Loader:
        disk_migrations = {("shop", "0007_alter"): mig}

        @staticmethod
        def project_state(key, at_end=True):
            assert key == ("shop", "0007_alter") and at_end is False
            return estado

    return Loader()


def _filtrar(novo, antigo):
    filtrar = getattr(check_migrations, "violations_that_change_schema", None)
    assert filtrar is not None, "check_migrations não filtra AlterField que não muda o schema"
    return filtrar([(PATH, ["AlterField"])], _loader(novo, antigo))


def test_alterfield_so_de_choices_passa_sem_marcador():
    assert _filtrar(_campo(choices=[("a", "A"), ("b", "B")]), _campo(choices=[("a", "A")])) == []


def test_alterfield_que_muda_max_length_segue_exigindo():
    assert _filtrar(_campo(max_length=20), _campo()) == [(PATH, ["AlterField"])]


def test_alterfield_que_muda_null_segue_exigindo():
    assert _filtrar(_campo(null=True), _campo()) == [(PATH, ["AlterField"])]


def test_alterfield_que_muda_tipo_segue_exigindo():
    assert _filtrar(models.TextField(), _campo()) == [(PATH, ["AlterField"])]


def test_choices_junto_com_mudanca_de_coluna_segue_exigindo():
    assert _filtrar(_campo(max_length=20, choices=[("a", "A")]), _campo()) == [(PATH, ["AlterField"])]


def test_migracao_que_o_loader_nao_acha_segue_exigindo():
    filtrar = getattr(check_migrations, "violations_that_change_schema", None)
    assert filtrar is not None
    outra = [("shopman/shop/migrations/0099_x.py", ["AlterField"])]
    assert filtrar(outra, _loader(_campo(), _campo())) == outra
