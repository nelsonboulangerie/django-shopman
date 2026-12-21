"""A troca do PIN temporário é um interruptor da loja (dono, 21/12/2026, DEV-2026-1473).

"A questão de reset de PIN está me atrapalhando os testes práticos! Dá pra adiar isso
para o dia do Go-live (ou a véspera)?" A troca obrigatória (``must_change``) continua
sendo o fato gravado na credencial; a loja decide se cobra
(``Shop.operator_pin_forced_change``). Desligada, quem destrava com o PIN temporário
opera; religada na véspera do go-live, quem ainda não trocou é cobrado no próximo
destrave. O roteiro da véspera religa (``docs/runbooks/go-live-cutover.md``).
"""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from shopman.doorman.models import PinCredential

from shopman.backstage.tests.support import trust_station
from shopman.shop.models import Channel, Shop

User = get_user_model()

UNLOCK = "/api/v1/backstage/operator/unlock/"
SESSION = "/api/v1/backstage/operator/session/"
POS_PERM = "cashman.operate_pos"
SWITCH = "operator_pin_forced_change"


class TrocaDoPinTemporarioPelaLojaTests(TestCase):
    def setUp(self):
        self.shop = Shop.objects.create(name="Test Shop", brand_name="Test")
        Channel.objects.create(ref="pdv", name="PDV", is_active=True)
        trust_station(self.client, "pdv-main")
        self.op = User.objects.create_user("fran", is_staff=True, first_name="Fran")
        self.op.user_permissions.add(
            Permission.objects.get(content_type__app_label="cashman", codename="operate_pos")
        )
        # O PIN temporário que o gerente acabou de gerar (reset): troca pendente.
        PinCredential.set_for(self.op, "4321", must_change=True)

    def _switch(self, on: bool) -> None:
        campos = {f.name for f in Shop._meta.get_fields()}
        assert SWITCH in campos, "a loja não tem onde dizer se cobra a troca do PIN temporário"
        Shop.objects.filter(pk=self.shop.pk).update(**{SWITCH: on})
        from django.core.cache import cache

        cache.clear()

    def _destrava_e_le_a_sessao(self) -> dict:
        resp = self.client.post(UNLOCK, {"operator_id": self.op.pk, "pin": "4321", "perm": POS_PERM})
        assert resp.status_code == 200, resp.content
        return self.client.get(SESSION, {"perm": POS_PERM}).json()

    def test_desligada_o_pin_temporario_opera_sem_a_troca(self):
        self._switch(False)

        sessao = self._destrava_e_le_a_sessao()

        assert sessao["pin_must_change"] is False
        assert sessao["authorized"] is True
        # O fato fica: religar cobra quem não trocou.
        assert PinCredential.objects.get(user=self.op).must_change is True

    def test_ligada_a_troca_e_cobrada_no_destrave(self):
        self._switch(True)

        sessao = self._destrava_e_le_a_sessao()

        assert sessao["pin_must_change"] is True

    def test_loja_nova_nasce_cobrando(self):
        """O padrão é o seguro: sem ninguém desligar, a troca é exigida."""
        assert SWITCH in {f.name for f in Shop._meta.get_fields()}
        assert Shop._meta.get_field(SWITCH).default is True
