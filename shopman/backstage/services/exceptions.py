"""Typed exceptions raised by backstage mutation services."""

from __future__ import annotations


class BackstageServiceError(Exception):
    """Base class for operator-surface service errors."""


class AlertError(BackstageServiceError):
    """Raised when an alert mutation cannot be applied."""


class AlertConflict(AlertError):
    """Raised when an alert action proof/key was already consumed differently."""

    def __init__(self, message: str, *, code: str = "conflict", data=None):
        super().__init__(message)
        self.code = code
        self.data = dict(data or {})


class KDSError(BackstageServiceError):
    """Raised when a KDS mutation cannot be applied."""


class KDSTicketNotFound(KDSError):
    """Ticket inexistente.

    A camada HTTP mapeia por TIPO para 404 (recurso não existe), nunca 400 —
    mesmo padrão de ``PosRecentSaleNotFound``.
    """


class KDSInstanceNotFound(KDSError):
    """Estação de KDS inexistente ou desativada (ref que sumiu num reseed ou no Admin).

    A camada HTTP mapeia por TIPO para 404: o kiosk que segue pedindo a estação
    antiga recebe "não existe", não um 500.
    """


class KDSOrderNotFound(KDSError):
    """Pedido inexistente numa ação da Saída do KDS. A camada HTTP mapeia para 404."""


class OrderError(BackstageServiceError):
    """Raised when an order mutation cannot be applied."""


class OrderConflict(OrderError):
    """Raised when the order changed state before the operator action landed.

    Ex.: recusar um pedido que a auto-confirmação acabou de confirmar. A camada
    HTTP mapeia para 409 (conflito de estado), não 400 (request inválido).
    """


class RescheduleError(OrderError):
    """Reagendamento recusado (``shop.services.reschedule.RescheduleRefused``).

    Carrega ``code`` e ``field`` (``date``/``slot``) para a resposta sair no
    dialeto ``{detail, field, errors}`` e a tela apontar a entrada certa.
    """

    def __init__(self, message: str, *, code: str = "", field: str = ""):
        super().__init__(message)
        self.code = code
        self.field = field


class CustomerNoticeError(OrderError):
    """Aviso ao cliente recusado (``shop.services.customer_notice.CustomerNoticeRefused``).

    Mesmo formato do :class:`RescheduleError`: ``field`` aponta a escolha da tela
    (``kind``, ``eta``, ``lines``).
    """

    def __init__(self, message: str, *, code: str = "", field: str = ""):
        super().__init__(message)
        self.code = code
        self.field = field


class OrderEditError(OrderError):
    """Edição da encomenda recusada (``shop.services.order_edit.EditRefused``).

    Mesmo formato do :class:`RescheduleError`: ``code`` estável para a tela
    decidir, ``field`` para apontar a entrada (``items.<n>``, ``notes``,
    ``fulfillment.<campo>``, ``date``/``slot``).
    """

    def __init__(self, message: str, *, code: str = "", field: str = ""):
        super().__init__(message)
        self.code = code
        self.field = field


class POSError(BackstageServiceError):
    """Raised when a POS mutation cannot be applied."""


class POSPermissionError(POSError):
    """Raised when a POS actor lacks permission (ex.: fechar caixa de outro)."""


class POSTerminalAmbiguous(POSError):
    """Mais de uma gaveta ativa e ninguém disse em qual se está trabalhando.

    A camada HTTP mapeia para 409 (conflito de estado), não 400 — mesmo padrão de
    ``OrderConflict`` e ``ProductionConflict``. O operador não errou nada: falta a loja
    dizer qual é o balcão dele.

    ⚠️ Só a MUTAÇÃO recusa. A leitura escolhe, porque derrubar o quadro do PDV por
    ambiguidade trocaria um problema por outro maior — ver ``pos.resolve_terminal``.
    """


class ProductionError(BackstageServiceError):
    """Raised when a production mutation cannot be applied."""


class ProductionNotFound(ProductionError):
    """Raised when a production mutation targets a resource that does not exist."""

    def __init__(self, message: str, *, resource: str, identifier: str):
        super().__init__(message)
        self.resource = resource
        self.identifier = identifier


