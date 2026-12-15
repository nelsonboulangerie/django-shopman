"""As regras de sugestão — configuráveis, não fixas em atributo.

O motor **não conhece** natureza, sabor ou temperatura. Ele lê duas regras da
família ``RuleConfig`` e obedece ao que elas dizem; atributo novo no Admin
amplia o vocabulário das regras sem deploy. É a diferença entre "a casa decidiu
que doce pede café" morar no código e morar na configuração.

⚠️ **Regra em branco não quebra nada.** Sem pareamento cadastrado o adicional
roda só com co-ocorrência e portões — cada atributo cadastrado acrescenta sinal,
nenhum é pré-requisito.

⚠️ **O esquema é só isto: parear, exigir, pesar, filtrar por contexto e
limitar por superfície.** Regra que precise de mais virou lógica,
e lógica vai para código com teste. O Admin não é editor de fluxo — foi o
ManyChat que ensinou o preço disso.

## suggestion.complement

```python
{
  "pairings": [
    # when: a SACOLA tem cada condição (em qualquer item);
    # when_absent: a sacola NÃO tem nenhuma destas;
    # suggest: o CANDIDATO satisfaz todas. Cada lado é objeto ou lista.
    {"when": {"attr": "sabor", "value": "salgado"},
     "when_absent": [{"attr": "natureza", "value": "bebida"}],
     "suggest": [{"attr": "natureza", "value": "bebida"},
                 {"attr": "temperatura", "value": "gelado"}],
     "weight": 2},
    {"when": {"attr": "sabor", "value": "doce"}, "suggest": {"tag": "cafe"}, "weight": 2},
  ],
  "affinity_weight": 3,          # 0 desliga; o histórico só desempata
  "distinct_from_cart": ["natureza", "sabor"],
  "one_per_cart": [{"attr": "natureza", "value": "bebida"}],
  "price": "below_cart_average",
  "context": {"delivery": {"exclude": {"attr": "temperatura", "value": "gelado"}}},
  "per_surface": {"web": 1, "concierge": 1},
}
```

## suggestion.substitute

```python
{"must_match": ["sabor", "natureza"]}
```

A regra é só a fronteira da casa: substituto e item que faltou têm o mesmo
valor em cada atributo de ``must_match`` (doce por doce, pão por pão). O resto
da escolha é similaridade de catálogo e mora no Offerman
(``offerman.contrib.substitutes``), que já executa o refino aprovado pelo dono
em 04/09: a coleção pontua (peso, não ordem estrita: um de fora com palavra-chave
em comum pode passar à frente) e o de fora entra como reserva; a gramatura mais
próxima ganha, sem faixa; preço de ±30% desempata. Os botões ``prefer``, ``approximate``, ``price_band`` e
``cross_collection_when_empty`` saíram do esquema (#3766): nenhum código os
lia, e o Admin mostrava uma política que o motor não aplicava.

Item sem o atributo cadastrado (decisão de #3766): **ausência de dado não é
divergência.** A fronteira só corta quando os dois lados têm valor e eles
diferem; candidato sem valor fica, e referência sem valor não corta ninguém
(``test_substitutes_boundary``). Exigir o atributo calaria o substituto de
todo produto ainda sem cadastro.

A validação recusa atributo ou opção que não existe no registro — é o que
impede uma regra de citar ``sabour`` e falhar em silêncio para sempre.

``distinct_from_cart`` é portão: o adicional não pode ter os mesmos valores
que um item da sacola em TODOS esses atributos (croque não sugere croque). A
coleção primária igual também exclui, e essa não é configurável — é a definição
de complemento, não uma preferência da casa. ``one_per_cart`` também é portão:
se a sacola já tem um item daquela classe, outro da mesma classe não é
oferecido ("bebida com bebida acho que não", dono, 23/09).
"""

from __future__ import annotations

import logging

from shopman.shop.rules import BaseRule

logger = logging.getLogger(__name__)

COMPLEMENT_REF = "suggestion.complement"
SUBSTITUTE_REF = "suggestion.substitute"

#: O que ``price`` aceita. Preferência, não portão: os portões estão no motor
#: (visível, vendável, disponível, fora da sacola) e preço não é um deles — um
#: filtro duro de preço calaria a sugestão numa sacola barata.
PRICE_POLICIES = ("below_cart_average",)

#: Os critérios da casa (os pareamentos e pesos do dono, 04/09 e 23/09) não moram
#: aqui: são dado da Instância, no ``params`` das regras ``suggestion.complement`` e
#: ``suggestion.substitute`` do descritor (``config/instances/<ref>.json``), que o
#: ``seed`` e o ``instance_descriptor apply`` materializam. O motor só obedece.


