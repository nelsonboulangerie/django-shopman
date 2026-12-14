"""O operador sabe quantas tentativas de PIN restam, em toda porta do próprio PIN (#2382, PDV-20).

O doorman conta as falhas e expõe ``PinCredential.attempts_remaining``. O destrave já
dizia "Restam N tentativas antes da trava" (#2143), mas a troca de PIN ("PIN atual
incorreto.") e o "Perdi meu crachá" ("PIN inválido.") contam para a MESMA trava e
calavam quantas restavam: a pessoa só descobria travada.
"""

import json

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase, override_settings
from shopman.doorman.models import PinCredential

from shopman.backstage.tests.support import trust_station
from shopman.shop.models import Channel, Shop

User = get_user_model()

CHANGE = "/api/v1/backstage/operator/pin/change/"
BADGE_LOST = "/api/v1/backstage/operator/badge/lost/"


@override_settings(RATELIMIT_ENABLE=False)
class TentativasRestamTests(TestCase):
    def setUp(self):
        Shop.objects.create(name="Test Shop", brand_name="Test")
        Channel.objects.create(ref="pdv", name="PDV", is_active=True)
        trust_station(self.client, "pdv-main")
        user = User.objects.create_user("ana", password="x", is_staff=True, first_name="Ana")
        PinCredential.set_for(user, "1234")
        user.user_permissions.add(Permission.objects.get(content_type__app_label="cashman", codename="operate_pos"))
        self.ana = User.objects.get(pk=user.pk)
        self.max = PinCredential.objects.get(user=self.ana).max_attempts

    def _change(self, current_pin: str):
        return self.client.post(
            CHANGE,
            json.dumps({"operator_id": self.ana.pk, "current_pin": current_pin, "new_pin": "5678"}),
            content_type="application/json",
        )

    def _badge_lost(self, pin: str):
        return self.client.post(
            BADGE_LOST,
            json.dumps({"operator_id": self.ana.pk, "pin": pin, "confirm": True}),
            content_type="application/json",
        )

    def test_troca_de_pin_com_o_atual_errado_diz_quantas_restam(self):
        resp = self._change("0000")

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"]["code"], "invalid_current")
        self.assertEqual(
            resp.json()["detail"], f"PIN atual incorreto. Restam {self.max - 1} tentativas antes da trava."
        )

    def test_troca_de_pin_avisa_a_ultima_tentativa_no_singular(self):
        for _ in range(self.max - 2):
            self._change("0000")

        resp = self._change("0000")

        self.assertEqual(resp.json()["detail"], "PIN atual incorreto. Resta 1 tentativa antes da trava.")

    def test_perdi_meu_cracha_com_pin_errado_diz_quantas_restam(self):
        resp = self._badge_lost("0000")

        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.json()["error"]["code"], "operator_pin_invalid")
        self.assertEqual(resp.json()["detail"], f"PIN incorreto. Restam {self.max - 1} tentativas antes da trava.")

    def test_as_portas_somam_na_mesma_conta(self):
        """Errar na troca e depois no crachá: a frase conta as duas falhas."""
        self._change("0000")

        resp = self._badge_lost("0000")

        self.assertEqual(resp.json()["detail"], f"PIN incorreto. Restam {self.max - 2} tentativas antes da trava.")
