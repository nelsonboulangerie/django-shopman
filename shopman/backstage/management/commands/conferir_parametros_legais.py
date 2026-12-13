"""Põe lado a lado o que o sistema ASSUME e o que a norma DIZ.

Quem tem a responsabilidade de cumprir a lei é o gestor, não o repositório. Este
comando existe para que a conferência seja um trabalho de minutos: ele mostra,
para cada parâmetro, de qual norma veio, o que o sistema assume hoje, quando
alguém conferiu pela última vez, e **o endereço para ler a norma**.

    python manage.py conferir_parametros_legais
    python manage.py conferir_parametros_legais --vencidos
    python manage.py conferir_parametros_legais --alertar

⚠️ **Ele não decide se a norma mudou.** Não existe fonte pública consultável que
responda isso para as normas que nos interessam — medido em 08/09/2026:

- o SRU do **LexML** (que modela revogação) está atrás de verificação anti-bot
  do Senado e não responde a chamada de servidor;
- o **dados abertos do Senado** responde JSON e serve para LEI FEDERAL (a
  10.674/2003 está lá), mas **não cobre RDC da ANVISA** — e três dos nossos
  quatro parâmetros são RDC.

Então a conferência é humana, e o papel do sistema é **não deixar ninguém
esquecer** e reduzir o trabalho ao clique. Automatizar a detecção de
substituição fica como passo seguinte, provavelmente com auxílio de IA lendo a
página da norma — está escrito no plano, não prometido aqui.
"""

from __future__ import annotations

from datetime import date

from django.core.management.base import BaseCommand
from django.utils import timezone

from shopman.shop.legal_parameters import (
    DIAS_DE_AVISO,
    JANELA_DE_REVISAO_DIAS,
    PARAMETROS,
    a_vencer,
    vencidos,
)


