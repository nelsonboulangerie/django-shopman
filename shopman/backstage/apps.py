"""Django AppConfig for the Shopman backstage (operator-facing surfaces)."""

from __future__ import annotations

from django.apps import AppConfig


class BackstageConfig(AppConfig):
    name = "shopman.backstage"
    label = "backstage"
    verbose_name = "Operação"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        # Busca sem acento no SQLite (GES-12): o Postgres dobra com TRANSLATE.
        from django.db.backends.signals import connection_created

        from shopman.backstage.projections.customers import register_sqlite_fold

        connection_created.connect(register_sqlite_fold, weak=False, dispatch_uid="backstage.customers.sqlite_fold")

        from django.db.models.signals import pre_delete, pre_save
        from shopman.buyman.models import Material
        from shopman.craftsman.models import RecipeVersion
        from shopman.orderman.models import Fulfillment, Order

        from shopman.backstage.services.delivery_devices import guard_dispatch
        from shopman.backstage.services.purchase import close_internal_requests_for_uncounted

        pre_save.connect(
            close_internal_requests_for_uncounted,
            sender=Material,
            weak=False,
            dispatch_uid="backstage.purchase.close_internal_requests_for_uncounted",
        )

        for model in (Order, Fulfillment):
            pre_save.connect(
                guard_dispatch, sender=model, weak=False, dispatch_uid=f"backstage.delivery_device.{model.__name__}"
            )

        # A nota da receita aponta para a versão por ``<ref>@<n>``; versão
        # apagada leva a nota junto (D11 + D24).
        from shopman.backstage.services.recipe_ratings import forget_deleted_version

        pre_delete.connect(
            forget_deleted_version,
            sender=RecipeVersion,
            weak=False,
            dispatch_uid="backstage.recipe_rating.forget_deleted_version",
        )

        # "Não tenho o produto para oferecer": o que muda essa resposta é
        # estoque ou reserva. Reserva que expira por varredura em massa não
        # emite signal — quem cobre esse buraco é a reconciliação periódica
        # no maintenance_worker (services/shelf_outages.reconcile_outages).
        from django.db.models.signals import post_save
        from shopman.cashman.signals import entry_recorded, shift_closed, shift_opened
        from shopman.stockman.models import Hold, Move

        from shopman.backstage.handlers import (
            on_entry_for_pos_event,
            on_hold_for_shelf_outage,
            on_move_for_shelf_outage,
            on_shift_closed,
            on_shift_opened,
        )

        post_save.connect(
            on_move_for_shelf_outage,
            sender=Move,
            dispatch_uid="backstage.shelf_outage.on_move",
            weak=False,
        )
        post_save.connect(
            on_hold_for_shelf_outage,
            sender=Hold,
            dispatch_uid="backstage.shelf_outage.on_hold",
            weak=False,
        )

        # Incidentes (DEV-2026-066): alerta com remédio na lista fechada ganha o
        # acionador (Directive ``incident.act``), que chama o gesto do domínio e confere.
        from shopman.orderman import registry as directive_registry

        from shopman.backstage.incidents.act import IncidentActHandler, on_alert_saved
        from shopman.backstage.models import OperatorAlert
        from shopman.shop import fact_context

        directive_registry.register_directive_handler(IncidentActHandler())
        fact_context.follow_directives()
        post_save.connect(
            on_alert_saved,
            sender=OperatorAlert,
            dispatch_uid="backstage.incidents.on_alert_saved",
            weak=False,
        )

        # Esgotado/pausa abriu ou fechou: a Fila do Gestor relê "Agora no
        # cardápio" (o publish espera o commit, ADR-016).
        from shopman.backstage.models import ShelfOutage
        from shopman.shop.handlers._sse_emitters import emit_orders_menu_update

        def _on_outage_saved(sender, instance, **kwargs):
            emit_orders_menu_update()

        post_save.connect(
            _on_outage_saved,
            sender=ShelfOutage,
            dispatch_uid="backstage.shelf_outage.orders_menu_sse",
            weak=False,
        )

        # Os fatos de caixa que outra estação precisa ver (pedido de troco,
        # devolução entregue, turno aberto/fechado) são anunciados por quem OUVE
        # o livro, e não por quem grava: o `cashman` não sabe o que é SSE, e o
        # balcão não deve precisar lembrar de anunciar. Os sinais já saem no
        # commit; o publish ainda espera o `on_commit` (ADR-016).
        entry_recorded.connect(
            on_entry_for_pos_event,
            dispatch_uid="backstage.pos_event.on_entry",
            weak=False,
        )
        shift_opened.connect(
            on_shift_opened,
            dispatch_uid="backstage.pos_event.on_shift_opened",
            weak=False,
        )
        shift_closed.connect(
            on_shift_closed,
            dispatch_uid="backstage.pos_event.on_shift_closed",
            weak=False,
        )

        # A tolerância do caixa: o veredito nasce DEPOIS do fechamento cego, por
        # quem ouve o livro, e vai só para quem audita (services/cash_tolerance.py).
        from shopman.backstage.services import cash_tolerance

        shift_closed.connect(
            cash_tolerance.on_shift_closed,
            dispatch_uid="backstage.cash_tolerance.on_shift_closed",
            weak=False,
        )
        entry_recorded.connect(
            cash_tolerance.on_entry_recorded,
            dispatch_uid="backstage.cash_tolerance.on_entry_recorded",
            weak=False,
        )
        # O sensor da gaveta que volta a ler fecha o aviso "parou de responder" do terminal (#5728).
        from shopman.backstage.services.pos import on_entry_closes_drawer_blind

        entry_recorded.connect(
            on_entry_closes_drawer_blind,
            dispatch_uid="backstage.pos.on_entry_closes_drawer_blind",
            weak=False,
        )

        # A DANFE da entrega sai pela impressora do despacho, pelo relay, sem
        # depender de onde o Gestor está aberto. Duas portas, porque a ordem
        # varia: a nota autoriza depois do despacho (o normal) ou o pedido é
        # despachado com a nota já autorizada. Ver services/order_danfe.py.
        from shopman.orderman.signals import order_changed

        from shopman.backstage.services.order_danfe import on_nfce_authorized, on_order_changed
        from shopman.shop.signals import nfce_authorized

        nfce_authorized.connect(
            on_nfce_authorized,
            dispatch_uid="backstage.order_danfe.on_nfce_authorized",
            weak=False,
        )
        # A nota do balcão autorizou e a venda pediu papel: a DANFE fica devida
        # até a tela contar o fim (DEV-2026-1488, services/pos_print_outcome.py).
        from shopman.backstage.services.pos_print_outcome import on_nfce_authorized as paper_due_on_nfce

        nfce_authorized.connect(
            paper_due_on_nfce,
            dispatch_uid="backstage.pos_print_outcome.on_nfce_authorized",
            weak=False,
        )
        order_changed.connect(
            on_order_changed,
            dispatch_uid="backstage.order_danfe.on_order_changed",
            weak=False,
        )

        # A Via Cozinha: o posto do KDS sem tela recebe cada ticket impresso na
        # impressora escolhida no posto, pelo relay. Receiver próprio, fora dos
        # emissores de SSE: imprimir e avisar a tela são efeitos independentes.
        # Ver services/kitchen_ticket_print.py.
        from django.db.models.signals import post_save

        from shopman.backstage.models import KDSTicket
        from shopman.backstage.services.kitchen_ticket_print import on_ticket_saved

        post_save.connect(
            on_ticket_saved,
            sender=KDSTicket,
            dispatch_uid="backstage.kitchen_ticket_print.on_ticket_saved",
            weak=False,
        )

        # Postos de trabalho: todo caixa é um posto (o Terminal novo ganha o seu
        # posto Caixa), e um caixa novo não toma o ref de um posto sem caixa —
        # senão os dispositivos daquele posto abririam a gaveta dele. Ver
        # models/workstation.py.
        from shopman.cashman.models import Terminal

        from shopman.backstage.services.workstations import (
            ensure_cash_desk_workstation,
            guard_terminal_ref,
        )

        pre_save.connect(
            guard_terminal_ref,
            sender=Terminal,
            dispatch_uid="backstage.workstation.guard_terminal_ref",
            weak=False,
        )
        post_save.connect(
            ensure_cash_desk_workstation,
            sender=Terminal,
            dispatch_uid="backstage.workstation.ensure_cash_desk",
            weak=False,
        )

        # Trilha de acesso: quem entrou, por qual porta, de onde. O sucesso vem
        # do signal do PRÓPRIO Django — os quatro caminhos de operador (senha do
        # Admin, senha do app, PIN, crachá) terminam todos em `login()`, então
        # um caminho de login escrito amanhã já nasce coberto e nenhuma view
        # precisa lembrar de gravar. Cliente não entra: o receiver filtra staff.
        from django.contrib.auth.signals import user_logged_in, user_login_failed

        from shopman.backstage.services.sign_in_audit import (
            on_user_logged_in,
            on_user_login_failed,
        )

        user_logged_in.connect(
            on_user_logged_in,
            dispatch_uid="backstage.sign_in_audit.on_logged_in",
            weak=False,
        )
        user_login_failed.connect(
            on_user_login_failed,
            dispatch_uid="backstage.sign_in_audit.on_login_failed",
            weak=False,
        )

        # A curadoria do backstage (de-paras, vocabulário de consumo, salão)
        # entra no cofre de dados curados do shop (shopman.shop.backup).
        from shopman.backstage.backup_resources import register_backstage_resources

        register_backstage_resources()

        # A revisão campo a campo da sugestão do GTIN entra por cima do Admin de
        # Produto que o Core registrou. Precisa ser aqui, no ready() do último
        # app: as abas fiscal e social também são compostas em ready(), e o
        # autodiscover do admin roda antes de todos eles.
        from shopman.backstage.admin.material_enrichment import (
            install_material_enrichment_review,
        )
        from shopman.backstage.admin.may_contain import install_may_contain_admin
        from shopman.backstage.admin.product_enrichment import install_enrichment_review
        from shopman.backstage.admin.product_options import install_product_options_admin
        from shopman.backstage.admin.recipe_nutrition import install_recipe_nutrition_admin
        from shopman.backstage.admin.scale_code import install_scale_code_admin

        install_recipe_nutrition_admin()
        install_product_options_admin()
        install_scale_code_admin()
        install_may_contain_admin()
        install_enrichment_review()
        install_material_enrichment_review()

        # "É da equipe: <operador>" no cadastro do cliente (decisão do dono,
        # 24/11/2026): a coorte interna dos experimentos da loja vem daqui.
        from shopman.backstage.admin.customer_team import install_customer_team_link

        install_customer_team_link()
