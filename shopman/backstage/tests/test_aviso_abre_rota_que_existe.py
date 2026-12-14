"""O toque num aviso abre uma tela que existe, nunca a página de erro (#5156).

O backend escolhe o ``action_url`` do aviso; quem serve o caminho é um app Nuxt.
Nada ligava um ao outro: o aviso de acesso à conta apontava para
``/account/sign-ins``, rota que nenhuma superfície tem, e o toque no push abria
"Esta página não existe" na Central.

Esta trava lê as páginas das superfícies (``surfaces/<app>/app/pages``) e confere,
para cada aviso que o backend produz, que o caminho existe no app aonde ele chega:

- categoria com base própria (``_CATEGORY_BASE_SETTING``): o app daquela base;
- categoria sem base (``sign_in``, ``system``): caminho relativo, resolvido pelo
  worker contra o app inscrito, então TODO app que assina a categoria no
  ``nuxt.config.ts`` tem de servir o caminho.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.utils import timezone
from shopman.doorman.models import PinCredential

from shopman.backstage.services import sign_in_audit
from shopman.backstage.tests.support import trust_station
from shopman.shop.handlers.notification_push import _CATEGORY_BASE_SETTING, _push_payload
from shopman.shop.models import Channel, NotificationCategory, Shop, UserNotification
from shopman.shop.services import (
    concierge_handoff_alerts,
    kds_alerts,
    order_acceptance_alerts,
    user_notifications,
)

User = get_user_model()

SURFACES = Path(__file__).resolve().parents[3] / "surfaces"
UNLOCK = "/api/v1/backstage/operator/unlock/"
POS_PERM = "cashman.operate_pos"

_PUSH_CATEGORIES = re.compile(r"push:\s*\{.*?categories:\s*\[(?P<list>[^\]]*)\]", re.S)


def _registry() -> dict[str, dict]:
    return json.loads((SURFACES / "registry.json").read_text(encoding="utf-8"))["surfaces"]


def _routes(surface_dir: str) -> list[tuple[str, ...]]:
    """As rotas de página do app, um tuple de segmentos por arquivo de ``app/pages``."""
    pages = SURFACES / surface_dir / "app" / "pages"
    routes = []
    for file in sorted(pages.rglob("*.vue")):
        segments = list(file.relative_to(pages).with_suffix("").parts)
        if segments and segments[-1] == "index":
            segments.pop()
        routes.append(tuple(segments))
    return routes


def _serves(surface_dir: str, path: str) -> bool:
    """O app tem página para ``path``? ``[x]`` casa um segmento; ``[...x]``, o resto."""
    wanted = tuple(part for part in urlsplit(path).path.split("/") if part)
    for route in _routes(surface_dir):
        if route and route[-1].startswith("[..."):
            head = route[:-1]
            if len(wanted) >= len(head) and _segments_match(head, wanted[: len(head)]):
                return True
        elif len(route) == len(wanted) and _segments_match(route, wanted):
            return True
    return False


def _segments_match(route: tuple[str, ...], wanted: tuple[str, ...]) -> bool:
    return all(r.startswith("[") or r == w for r, w in zip(route, wanted, strict=True))


def _subscribers(category: str) -> list[str]:
    """Os diretórios dos apps que assinam ``category`` no push (``nuxt.config.ts``)."""
    found = []
    for spec in _registry().values():
        config = SURFACES / spec["dir"] / "nuxt.config.ts"
        match = _PUSH_CATEGORIES.search(config.read_text(encoding="utf-8")) if config.exists() else None
        if match and category in re.findall(r"[\"']([a-z_]+)[\"']", match.group("list")):
            found.append(spec["dir"])
    return found


def _push_destinations(category: str) -> list[str]:
    """Os apps aonde o toque no push de ``category`` pode chegar."""
    base_setting = _CATEGORY_BASE_SETTING.get(category)
    if base_setting:
        return [spec["dir"] for spec in _registry().values() if spec.get("base_url_env") == base_setting]
    return _subscribers(category)


def _missing(notification: UserNotification) -> list[str]:
    """Os apps que NÃO servem o caminho do push deste aviso (vazio = o toque abre tela)."""
    target = _push_payload(notification)["action_url"]
    return [
        f"{surface}: {target}"
        for surface in _push_destinations(notification.category)
        if not _serves(surface, target)
    ]


class LeitorDeRotasTests(TestCase):
    """O leitor enxerga as páginas de verdade; sem isto, a trava passaria vazia."""

    def test_a_central_serve_o_inicio_e_nada_mais(self):
        self.assertTrue(_serves("hub-nuxt", "/"))
        self.assertFalse(_serves("hub-nuxt", "/nao-existe"))

    def test_segmento_dinamico_casa_um_segmento_so(self):
        self.assertTrue(_serves("orders-nuxt", "/PED-123"))
        self.assertTrue(_serves("marketing-nuxt", "/announcements/7#review"))
        self.assertFalse(_serves("marketing-nuxt", "/announcements/7/extra"))

    def test_o_aviso_de_acesso_chega_a_algum_app(self):
        """Sem assinante, a conferência do aviso de acesso não conferiria nada."""
        self.assertIn("hub-nuxt", _push_destinations(NotificationCategory.SIGN_IN))


class AvisoDeAcessoAbreTelaQueExisteTests(TestCase):
    """#5156: sucesso, recusa, bloqueio e revogação levam a uma tela que existe."""

    def setUp(self):
        Shop.objects.create(name="Test Shop", brand_name="Test")
        Channel.objects.create(ref="pdv", name="PDV", is_active=True)
        trust_station(self.client, "pdv-main")
        self.op = User.objects.create_user("ana", password="senha-forte-123", is_staff=True, first_name="Ana")
        PinCredential.set_for(self.op, "1234")
        self.op.user_permissions.add(
            Permission.objects.get(content_type__app_label="cashman", codename="operate_pos")
        )

    def _unlock(self, pin):
        return self.client.post(UNLOCK, {"operator_id": self.op.pk, "pin": pin, "perm": POS_PERM})

    def test_todo_aviso_de_acesso_aponta_para_rota_que_o_app_serve(self):
        self._unlock("1234")
        self._unlock("0000")
        sign_in_audit.notify_pin_locked(self.op, timezone.now())
        sign_in_audit.revoke_access(user=self.op, requested_by=self.op)

        avisos = list(UserNotification.objects.filter(category=NotificationCategory.SIGN_IN))
        self.assertGreaterEqual(len(avisos), 3, "o cenário tem de produzir os avisos de acesso")
        sem_tela = sorted({linha for aviso in avisos for linha in _missing(aviso)})
        self.assertEqual(sem_tela, [], "aviso de acesso aponta para rota que o app não serve")