class SuggestionRuleError(ValueError):
    """Configuração que o esquema recusa. A mensagem vai para o Admin."""


def _known_attributes() -> dict:
    """``{ref: definição}`` do registro, ou ``{}`` se ele ainda não existe.

    Vazio quando o banco não está pronto (boot, migração): a validação
    estrutural continua valendo, e a semântica volta no próximo save. Só isso
    justifica engolir a falha aqui — e mesmo assim ela vai para o log, porque
    uma validação que se desliga em silêncio é uma validação que não existe.
    """
    from django.db import OperationalError, ProgrammingError

    try:
        from shopman.shop.services import attributes

        return {d.ref: d for d in attributes.registry()}
    except (OperationalError, ProgrammingError):
        # silêncio-deliberado: tabela ainda não migrada, condição de boot esperada.
        logger.debug("suggestion: registro de atributos indisponível; validando só a forma.")
        return {}
    except Exception:
        logger.warning(
            "suggestion: registro de atributos ilegível; validando só a forma.", exc_info=True,
        )
        return {}


def _check_attribute(ref, values, *, where: str) -> None:
    known = _known_attributes()
    if not known:
        return
    if ref not in known:
        raise SuggestionRuleError(
            f"{where}: o atributo '{ref}' não existe no registro. "
            f"Conheço: {', '.join(sorted(known))}."
        )
    definition = known[ref]
    if not definition.is_choice:
        return
    allowed = definition.option_values()
    for value in values:
        if str(value) not in allowed:
            raise SuggestionRuleError(
                f"{where}: '{value}' não é opção de '{ref}'. Use: {', '.join(allowed)}."
            )


def _check_conditions(side, *, where: str, allow_tag: bool, required: bool = True) -> None:
    """Um lado do pareamento: um objeto-condição ou uma lista não vazia deles."""
    if isinstance(side, list):
        if not side:
            raise SuggestionRuleError(f"{where}: a lista de condições está vazia.")
        for j, condition in enumerate(side, start=1):
            _check_side(condition, where=f"{where}[{j}]", allow_tag=allow_tag)
        return
    if side is None and not required:
        return
    _check_side(side, where=where, allow_tag=allow_tag)


def _check_side(side: dict, *, where: str, allow_tag: bool) -> None:
    if not isinstance(side, dict):
        raise SuggestionRuleError(f"{where}: esperava um objeto.")

    if "all" in side:
        if not allow_tag:
            raise SuggestionRuleError(f"{where}: 'all' só vale nos pareamentos.")
        inner = side["all"]
        if not isinstance(inner, list) or not inner:
            raise SuggestionRuleError(f"{where}: 'all' precisa ser uma lista não vazia.")
        for j, condition in enumerate(inner, start=1):
            _check_side(condition, where=f"{where}.all[{j}]", allow_tag=allow_tag)
        return

    for key in ("tag", "collection"):
        if key in side:
            if not allow_tag:
                raise SuggestionRuleError(
                    f"{where}: '{key}' só vale nos pareamentos; aqui a condição é 'attr'."
                )
            if not str(side[key]).strip():
                raise SuggestionRuleError(f"{where}: '{key}' vazia.")
            return

    ref = side.get("attr")
    if not ref:
        raise SuggestionRuleError(f"{where}: falta 'attr' (ou 'tag').")

    if "value" in side and "in" in side:
        raise SuggestionRuleError(f"{where}: use 'value' OU 'in', não os dois.")
    if "in" in side:
        values = side["in"]
        if not isinstance(values, list) or not values:
            raise SuggestionRuleError(f"{where}: 'in' precisa ser uma lista não vazia.")
    elif "value" in side:
        values = [side["value"]]
    else:
        raise SuggestionRuleError(f"{where}: falta 'value' ou 'in'.")

    _check_attribute(ref, values, where=where)


