"""Catálogos de qualidade — a política que o core não conhece (ADR-017 §6).

O que estes testes protegem não é o CRUD: é a fronteira. O grau é o único eixo
de preço; o defeito é o único eixo de veto; e o percentual que o lote carrega é
um retrato, não um ponteiro para esta tabela.
"""

import pytest
from django.contrib import admin
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import RequestFactory
from unfold.admin import ModelAdmin

from shopman.shop.models import QualityDefect, QualityGrade

pytestmark = pytest.mark.django_db


class TestSeed:
    def test_a_escala_nasce_com_quatro_graus_ordenados(self):
        grades = list(QualityGrade.objects.order_by("-rank").values_list("ref", "label"))
        assert grades == [
            ("excellent", "Ótimo"),
            ("standard", "Normal"),
            ("fair", "Razoável"),
            ("minimal", "Mínimo"),
        ]

    def test_o_padrao_e_standard(self):
        assert QualityGrade.objects.get(is_default=True).ref == "standard"

    def test_so_os_dois_de_baixo_descontam(self):
        by_ref = {g.ref: g.markdown_percent for g in QualityGrade.objects.all()}
        assert by_ref == {"excellent": 0, "standard": 0, "fair": 20, "minimal": 50}

    def test_o_catalogo_de_defeitos_e_um_2x2_mais_tres(self):
        refs = set(QualityDefect.objects.filter(kind="loss").values_list("ref", flat=True))
        assert {"underproofed", "overproofed", "underbaked", "overbaked"} <= refs
        assert len(refs) == 7

    def test_os_motivos_de_rendimento_nascem_no_mesmo_catalogo(self):
        """#3395: três motivos para cada lista (rendeu menos ou mais, peça ou peso)."""
        counts = {}
        for kind, measure in QualityDefect.objects.exclude(kind="loss").values_list("kind", "measure"):
            counts[(kind, measure)] = counts.get((kind, measure), 0) + 1
        assert counts == {
            ("yield_shortfall", "count"): 3,
            ("yield_shortfall", "measured"): 3,
            ("yield_overshoot", "count"): 3,
            ("yield_overshoot", "measured"): 3,
        }

    def test_motivo_de_rendimento_nao_obriga_descarte(self):
        reason = QualityDefect.objects.filter(kind="yield_shortfall").first()
        reason.forces_discard = True
        with pytest.raises(ValidationError):
            reason.clean()

    def test_todo_defeito_tem_sintoma(self):
        """Sem a dica, escolher pela causa vira adivinhação."""
        assert not QualityDefect.objects.filter(kind="loss", hint="").exists()

    def test_o_sintoma_abre_linha_com_maiuscula(self):
        """A dica é a segunda linha do botão de QC: abre linha, então sentence case
        (regra de copy). Confere que a 0018 reescreveu o que a 0013 semeou."""
        hints = dict(QualityDefect.objects.filter(kind="loss").values_list("ref", "hint"))
        assert hints["underproofed"] == "Pequeno, denso, rasgou"
        assert all(hint[:1] == hint[:1].upper() for hint in hints.values())


class TestVeto:
    def test_so_contaminacao_veta(self):
        """Cosmético vende com desconto. Veto é só segurança alimentar."""
        vetoed = list(QualityDefect.objects.filter(forces_discard=True).values_list("ref", flat=True))
        assert vetoed == ["contaminated"]

    def test_marcas_de_forno_nao_vetam(self):
        """Tentar limpar às vezes danifica: a decisão é de quem tem o pão na mão."""
        assert not QualityDefect.objects.get(ref="scorch_marks").forces_discard

    def test_defeito_com_veto_nao_pode_ser_desativado_por_descuido(self):
        defect = QualityDefect.objects.get(ref="contaminated")
        defect.is_active = False
        with pytest.raises(ValidationError):
            defect.full_clean()

    def test_defeito_nao_tem_percentual(self):
        """A ausência é o contrato: um eixo só para preço."""
        assert not hasattr(QualityDefect(), "markdown_percent")


