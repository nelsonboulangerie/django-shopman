"""KDS (Kitchen Display System) models."""

from __future__ import annotations

from django.db import models


class KDSInstance(models.Model):
    """Estação KDS: Prep (preparo), Picking (separação) ou Saída (``expedition``).

    A estação por onde o pedido pronto sai (entregar no balcão, despachar a
    entrega) se chama **Saída** na tela desde 26/09/2026 (decisão do dono): a
    mesma palavra em dois apps mandava gente para o app errado. O valor gravado continua ``expedition``:
    é o identificador em inglês da função (a expedição do pedido), e trocá-lo
    migraria um valor de banco, o contrato gerado do kds-nuxt e o canal de SSE
    sem mudar uma letra do que o operador lê.
    """

    TYPE_CHOICES = [
        ("prep", "Preparo"),
        ("picking", "Separação"),
        ("expedition", "Saída"),
    ]

    ref = models.SlugField("ref", max_length=50, unique=True)
    name = models.CharField("nome", max_length=200)
    type = models.CharField("tipo", max_length=20, choices=TYPE_CHOICES)
    collections = models.ManyToManyField(
        "offerman.Collection",
        blank=True,
        verbose_name="coleções",
        help_text="Categorias de produto que esta estação processa. Vazio = catch-all.",
    )
    target_time_minutes = models.PositiveIntegerField(
        "tempo alvo (min)", default=10,
        help_text="Timer fica amarelo após este tempo, vermelho após 2x.",
    )
    sound_enabled = models.BooleanField("som ativo", default=True)
    is_active = models.BooleanField("ativa", default=True)
    # Posto sem tela (decisão do dono, 26/09/2026): o posto de Lanches tem só
    # uma impressora térmica de rede. Com um terminal aqui, cada ticket que cai
    # no posto sai impresso nele — a "Via Cozinha" de
    # ``services/order_documents.py``, composta por
    # ``receipt_escpos.kitchen_ticket`` e enviada pelo relay
    # (``services/kitchen_ticket_print.py``). Vazio = o posto lê a tela do KDS.
    print_terminal = models.ForeignKey(
        "cashman.Terminal",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="kds_print_stations",
        verbose_name="impressora da estação",
        help_text=(
            "Estação sem tela: os pedidos desta estação saem impressos nesta impressora. "
            "Deixe vazio quando a estação acompanha os pedidos pela tela do KDS."
        ),
    )
    config = models.JSONField(
        "configurações", default=dict, blank=True,
        help_text="text_size, dark_mode, refresh_interval, on_print, etc.",
    )

    class Meta:
        verbose_name = "estação KDS"
        verbose_name_plural = "estações KDS"
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.get_type_display()})"