class ProductionConflict(ProductionError):
    """Raised when the work order changed state before the operator action landed.

    Ex.: dois quiosques fechando a mesma fornada, ou o gestor estornando
    enquanto o forneiro fecha. A camada HTTP mapeia para 409 (conflito de
    estado), não 400 — mesmo padrão de ``OrderConflict``.
    """

    def __init__(self, message: str, *, code: str = "conflict", data=None):
        super().__init__(message)
        self.code = code
        self.data = dict(data or {})


class CatalogError(BackstageServiceError):
    """Raised when a catalog mutation cannot be applied."""


class AiAssistNotConfigured(BackstageServiceError):
    """Assist de IA sem credencial.

    A camada HTTP mapeia por TIPO para 503 (dependência indisponível), nunca 400 —
    o pedido do operador estava certo; falta configuração no deployment.
    """


class AiAssistError(BackstageServiceError):
    """Raised when the AI assist call fails (provider error, empty completion)."""


class RecipeBookServiceError(BackstageServiceError):
    """Recusa do inventário de receitas, já traduzida para a porta HTTP.

    Embrulha o ``RecipeBookError`` do Craftsman: ``detail`` é a mensagem ao
    operador, ``field`` o campo ofensor (``items[2].sku``) e ``code`` o código
    original, que a camada HTTP usa para escolher 400 (campo) ou 409 (estado,
    ex.: ``VERSION_NOT_DRAFT``).
    """

    def __init__(self, detail: str, *, field: str = "", code: str = ""):
        super().__init__(detail)
        self.detail = detail
        self.field = field
        self.code = code


class RecipeEntryNotFound(BackstageServiceError):
    """Receita inexistente no inventário. A camada HTTP mapeia para 404."""


class RecipeVersionNotFound(BackstageServiceError):
    """Versão inexistente na receita. A camada HTTP mapeia para 404."""


class RecipeSheetNotFound(BackstageServiceError):
    """Ficha de execução inexistente no cadastro direto. A camada HTTP mapeia para 404."""


class CatalogConflict(CatalogError):
    """Catalog snapshot changed after preview; no cells were applied."""


class CustomerMergeError(BackstageServiceError):
    """A unificação (ou o desfazer) pedida pelo Gestor não pode acontecer.

    A mensagem é a frase que o gestor lê: diz o que houve e o que ainda dá
    para fazer. A camada HTTP a devolve como ``detail`` (422).
    """


class CustomerNotFound(CustomerMergeError):
    """Cadastro inexistente. A camada HTTP mapeia para 404."""


class CustomerMutationError(BackstageServiceError):
    """Recusa de criar/editar cliente já traduzida para o Gestor."""

    def __init__(self, detail: str, *, field: str = "", code: str = "invalid_payload", owner: dict | None = None):
        super().__init__(detail)
        self.detail = detail
        self.field = field
        self.code = code
        # O cadastro dono do contato recusado (``{ref, name}``), para a tela levar até ele.
        self.owner = dict(owner) if owner else None


class CustomerGroupMutationError(BackstageServiceError):
    """Recusa de criar/editar grupo comercial já traduzida para o Gestor."""

    def __init__(self, detail: str, *, field: str = "", code: str = "invalid_payload", owner: dict | None = None):
        super().__init__(detail)
        self.detail = detail
        self.field = field
        self.code = code
        # O cadastro dono do contato recusado (``{ref, name}``), para a tela levar até ele.
        self.owner = dict(owner) if owner else None


class POSClosePending(POSError):
    """O caixa tem coisa pendurada que quem fecha ainda não conferiu (P2-11, WP-E11).

    A camada HTTP mapeia para 409 com ``error.code = "cash_close_pending"`` e a
    lista do que falta conferir: o pedido está certo, o estado do caixa é que
    mudou desde a última leitura da tela (uma comanda foi à cozinha, um troco foi
    pedido). ``pendencies`` são os dicts de ``close_pendencies``.
    """

    def __init__(self, message: str, *, pendencies: list[dict]):
        super().__init__(message)
        self.pendencies = list(pendencies)