class ComplementRule(BaseRule):
    """``suggestion.complement`` — o que oferecer junto do que já está na sacola."""

    code = COMPLEMENT_REF
    label = "Sugestão de adicional"
    # Não é validator nem pricing: o motor a LÊ por `get_rule_params`, e o
    # registry do Orderman não deve registrá-la como nada.
    rule_type = "suggestion"

    KNOWN = frozenset({
        "pairings", "affinity_weight", "distinct_from_cart", "one_per_cart",
        "price", "context", "per_surface",
    })

    def __init__(self, **params):
        self.params = dict(params)
        self.validate_params(self.params)

    @classmethod
    def validate_params(cls, params: dict) -> None:
        unknown = sorted(set(params) - cls.KNOWN)
        if unknown:
            raise SuggestionRuleError(
                f"Chave(s) que o esquema não conhece: {', '.join(unknown)}. "
                f"O esquema é: {', '.join(sorted(cls.KNOWN))}."
            )

        pairings = params.get("pairings") or []
        if not isinstance(pairings, list):
            raise SuggestionRuleError("'pairings' precisa ser uma lista.")
        for i, pairing in enumerate(pairings, start=1):
            where = f"pareamento {i}"
            if not isinstance(pairing, dict):
                raise SuggestionRuleError(f"{where}: esperava um objeto.")
            extra = sorted(set(pairing) - {"when", "when_absent", "suggest", "weight"})
            if extra:
                raise SuggestionRuleError(f"{where}: chave(s) desconhecida(s): {', '.join(extra)}.")
            if "when" not in pairing or "suggest" not in pairing:
                raise SuggestionRuleError(f"{where}: precisa de 'when' e 'suggest'.")
            _check_conditions(pairing["when"], where=f"{where} (when)", allow_tag=True)
            _check_conditions(
                pairing.get("when_absent"), where=f"{where} (when_absent)",
                allow_tag=True, required=False,
            )
            _check_conditions(pairing["suggest"], where=f"{where} (suggest)", allow_tag=True)
            _check_weight(pairing.get("weight", 1), where=where)

        if "affinity_weight" in params:
            _check_weight(params["affinity_weight"], where="affinity_weight")

        distinct = params.get("distinct_from_cart") or []
        if not isinstance(distinct, list):
            raise SuggestionRuleError("'distinct_from_cart' precisa ser uma lista de atributos.")
        for ref in distinct:
            _check_attribute(ref, (), where=f"distinct_from_cart → '{ref}'")

        _check_conditions(
            params.get("one_per_cart") or None, where="one_per_cart",
            allow_tag=False, required=False,
        )

        price = params.get("price")
        if price is not None and price not in PRICE_POLICIES:
            raise SuggestionRuleError(
                f"'price' aceita: {', '.join(PRICE_POLICIES)} (ou nada)."
            )

        context = params.get("context") or {}
        if not isinstance(context, dict):
            raise SuggestionRuleError("'context' precisa ser um objeto.")
        for name, clause in context.items():
            where = f"context.{name}"
            if not isinstance(clause, dict):
                raise SuggestionRuleError(f"{where}: esperava um objeto.")
            extra = sorted(set(clause) - {"exclude"})
            if extra:
                raise SuggestionRuleError(f"{where}: só conheço 'exclude'.")
            if "exclude" in clause:
                _check_side(clause["exclude"], where=f"{where}.exclude", allow_tag=False)

        per_surface = params.get("per_surface") or {}
        if not isinstance(per_surface, dict):
            raise SuggestionRuleError("'per_surface' precisa ser um objeto.")
        for surface, limit in per_surface.items():
            if not isinstance(limit, int) or isinstance(limit, bool) or limit < 0:
                raise SuggestionRuleError(
                    f"per_surface.{surface}: esperava um inteiro não negativo."
                )


class SubstituteRule(BaseRule):
    """``suggestion.substitute``: a fronteira do que pode ir no lugar do que faltou.

    Só ``must_match``, lido por ``services.substitutes._same_boundary``. A
    similaridade (coleção, gramatura, preço, palavra-chave) é do Offerman.
    """

    code = SUBSTITUTE_REF
    label = "Sugestão de substituto"
    rule_type = "suggestion"

    KNOWN = frozenset({"must_match"})

    def __init__(self, **params):
        self.params = dict(params)
        self.validate_params(self.params)

    @classmethod
    def validate_params(cls, params: dict) -> None:
        if not isinstance(params, dict):
            raise SuggestionRuleError('A regra é um objeto: {"must_match": [...]}.')
        unknown = sorted(set(params) - cls.KNOWN)
        if unknown:
            raise SuggestionRuleError(
                f"Chave(s) que o esquema não conhece: {', '.join(unknown)}. "
                f"O esquema é: {', '.join(sorted(cls.KNOWN))}."
            )

        refs = params.get("must_match", [])
        if not isinstance(refs, list):
            raise SuggestionRuleError("'must_match' precisa ser uma lista.")
        for ref in refs:
            if not isinstance(ref, str):
                raise SuggestionRuleError("'must_match' é uma lista de atributos (texto).")
            _check_attribute(ref, (), where=f"must_match → '{ref}'")


def _check_weight(weight, *, where: str) -> None:
    if isinstance(weight, bool) or not isinstance(weight, (int, float)):
        raise SuggestionRuleError(f"{where}: o peso é um número.")
    if weight < 0:
        raise SuggestionRuleError(f"{where}: o peso não pode ser negativo.")