class Command(BaseCommand):
    help = "Confronta os parâmetros do sistema com as normas de onde vieram."

    def add_arguments(self, parser):
        parser.add_argument("--vencidos", action="store_true", help="Só os que passaram do prazo.")
        parser.add_argument(
            "--alertar", action="store_true",
            help=(
                "Cria OperatorAlert para o gestor quando houver vencido ou dentro da "
                f"antecedência de {DIAS_DE_AVISO} dias."
            ),
        )

    def handle(self, *args, **opts):
        hoje = timezone.localdate()
        alvo = vencidos(hoje) if opts["vencidos"] else list(PARAMETROS)

        if not alvo:
            self.stdout.write(self.style.SUCCESS("Nenhum parâmetro vencido."))
            self.stdout.write(
                f"Todos conferidos há menos de {JANELA_DE_REVISAO_DIAS} dias. "
                "Rode sem `--vencidos` para ver a lista inteira."
            )
            if opts["alertar"]:
                self._alertar(hoje)
            return

        for p in alvo:
            idade = (hoje - p.conferido_em).days
            venceu = p.vencido_em(hoje)
            faltam = p.dias_para_vencer(hoje)
            if venceu:
                marca = self.style.ERROR("VENCIDO")
            elif faltam == 0:
                marca = self.style.WARNING("vence hoje")
            elif faltam <= DIAS_DE_AVISO:
                marca = self.style.WARNING(f"vence em {faltam} dias")
            else:
                marca = self.style.SUCCESS("em dia")

            self.stdout.write("")
            self.stdout.write(self.style.MIGRATE_HEADING(f"{p.chave}  [{marca}]"))
            self.stdout.write(f"  norma ......... {p.norma}")
            self.stdout.write(f"  o sistema usa . {p.valor}")
            self.stdout.write(f"  conferido ..... {p.conferido_em} por {p.conferido_por} ({idade} dias)")
            if p.fonte:
                self.stdout.write(f"  ler em ........ {p.fonte}")
            if p.urn:
                self.stdout.write(f"  urn ........... {p.urn}")
            if p.nota:
                for linha in _quebra(p.nota, 74):
                    self.stdout.write(f"  nota .......... {linha}" if linha == _quebra(p.nota, 74)[0]
                                      else f"                 {linha}")

        velhos = [p for p in alvo if p.vencido_em(hoje)]
        proximos = [p for p in alvo if 0 <= p.dias_para_vencer(hoje) <= DIAS_DE_AVISO]
        self.stdout.write("")
        if velhos:
            self.stdout.write(self.style.ERROR(f"{len(velhos)} parâmetro(s) precisam de conferência."))
            self.stdout.write(
                "Ao conferir: leia a norma, confirme (ou corrija) o valor e atualize "
                "`conferido_em`/`conferido_por` em `shopman/shop/legal_parameters.py`.\n"
                "⚠️ Mexer só na data sem ler é o defeito que esta rotina existe para impedir."
            )
        elif proximos:
            self.stdout.write(
                self.style.WARNING(
                    f"{len(proximos)} parâmetro(s) vencem em até {DIAS_DE_AVISO} dias."
                )
            )
        else:
            self.stdout.write(self.style.SUCCESS("Todos em dia."))
        if opts["alertar"]:
            self._alertar(hoje)

    def _alertar(self, hoje: date):
        """O lembrete tem de chegar a QUEM responde pela lei, não só ao CI.

        Teste vermelho é visto por quem programa. A obrigação é do gestor, então
        o vencimento, e a antecedência dele, viram alerta na superfície dele.
        """
        # ⚠️ Este comando mora no BACKSTAGE, e não é detalhe de arrumação: o
        # `shop` NÃO pode importar o `backstage` (regra de dependência do
        # CLAUDE.md, cobrada por `test_import_boundaries`). Quem lê os parâmetros
        # é o shop; quem ALERTA o gestor é o backstage, então o comando fica do
        # lado que pode enxergar os dois.
        from shopman.backstage.models import OperatorAlert
        from shopman.shop.services.observability import create_operator_alert

        velhos = vencidos(hoje)
        # `a_vencer` já exclui os vencidos; o filtro deixa a lista explícita se a
        # janela mudar de sinal.
        proximos = [p for p in a_vencer(hoje) if p not in velhos]
        pendentes = velhos + proximos
        if not pendentes:
            self._resolver_aberto()
            return

        # Crítico nos dois estágios: é o e-mail do `critical_alerts` que faz o
        # aviso chegar a quem não abre o sino. A mensagem muda quando o prazo
        # vence, e o alerta aberto é atualizado em vez de multiplicado.
        severidade = "critical"
        mensagem = _mensagem_de_conferencia(velhos, proximos)

        # ⚠️ Um alerta por vez, não um por dia. O worker roda a cada ciclo; sem
        # esta guarda o gestor receberia a mesma cobrança todo dia até conferir,
        # e alerta que se repete é alerta que se aprende a ignorar. Se o estágio
        # mudou (antecedência virou vencimento), o alerta aberto é atualizado em
        # vez de multiplicado.
        ja_aberto = (
            OperatorAlert.objects.filter(
                type="legal_parameter_stale",
                acknowledged=False,
                resolved_at__isnull=True,
            )
            .order_by("-created_at")
            .first()
        )
        if ja_aberto is not None:
            if ja_aberto.message == mensagem and ja_aberto.severity == severidade:
                self.stdout.write("  (já há alerta aberto para o gestor; não repito)")
                return
            from shopman.shop.adapters import alert as alert_adapter

            if alert_adapter.revise(ja_aberto.pk, message=mensagem, severity=severidade):
                self.stdout.write(self.style.WARNING("  alerta do gestor atualizado."))
                return

        create_operator_alert(
            type="legal_parameter_stale",
            severity=severidade,
            message=mensagem,
            # O dedupe é o alerta aberto acima: repetir o texto calaria uma
            # segunda pessoa com a mesma pergunta.
            stamp_dedupe=False,
        )
        self.stdout.write(self.style.WARNING("  alerta criado para o gestor."))

    def _resolver_aberto(self) -> None:
        """Sem parâmetro vencido nem a vencer, a causa do aviso acabou: ele fecha.

        Sem isto, um alerta de antecedência ficaria aberto depois da conferência e
        silenciaria o aviso do trimestre seguinte.
        """
        from shopman.backstage.models import OperatorAlert
        from shopman.shop.adapters import alert as alert_adapter

        abertos = list(
            OperatorAlert.objects.filter(
                type="legal_parameter_stale", resolved_at__isnull=True
            ).values_list("pk", flat=True)
        )
        for pk in abertos:
            alert_adapter.resolve_pk(
                pk, actor="sistema: parâmetros legais conferidos"
            )
        if abertos:
            self.stdout.write(
                self.style.SUCCESS("  alerta do gestor resolvido: parâmetros conferidos.")
            )


def _norma_curta(p) -> str:
    """A norma em uma linha. O identificador basta no alerta; o resto vai no comando."""
    return p.norma.split("(")[0].split(",")[0].split(";")[0].strip()


def _mensagem_de_conferencia(velhos, proximos) -> str:
    """Diz o estado de cada grupo: vencido e a vencer não são a mesma coisa."""
    partes = []
    if velhos:
        partes.append(f"{len(velhos)} parâmetro(s) de lei passaram da conferência")
    if proximos:
        partes.append(
            f"{len(proximos)} parâmetro(s) de lei vencem em até {DIAS_DE_AVISO} dias"
        )
    chaves = ", ".join(
        f"{p.chave} ({_norma_curta(p)})" for p in [*velhos, *proximos]
    )
    return (
        f"{' e '.join(partes)}: {chaves}. "
        "A legislação muda; parâmetro velho faz o sistema ensinar a errar. "
        "Leia a norma em docs/reference/normas/ e rode "
        "`manage.py conferir_parametros_legais` para ver o valor e o link."
    )


def _quebra(texto: str, largura: int) -> list[str]:
    palavras, linhas, atual = texto.split(), [], ""
    for w in palavras:
        if len(atual) + len(w) + 1 > largura:
            linhas.append(atual)
            atual = w
        else:
            atual = f"{atual} {w}".strip()
    if atual:
        linhas.append(atual)
    return linhas or [""]
