"""Sondagem de numeração NFC-e por série — resolve o limbo de migração.

Ao migrar de sistema, ninguém consegue "cravar" o último número emitido de uma
série; a numeração automática (painel Focus) exige exatamente esse dado. Este
comando descobre a fronteira EMITINDO sondas com ``numero`` explícito:

- SEFAZ rejeita por **duplicidade** → número já usado. Rejeição não consome
  número nem cria documento — custo ZERO. Avança para o próximo.
- SEFAZ **autoriza** → achamos o primeiro número livre. A sonda é cancelada na
  sequência (janela de 30 min) — consome exatamente 1 número, o custo aceito.

Uso (o operador informa a série e o palpite dos últimos relatórios):

    python manage.py fiscal_probe_numbering --serie 1 --start 4800
    python manage.py fiscal_probe_numbering --serie 1 --start 4800 --max-probes 50

O passo é linear (palpite costuma errar por pouco); ``--max-probes`` é o teto: 1 em
produção, 30 em homologação. Em produção, rodar com a loja FECHADA (a sonda
autorizada e cancelada é um documento fiscal real; o cancelamento a neutraliza).

O comando só termina bem com a sonda CANCELADA. Se o cancelamento falha, termina em
erro com a chave e o prazo; se a resposta da emissão se perde, pergunta à Focus pela
referência antes de concluir. Repetir o mesmo comando é seguro: a Focus reconhece a
referência, e a sonda que ficou valendo é achada e cancelada.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from shopman.shop.services.fiscal import cancellation_window_minutes
from shopman.shop.services.fiscal_contingency import PENDING_STATUS as CONTINGENCY_PENDING

logger = logging.getLogger(__name__)

PROBE_ITEM = {
    "sku": "SONDA-NUMERACAO",
    "name": "Sonda de numeracao (cancelar)",
    "qty": "1",
    "unit": "UN",
    "unit_price_q": 10,
    "total_q": 10,
    # Pao (producao propria) — NCM valido para o CNPJ da padaria.
    "fiscal": {
        "ncm": "19059090", "cfop": "5102", "unit": "UN", "icms_origem": "0",
        "icms_situacao_tributaria": "102",
        "pis_situacao_tributaria": "99", "cofins_situacao_tributaria": "99",
    },
}

_DUPLICITY_MARKERS = ("duplicidade", "539")


class Command(BaseCommand):
    help = "Descobre o próximo número NFC-e livre de uma série emitindo sondas (duplicidade = grátis)."

    def add_arguments(self, parser):
        parser.add_argument("--serie", required=True, help="Série NFC-e a sondar (ex.: 1).")
        parser.add_argument("--start", type=int, required=True, help="Número inicial (palpite dos relatórios).")
        parser.add_argument(
            "--max-probes", type=int, default=None,
            help="Máximo de tentativas (padrão: 1 em produção, 30 em homologação).",
        )
        parser.add_argument(
            "--gallop",
            action="store_true",
            help=(
                "Palpite distante: dobra o passo em duplicidades consecutivas e fecha com "
                "busca binária. Cada número LIVRE testado autoriza+cancela uma nota — "
                "grátis em homologação; em produção prefira o linear com palpite bom."
            ),
        )

    def handle(self, *args, **options):
        from shopman.shop.adapters import fiscal_focusnfe as focus

        config = focus._get_config()
        missing = focus._missing_config(config)
        if missing:
            raise CommandError(f"Focus NFe sem configuração: {', '.join(missing)}")

        backend = focus.FocusNFeBackend()
        # O destino de verdade, não o rótulo: ``base_url`` vence ``environment``.
        env = "homologacao" if backend.is_homologation else "producao"
        serie = str(options["serie"]).strip()
        number = int(options["start"])
        max_probes = max(1, int(options["max_probes"] or (30 if backend.is_homologation else 1)))

        self.stdout.write(
            f"Ambiente: {env} | CNPJ {focus._focus_cnpj_emitente(config)} | série {serie} | "
            f"sondando a partir de {number}, até {max_probes} tentativa(s)"
        )
        if number < 1:
            raise CommandError("--start deve ser >= 1")

        self._focus = focus
        self._config = config
        self._backend = backend
        self._serie = serie
        self._probes = 0
        self._max_probes = max_probes
        self._cancelled: list[int] = []

        gallop = bool(options["gallop"])
        last_used = None  # maior número CONFIRMADO usado (legado)
        step = 1
        consecutive_used = 0

        # Fase 1 — avanço: duplicidade é grátis; passo dobra no modo gallop.
        while True:
            free = self._probe(number)
            if free:
                first_free = number
                break
            last_used = number
            consecutive_used += 1
            if gallop and consecutive_used >= 4:
                step = min(step * 2, 512)
            number += step

        # Fase 2 — gallop pulou? Busca binária fecha a fronteira exata.
        if last_used is not None and first_free - last_used > 1:
            lo, hi = last_used, first_free
            while hi - lo > 1 and self._probes < self._max_probes:
                mid = (lo + hi) // 2
                if self._probe(mid):
                    hi = mid
                else:
                    lo = mid
            last_used = lo

        consumed_max = max(self._cancelled) if self._cancelled else last_used or 0
        next_free = consumed_max + 1
        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS(
            f"RESULTADO — série {serie}: último número USADO (legado) = "
            f"{last_used if last_used is not None else f'< {options['start']} (nenhum usado a partir do palpite)'}"
        ))
        if self._cancelled:
            self.stdout.write(
                f"Sondas autorizadas e CANCELADAS (números consumidos): {sorted(self._cancelled)}"
            )
        self.stdout.write(self.style.SUCCESS(
            f"→ Configure a série {serie} para iniciar em {next_free} "
            "(painel Focus → numeração; ou emita com numero explícito)."
        ))
        if last_used is not None and next_free - last_used > 2:
            self.stdout.write(
                f"→ Buraco {last_used + 1}–{next_free - 1} nunca emitido (exceto sondas canceladas): "
                "se o contador pedir, inutilize a faixa (endpoint de inutilização da Focus)."
            )

    def _probe(self, number: int) -> bool:
        """Emite sonda no nº; True se estava LIVRE (autorizada e cancelada)."""
        if self._probes >= self._max_probes:
            raise CommandError(
                f"Teto de {self._max_probes} sondas atingido — rode de novo a partir de {number} "
                "ou aumente --max-probes."
            )
        self._probes += 1
        probe_ref = f"PROBE-S{self._serie}-N{number}"
        result = self._emit_probe(self._focus, self._config, probe_ref, self._serie, number)
        just_now = result.success
        if not result.success and not self._is_duplicity(result) and (
            result.status == "processing" or str(result.error_code or "").startswith("focus_nfe_http_")
        ):
            status, result = self._ask_focus(probe_ref, lost=result.error_message)
            if status == "cancelado":
                self.stdout.write(f"  nº {number}: a sonda já existia e está cancelada na Focus.")
                self._cancelled.append(number)
                return True

        if result.success:
            self._cancel_probe(probe_ref, number, result, just_now=just_now)
            return True

        if self._is_duplicity(result):
            self.stdout.write(f"  nº {number}: usado (duplicidade — custo zero)")
            return False

        raise CommandError(
            f"Sonda nº {number} rejeitada por outro motivo ({result.error_code}): {result.error_message}"
        )

    @staticmethod
    def _is_duplicity(result) -> bool:
        message = str(result.error_message or "").lower()
        return any(marker in message for marker in _DUPLICITY_MARKERS)

    def _consult(self, probe_ref: str):
        """``(status, resultado)`` da nota na Focus; status vazio quando ela não respondeu."""
        focus = self._focus
        try:
            response = focus._request("GET", focus._nfce_path(probe_ref, self._config, consult=True), None, self._config)
        except Exception as exc:
            logger.warning("fiscal_probe: consulta falhou ref=%s: %s", probe_ref, exc)
            return "", focus._document_error_result(exc)
        return str(response.get("status") or "").strip().lower(), focus._document_result(response, self._config)

    def _ask_focus(self, probe_ref: str, *, lost: str):
        """A emissão não teve resposta que sirva: a nota existe? Só a Focus sabe."""
        status, found = self._consult(probe_ref)
        if status in {"autorizado", "cancelado", "erro_autorizacao"}:
            return status, found
        if found.error_code == "focus_nfe_http_404":
            raise CommandError(
                f"A sonda {probe_ref} não saiu: a Focus não tem essa nota. Motivo: {lost}. "
                "Corrija a causa e rode este mesmo comando de novo."
            )
        raise CommandError(
            f"NÃO SEI SE A NOTA SAIU: a emissão da sonda {probe_ref} ficou sem resposta ({lost}), e a consulta "
            f"à Focus também não respondeu ({found.error_message}). Não abra a venda. Rode este mesmo comando de "
            f"novo: ele acha a nota, se ela existir, e a cancela. O prazo é de {cancellation_window_minutes()} "
            f"minutos da emissão. Se continuar assim, procure {probe_ref} no painel da Focus e cancele por lá."
        )

    def _cancel_probe(self, probe_ref: str, number: int, result, *, just_now: bool) -> None:
        if result.status == CONTINGENCY_PENDING:
            raise CommandError(
                f"A SEFAZ está fora do ar e a Focus emitiu a sonda {probe_ref} em contingência (chave "
                f"{result.access_key}): o nº {number} ainda não foi conferido. Quando a SEFAZ voltar, rode este "
                "mesmo comando de novo, logo em seguida: ele acha a nota e a cancela."
            )
        self.stdout.write(self.style.SUCCESS(f"  nº {number}: LIVRE (sonda autorizada, chave {result.access_key})"))
        cancel = self._backend.cancel(
            reference=probe_ref,
            reason="Sonda de numeracao em migracao de sistema - documento sem circulacao",
        )
        # A resposta do cancelamento também se perde: a Focus diz se ele valeu.
        if not cancel.success and self._consult(probe_ref)[0] != "cancelado":
            raise CommandError(
                f"A SONDA FICOU VALENDO: a nota nº {number} da série {self._serie} foi autorizada e o "
                f"cancelamento falhou ({cancel.error_message}). Chave: {result.access_key}. Referência: "
                f"{probe_ref}. Prazo para cancelar: {self._deadline(result, just_now=just_now)}. Rode este mesmo "
                "comando de novo: ele acha a nota e tenta cancelar. Se não der, cancele no painel da Focus. "
                "Passado o prazo, só nota de estorno, com o contador."
            )
        self._cancelled.append(number)
        self.stdout.write(f"  nº {number}: sonda cancelada (protocolo {cancel.protocol_number or 'na Focus'}).")

    def _deadline(self, result, *, just_now: bool) -> str:
        """Até que horas dá para cancelar. Sem a hora da autorização, só a duração: chutar a hora esconderia o atraso."""
        window = cancellation_window_minutes()
        dated = self._focus._with_authorization_date(result, self._config)
        authorized_at = parse_datetime(str(dated.authorization_date or "")) or (timezone.now() if just_now else None)
        if authorized_at is None:
            return f"{window} minutos da autorização"
        if timezone.is_naive(authorized_at):
            authorized_at = timezone.make_aware(authorized_at)
        return f"até {timezone.localtime(authorized_at + timedelta(minutes=window)):%Hh%M}, {window} minutos da autorização"

    @staticmethod
    def _emit_probe(focus, config, probe_ref: str, serie: str, number: int):
        """Emite a sonda com numero/serie EXPLÍCITOS (bypass da numeração automática)."""
        payload = focus._build_nfce_payload(
            config=config,
            reference=probe_ref,
            items=[dict(PROBE_ITEM)],
            customer={},
            payment={"method": "cash", "amount_q": PROBE_ITEM["total_q"]},
            additional_info="SONDA DE NUMERACAO - MIGRACAO DE SISTEMA",
        )
        payload["serie"] = serie
        payload["numero"] = str(number)
        try:
            response = focus._request("POST", focus._nfce_path(probe_ref, config), payload, config)
        except Exception as exc:  # HTTPError 422 etc. viram resultado estruturado
            logger.warning("fiscal_probe: request falhou ref=%s: %s", probe_ref, exc)
            return focus._document_error_result(exc)
        return focus._document_result(response, config)
