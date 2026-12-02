"""Placar da resposta às perguntas frequentes pelo motor da Nice (O5, O7).

    manage.py concierge_faq_eval                 # pelo motor, leitura do caso, de graça
    manage.py concierge_faq_eval --paid          # pelo motor, com o leitor de verdade (custa, pelo freio da casa)

Sem ``--paid``, nada chama a IA. Com ``--paid``, o leitor chama o provedor pelo propósito ``concierge``, e
o gasto passa pelo freio e pelo medidor de produção. Não grava nada além do medidor.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from shopman.storefront.concierge import faq_eval


class Command(BaseCommand):
    help = "Mede a resposta às perguntas frequentes pelo motor, com o molde que cita a FAQ publicada."

    def add_arguments(self, parser):
        parser.add_argument("--channel", default="whatsapp", help="Canal cujas FAQs valem (default whatsapp).")
        parser.add_argument("--model", default="", help="Com --paid: o modelo (default: o da rota concierge).")
        parser.add_argument("--paid", action="store_true", help="Lê com o leitor de verdade, que custa.")
        parser.add_argument("--show", type=int, default=30, help="Quantos erros e respostas mostrar.")
        parser.add_argument("--golden", default="", help="Outro arquivo de casos.")
        parser.add_argument(
            "--include-drafts",
            action="store_true",
            help="Inclui as perguntas frequentes em rascunho, SÓ no teste (nada é publicado).",
        )

    def handle(self, *args, **options):
        cases = faq_eval.load_golden(options["golden"] or None)
        client = model = None
        if options["paid"]:
            from shopman.shop import ai

            try:
                client, route_model = ai.anthropic_client("concierge", timeout=faq_eval.READ_TIMEOUT_S, max_retries=0)
            except ai.AINotConfigured as exc:
                raise CommandError(f"sem conexão de IA para a Concierge: {exc}") from exc
            model = options["model"] or route_model
        report = faq_eval.run(cases, channel_ref=options["channel"], client=client, model=model or "",
                              include_drafts=options["include_drafts"])
        self.stdout.write("═══ Perguntas frequentes pelo motor ═══")
        self.stdout.write(report.render(show=options["show"]))
        self.stdout.write("Nada foi gravado: o comando só mede.")