class AvisoDeCondicaoAbreTelaQueExisteTests(TestCase):
    """Os avisos de condição (anúncio, lote, cozinha, pedido) levam a página do app de destino."""

    #: Uma referência de exemplo por condição com destino. Condição nova entra aqui.
    SAMPLES = {
        user_notifications.ANNOUNCEMENT_REVIEW: "announcement:7",
        user_notifications.PRODUCTION_QUALITY_REVIEW: "work_order:7",
        user_notifications.MARKETING_SECOND_CONTROL: "marketing_confirmation:abc123",
        **dict.fromkeys(kds_alerts.CONDITIONS, kds_alerts.source_ref(7)),
        **dict.fromkeys(order_acceptance_alerts.CONDITIONS, order_acceptance_alerts.source_ref("PED-123")),
        **dict.fromkeys(concierge_handoff_alerts.CONDITIONS, concierge_handoff_alerts.source_ref(7)),
    }

    def test_toda_condicao_com_destino_tem_exemplo(self):
        self.assertEqual(set(user_notifications.CONDITION_DESTINATIONS), set(self.SAMPLES))

    def test_o_caminho_de_cada_condicao_existe_no_app_de_destino(self):
        tiles = {spec["hub_tile"]: spec["dir"] for spec in _registry().values() if spec.get("hub_tile")}
        sem_tela = []
        for condition, (tile, _label) in user_notifications.CONDITION_DESTINATIONS.items():
            path = user_notifications._known_deep_link(condition, self.SAMPLES[condition])
            self.assertTrue(path, f"{condition}: o exemplo não gerou caminho")
            if not _serves(tiles[tile], path):
                sem_tela.append(f"{condition} -> {tiles[tile]}: {path}")
        self.assertEqual(sem_tela, [], "aviso de condição aponta para rota que o app não serve")
