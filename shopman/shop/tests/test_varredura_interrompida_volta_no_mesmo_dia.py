"""A varredura diária que morre no meio (o worker trocado num deploy) se refaz no mesmo dia, e a concluída não (#5924)."""

import time
from datetime import timedelta
from io import StringIO

import pytest
from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone

from shopman.backstage.models import OperatorAlert
from shopman.shop.adapters import alert as alert_adapter
from shopman.shop.services.dietary_from_recipe import AllergenGap

pytestmark = pytest.mark.django_db

ALLERGENS = "shopman.shop.services.dietary_from_recipe.allergen_gaps"
SWEEPS = [
    pytest.param("check_allergen_gaps", ALLERGENS, [], id="alergenos"),
    pytest.param(
        "check_ingredient_text_gaps", "shopman.shop.services.nutrition_from_recipe.ingredient_text_gaps", ([], set()),
        id="texto de ingredientes",
    ),
]


@pytest.fixture(autouse=True)
def own_cache(settings):
    settings.CACHES = {
        "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "varredura-interrompida"}
    }
    cache.clear()


@pytest.fixture
def later(monkeypatch):
    """Passa o relógio do cache e o do dia, a partir de um meio-dia, para o teste não cruzar a meia-noite."""
    noon = timezone.localtime().replace(hour=12, minute=0, second=0, microsecond=0)
    clock, real = {"passed": timedelta()}, time.time
    monkeypatch.setattr(timezone, "now", lambda: noon + clock["passed"])
    monkeypatch.setattr(time, "time", lambda: real() + clock["passed"].total_seconds())

    def advance(**delta):
        clock["passed"] += timedelta(**delta)

    return advance


class Sweeps:
    """A leitura do catálogo no lugar da de verdade: conta as varreduras inteiras e morre quando mandada."""

    def __init__(self, result):
        self.result, self.whole, self.during = result, 0, None

    def __call__(self, skus=None):
        self.whole += skus is None
        if self.during:
            self.during()
        return self.result


def run(command):
    call_command(command, stdout=StringIO())


def die():
    raise SystemExit("worker trocado no deploy")


@pytest.mark.parametrize(("command", "reader", "nothing"), SWEEPS)
def test_a_interrompida_se_refaz_no_mesmo_dia_e_a_concluida_so_no_seguinte(monkeypatch, later, command, reader, nothing):
    sweeps = Sweeps(nothing)
    monkeypatch.setattr(reader, sweeps)
    sweeps.during = die
    with pytest.raises(SystemExit):
        run(command)

    sweeps.during = None
    later(minutes=20)
    run(command)
    assert sweeps.whole == 2, "a varredura interrompida não voltou no mesmo dia"

    later(minutes=20)
    run(command)
    assert sweeps.whole == 2, "a varredura concluída rodou duas vezes no dia"

    later(days=1)
    run(command)
    assert sweeps.whole == 3


@pytest.mark.parametrize(("command", "reader", "nothing"), SWEEPS)
def test_dois_processos_ao_mesmo_tempo_nao_varrem_juntos(monkeypatch, command, reader, nothing):
    sweeps = Sweeps(nothing)
    monkeypatch.setattr(reader, sweeps)

    def other_worker():
        sweeps.during = None
        run(command)

    sweeps.during = other_worker
    run(command)
    assert sweeps.whole == 1


@pytest.mark.parametrize(("command", "reader", "nothing"), SWEEPS)
def test_a_que_atravessa_a_meia_noite_segue_unica(monkeypatch, later, command, reader, nothing):
    sweeps = Sweeps(nothing)
    monkeypatch.setattr(reader, sweeps)

    def other_worker_after_midnight():
        sweeps.during = None
        later(minutes=4)
        run(command)

    later(hours=11, minutes=58)
    sweeps.during = other_worker_after_midnight
    run(command)
    assert sweeps.whole == 1, "dois processos varreram juntos na virada do dia"

    run(command)
    assert sweeps.whole == 2, "a varredura do dia novo não aconteceu"


def test_a_conferencia_pedida_na_hora_nao_solta_a_vez_de_quem_esta_varrendo(monkeypatch):
    gap = AllergenGap(sku="KUP", name="Kouign", missing={"soja": ["Gotas de chocolate"]})
    sweeps = Sweeps([gap])
    monkeypatch.setattr(ALLERGENS, sweeps)

    def database_down(*args, **kwargs):
        raise RuntimeError("banco fora")

    def others():
        sweeps.during = None
        call_command("check_allergen_gaps", "--all", stdout=StringIO())
        run("check_allergen_gaps")

    monkeypatch.setattr(alert_adapter, "create", database_down)
    sweeps.during = others
    run("check_allergen_gaps")
    assert sweeps.whole == 2, "outro processo varreu com a varredura diária em curso"


def test_o_aviso_de_alergeno_que_nao_foi_gravado_sai_no_ciclo_seguinte(monkeypatch):
    gap = AllergenGap(sku="KUP", name="Kouign", missing={"soja": ["Gotas de chocolate"]})
    monkeypatch.setattr(ALLERGENS, lambda skus=None: [gap] if skus is None or "KUP" in skus else [])

    def database_down(*args, **kwargs):
        raise RuntimeError("banco fora")

    with monkeypatch.context() as patched:
        patched.setattr(alert_adapter, "create", database_down)
        run("check_allergen_gaps")
    assert not OperatorAlert.objects.filter(type="allergen_missing").exists()

    run("check_allergen_gaps")
    assert OperatorAlert.objects.filter(type="allergen_missing", technical_detail="KUP").count() == 1