class KDSTicket(models.Model):
    """Ticket despachado para uma estação KDS com items de uma venda.

    Ancora em ``session_key`` (ref textual estável, não FK). A mesma chave
    resolve para a Session aberta (comanda em andamento) antes do commit e
    para o Order selado depois — ``Order.session_key`` é copiado verbatim no
    commit. Isso unifica o KDS para qualquer canal e permite disparo
    progressivo (prato-a-prato) a partir da comanda, sem re-apontar tickets.
    """

    STATUS_CHOICES = [
        ("pending", "Pendente"),
        ("in_progress", "Em andamento"),
        ("done", "Concluído"),
        ("cancelled", "Cancelado"),
    ]

    # Por onde o ticket foi concluído. A estação de tela conclui o próprio
    # ticket; a estação SEM tela (``KDSInstance.print_terminal``) recebe o
    # papel e quem dá baixa é outra porta (decisão do dono, 26/09/2026): a
    # Saída, o PDV ou o leitor de código da bancada. E o pedido que o Gestor
    # marca pronto por fora do KDS fecha os tickets que ficaram abertos.
    COMPLETED_VIA_STATION = "station"
    COMPLETED_VIA_EXIT = "exit"
    COMPLETED_VIA_POS = "pos"
    COMPLETED_VIA_SCANNER = "scanner"
    COMPLETED_VIA_ORDER_ADVANCED = "order_advanced"
    COMPLETED_VIA_CHOICES = [
        (COMPLETED_VIA_STATION, "Tela da estação"),
        (COMPLETED_VIA_EXIT, "Saída"),
        (COMPLETED_VIA_POS, "PDV"),
        (COMPLETED_VIA_SCANNER, "Leitor de código"),
        (COMPLETED_VIA_ORDER_ADVANCED, "Pedido avançado fora do KDS"),
    ]

    session_key = models.CharField(
        "chave da venda", max_length=64, db_index=True,
        help_text="Resolve para a Session aberta (comanda) ou o Order selado.",
    )
    kds_instance = models.ForeignKey(
        KDSInstance,
        on_delete=models.CASCADE,
        related_name="tickets",
        verbose_name="estação KDS",
    )
    items = models.JSONField(
        "items", default=list,
        help_text='[{"sku", "name", "qty", "notes", "line_id"}]',
    )
    status = models.CharField(
        "status", max_length=20, choices=STATUS_CHOICES, default="pending",
    )
    created_at = models.DateTimeField("criado em", auto_now_add=True)
    # O primeiro "Iniciar preparo" da estação, gravado no TICKET para valer também
    # na comanda ainda não paga (``Order.data["kds_started"]`` só existe com pedido).
    # É o marco que o B.I. usa para medir o preparo real, e a carga da Cozinha no
    # mesmo instante (tickets abertos em todas as estações, fora este) é a variável
    # que explica o preparo lento. Ver WP-ENTREGADOR-CHAMADA-ANTECIPADA.
    started_at = models.DateTimeField("iniciado em", null=True, blank=True)
    started_by = models.CharField("iniciado por", max_length=150, blank=True, default="")
    open_tickets_at_start = models.PositiveIntegerField(
        "tickets abertos no início", null=True, blank=True,
        help_text="Carga da Cozinha quando o preparo começou: tickets abertos em todas as estações, fora este.",
    )
    completed_at = models.DateTimeField("concluído em", null=True, blank=True)
    completed_by = models.CharField(
        "concluído por", max_length=150, blank=True, default="",
        help_text="Quem deu a baixa (usuário do operador, ou o ator do sistema).",
    )
    completed_via = models.CharField(
        "concluído pela", max_length=20, blank=True, default="",
        choices=COMPLETED_VIA_CHOICES,
    )
    cancelled_at = models.DateTimeField("cancelado em", null=True, blank=True)
    acknowledged_at = models.DateTimeField(
        "ciente em", null=True, blank=True,
        help_text="Operador deu baixa no card cancelado. Sai da tela.",
    )
    # QUEM deu "Recebi o cancelamento" (o login do operador). O Histórico de hoje
    # da estação diz "ciente 21:47 Ana"; antes só a hora ficava gravada.
    acknowledged_by = models.CharField("ciente por", max_length=150, blank=True, default="")
    # Cada Pronto desfeito (a estação reabriu o ticket, ou o Gestor desfez o pronto
    # automático): o Pronto que existia e quem o desfez. Reabrir apaga
    # ``completed_at/by/via`` do ticket, e sem esta lista o Pronto desfeito sumia sem
    # rastro. ``[{completed_at, completed_by, completed_via, undone_at, undone_by}]``,
    # datas ISO; o Histórico de hoje mostra "Pronto 21:51 → desfeito 21:58 Ana".
    # Mora no ticket (e não no ``Order.data``) porque o ticket de comanda ainda sem
    # pedido também se reabre, e a ``Session`` não leva o registro para o pedido.
    reopenings = models.JSONField("Prontos desfeitos", default=list, blank=True)
    # "Visto" da estação (K20): o aviso de pedido novo (ou de cancelamento) para
    # em TODAS as telas da estação juntas, porque fica gravado aqui e não em cada
    # dispositivo. No cancelado, vale o "Visto" posterior ao ``cancelled_at``.
    seen_at = models.DateTimeField("visto em", null=True, blank=True)
    seen_by = models.CharField("visto por", max_length=150, blank=True, default="")
    # O nome com que a estação conhece o pedido ("Mesa 5", "0042"): gravado no
    # envio e regravado quando a cozinha dá Visto na mudança. Se o nome que o
    # quadro mostra hoje é outro (a comanda foi paga e virou pedido, a linha foi
    # transferida para outra comanda, a comanda foi renomeada), o card diz "Era a
    # comanda Mesa 5" até alguém dar Visto (decisão do dono, 10/10/2026: mudança
    # no que já está na cozinha chega com alarde, nunca em silêncio). Vazio =
    # sem referência para comparar, e então nada se anuncia.
    known_ref = models.CharField("conhecido na cozinha como", max_length=150, blank=True, default="")
    # As notas do PEDIDO que a estação conhece (``{kitchen_note, customer_note}``), pela
    # mesma régua do ``known_ref``: gravadas no envio e regravadas no Visto. A nota que
    # muda depois ("alérgico a nozes") chega com o mesmo alarde da observação do item.
    # ``None`` = sem referência (ticket anterior a este campo): nada se anuncia.
    known_notes = models.JSONField("notas conhecidas na cozinha", null=True, blank=True, default=None)

    class Meta:
        verbose_name = "ticket KDS"
        verbose_name_plural = "tickets KDS"
        ordering = ["created_at"]
        permissions = [("operate_kds", "Pode operar telas KDS (check, done, expedition)")]

    def __str__(self):
        return f"KDS #{self.pk} · {self.session_key} → {self.kds_instance.ref}"

    def notes_changed(self) -> bool:
        """A nota do pedido mudou desde a que a estação conhece (``known_notes``)?"""
        from shopman.backstage.projections.kds import _order_note_changes, current_display_ref_and_notes

        _ref, notes = current_display_ref_and_notes(self.session_key)
        return notes is not None and bool(_order_note_changes(self.known_notes, notes))

    def undo_completion(self, *, actor: str) -> list[str]:
        """Volta o ticket concluído ao preparo, guardando o Pronto que existia.

        Não salva: devolve os ``update_fields`` para quem chama (que já travou a
        origem e o ticket) gravar junto do resto.
        """
        from django.utils import timezone

        self.reopenings = [
            *(self.reopenings or []),
            {
                "completed_at": self.completed_at.isoformat() if self.completed_at else "",
                "completed_by": self.completed_by,
                "completed_via": self.completed_via,
                "undone_at": timezone.now().isoformat(),
                "undone_by": str(actor or "")[:150],
            },
        ]
        self.status = "in_progress"
        self.completed_at = None
        self.completed_by = ""
        self.completed_via = ""
        return ["status", "completed_at", "completed_by", "completed_via", "reopenings"]

    def save(self, *args, **kwargs):
        if self._state.adding and self.session_key and (not self.known_ref or self.known_notes is None):
            # O nome e as notas que a estação vê agora, pelo MESMO cálculo do quadro.
            from shopman.backstage.projections.kds import current_display_ref_and_notes

            ref, notes = current_display_ref_and_notes(self.session_key)
            self.known_ref = self.known_ref or ref[:150]
            if self.known_notes is None:
                self.known_notes = notes
        super().save(*args, **kwargs)
