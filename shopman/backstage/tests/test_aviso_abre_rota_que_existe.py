"""O toque num aviso abre uma tela que existe, nunca a página de erro (#5156).

O backend escolhe o ``action_url`` do aviso; quem serve o caminho é um app Nuxt.
Nada ligava um ao outro: o aviso de acesso à conta apontava para
``/account/sign-ins``, rota que nenhuma superfície tem, e o toque no push abria
"Esta página não existe" na Central.

Esta trava lê as páginas das superfícies (``surfaces/<app>/app/pages``) e confere,
para cada aviso que o backend produz, que o caminho existe no app aonde ele chega:

- categoria com base própria (``_CATEGORY_BASE_SETTING``): o app daquela base;
- categoria sem base (``sign_in``, ``system``): o caminho sai sem endereço de app e
  o worker o resolve na ORIGEM do app inscrito (``new URL("/x", escopo)`` ignora o
  caminho do escopo). Na suíte de origem única (ADR-052) a origem é de todos, e o
  caminho cai no app dono do prefixo (``path`` do ``surfaces/registry.json``; a
  raiz é a Central). Então o app inscrito tem de ser o dono do prefixo E servir o
  caminho: app montado em ``/gestor`` que assinasse ``sign_in`` reprova aqui,
  porque o toque sairia dele.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase, override_settings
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


def _suite_owner(path: str) -> tuple[str, str]:
    """Na origem única, o app dono de ``path`` (prefixo mais longo) e o caminho dentro dele."""
    clean = "/" + urlsplit(path).path.strip("/")
    mounts = sorted(
        ((spec["path"].rstrip("/"), spec["dir"]) for spec in _registry().values() if spec.get("path")),
        key=lambda mount: len(mount[0]),
        reverse=True,
    )
    for prefix, surface in mounts:
        if clean == prefix or clean.startswith(prefix + "/"):
            return surface, clean[len(prefix):] or "/"
    raise AssertionError(f"nenhum app de operador é dono de {path}")


def _missing(notification: UserNotification) -> list[str]:
    """Por que o toque no push deste aviso NÃO abre a tela certa (vazio = abre)."""
    return _missing_for(notification.category, _push_payload(notification)["action_url"])


def _missing_for(category: str, target: str, *, subscribers: list[str] | None = None) -> list[str]:
    base_setting = _CATEGORY_BASE_SETTING.get(category)
    if base_setting:
        # Com base própria, o caminho é relativo àquele app, qualquer que seja o inscrito.
        apps = [spec["dir"] for spec in _registry().values() if spec.get("base_url_env") == base_setting]
        return [f"{surface}: {target}" for surface in apps if not _serves(surface, target)]
    problems = []
    for surface in _subscribers(category) if subscribers is None else subscribers:
        owner, inner = _suite_owner(target)
        if owner != surface:
            problems.append(f"{surface}: {target} cai em {owner}, fora do app inscrito")
        elif not _serves(surface, inner):
            problems.append(f"{surface}: {target}")
    return problems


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
        self.assertIn("hub-nuxt", _subscribers(NotificationCategory.SIGN_IN))

    def test_na_origem_unica_o_caminho_cai_no_app_dono_do_prefixo(self):
        self.assertEqual(_suite_owner("/"), ("hub-nuxt", "/"))
        self.assertEqual(_suite_owner("/gestor/PED-123"), ("orders-nuxt", "/PED-123"))
        self.assertEqual(_suite_owner("/account/sign-ins"), ("hub-nuxt", "/account/sign-ins"))

    def test_app_fora_da_raiz_que_assine_categoria_sem_base_reprova(self):
        """``new URL("/", "https://sistema.x/gestor/")`` é a Central: o toque sairia do Gestor."""
        self.assertEqual(_missing_for("sign_in", "/", subscribers=["hub-nuxt"]), [])
        self.assertEqual(
            _missing_for("sign_in", "/", subscribers=["orders-nuxt"]),
            ["orders-nuxt: / cai em hub-nuxt, fora do app inscrito"],
        )


@override_settings(RATELIMIT_ENABLE=False)
class AvisoDeAcessoAbreTelaQueExisteTests(TestCase):
    """#5156: sucesso, recusa, bloqueio e revogação levam a uma tela que existe.

    O freio por conta (5/min) fica desligado: o bloqueio do PIN nasce das recusas
    seguidas, pelo fluxo real.
    """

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

    #: Os quatro avisos de acesso, pelo começo do título de cada um.
    KINDS = (
        "Sua conta foi usada",
        "Tentativa recusada na sua conta",
        "Seu PIN foi bloqueado por tentativas",
        "Acessos da sua conta foram revogados",
    )

    def _titles(self):
        return list(
            UserNotification.objects.filter(user=self.op, category=NotificationCategory.SIGN_IN).values_list(
                "title", flat=True
            )
        )

    def test_todo_aviso_de_acesso_aponta_para_rota_que_o_app_serve(self):
        self._unlock("1234")
        # O bloqueio nasce do fluxo real: recusas seguidas até a conta travar.
        for _ in range(PinCredential.objects.get(user=self.op).max_attempts):
            self._unlock("0000")
        sign_in_audit.revoke_access(user=self.op, requested_by=self.op)

        titles = self._titles()
        for kind in self.KINDS:
            self.assertTrue(any(title.startswith(kind) for title in titles), f"o cenário não produziu: {kind}")
        avisos = list(UserNotification.objects.filter(category=NotificationCategory.SIGN_IN))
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