class TestInvariantes:
    def test_dois_padroes_nao_convivem(self):
        with pytest.raises(IntegrityError), transaction.atomic():
            QualityGrade.objects.create(ref="other", label="Outro", rank=99, is_default=True)

    def test_rank_e_unico(self):
        with pytest.raises(IntegrityError), transaction.atomic():
            QualityGrade.objects.create(ref="other", label="Outro", rank=30)

    def test_percentual_acima_de_cem_e_recusado(self):
        with pytest.raises(IntegrityError), transaction.atomic():
            QualityGrade.objects.create(ref="absurd", label="Absurdo", rank=5, markdown_percent=101)

    def test_rank_ordena_sem_depender_de_tupla_literal(self):
        """A hierarquia mora aqui agora — não mais duplicada em código."""
        grades = list(QualityGrade.objects.all())
        assert grades[0].ref == "excellent"
        assert grades[-1].ref == "minimal"
        assert all(grades[i].rank > grades[i + 1].rank for i in range(len(grades) - 1))

    def test_grau_padrao_nao_pode_ser_desativado(self):
        grade = QualityGrade.objects.get(is_default=True)
        grade.is_active = False
        with pytest.raises(ValidationError):
            grade.full_clean()


class TestRotuloMudaCodigoFica:
    def test_trocar_rotulo_nao_toca_no_codigo(self):
        grade = QualityGrade.objects.get(ref="fair")
        grade.label = "Aceitável"
        grade.save()

        grade.refresh_from_db()
        assert grade.ref == "fair"
        assert grade.label == "Aceitável"

    def test_nada_em_qualitygrade_aponta_para_lote(self):
        """O lote carrega o número que recebeu; esta tabela é só a origem dele."""
        assert not any(f.is_relation for f in QualityGrade._meta.get_fields() if f.concrete)


class TestQualityAdmin:
    def test_sem_veto_nao_promete_venda_nem_desconto(self, client):
        from shopman.shop.models import Shop

        Shop.objects.create(name="Loja")
        user = User.objects.create_superuser("quality-safety-admin")
        client.force_login(user)
        defect_admin = admin.site._registry[QualityDefect]
        defect = QualityDefect.objects.get(ref="underbaked")
        assert defect_admin.veto_display(defect) == "avaliar pelo grau"
        assert defect_admin.veto_display(QualityDefect(forces_discard=True)) == "descarta"

        response = client.get(f"/admin/shop/qualitydefect/{defect.pk}/change/")
        assert response.status_code == 200
        assert "Miolo cru ou outra condição imprópria para consumo exige descarte" in response.content.decode()

    def test_seed_nao_classifica_miolo_cru_como_defeito_cosmetico(self):
        from config.management.commands.seed import QUALITY_DEFECTS

        underbaked = next(item for item in QUALITY_DEFECTS if item[0] == "underbaked")
        assert underbaked[2] == "Pálido, mas próprio para consumo"
        assert underbaked[3] is False

    def test_motivos_de_rendimento_do_seed_sao_os_da_migracao(self):
        import importlib

        from django.apps import apps

        from config.management.commands.seed import QUALITY_YIELD_REASONS

        migration = importlib.import_module("shopman.shop.migrations.0148_motivos_de_rendimento_no_catalogo")
        assert tuple(QUALITY_YIELD_REASONS) == tuple(migration.YIELD_REASONS)
        migration.unseed_yield_reasons(apps, None)
        assert not QualityDefect.objects.exclude(kind="loss").exists()

    def test_admin_deixa_criar_e_corrigir_tipo_e_unidade_do_motivo(self):
        defect_admin = admin.site._registry[QualityDefect]
        fields = {
            field
            for _title, options in defect_admin.fieldsets
            for row in options["fields"]
            for field in (row if isinstance(row, tuple) else (row,))
        }
        assert {"kind", "measure"} <= fields
        assert "kind" in defect_admin.list_filter

    def test_catalogs_use_unfold_and_keep_historical_refs(self):
        request = RequestFactory().get("/admin/shop/quality/")
        request.user = User.objects.create_superuser("quality-admin")

        for model in (QualityGrade, QualityDefect):
            model_admin = admin.site._registry[model]
            assert isinstance(model_admin, ModelAdmin)
            assert model_admin.has_delete_permission(request) is False
            fixed = ("ref", "kind") if model is QualityDefect else ("ref",)
            assert model_admin.get_readonly_fields(request, model.objects.first()) == fixed

    def test_quality_policy_fields_are_structured(self):
        grade_admin = admin.site._registry[QualityGrade]
        defect_admin = admin.site._registry[QualityDefect]

        grade_fields = {
            field
            for _title, options in grade_admin.fieldsets
            for row in options["fields"]
            for field in (row if isinstance(row, tuple) else (row,))
        }
        defect_fields = {
            field
            for _title, options in defect_admin.fieldsets
            for row in options["fields"]
            for field in (row if isinstance(row, tuple) else (row,))
        }
        assert {"rank", "markdown_percent", "is_default", "is_active"} <= grade_fields
        assert {"hint", "forces_discard", "position", "is_active"} <= defect_fields
