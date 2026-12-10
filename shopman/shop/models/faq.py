"""Public frequently asked questions shared by every customer surface."""

from __future__ import annotations

import re
import unicodedata

from django.core.exceptions import ValidationError
from django.core.validators import MaxLengthValidator
from django.db import models
from django.utils.text import slugify
from simple_history.models import HistoricalRecords

#: As perguntas que a loja responde pela configuração, não pelo cadastro (a FAQ
#: operacional do storefront). Quando uma curada repete uma destas, o site mostra só a
#: resposta da configuração (OC-31): duas respostas para a mesma pergunta, de fontes
#: diferentes, podiam se contradizer.
OPERATIONAL_QUESTIONS: dict[str, str] = {
    "delivery": "Vocês fazem entrega?",
    "hours": "Quais são os horários de funcionamento?",
    "location": "Onde vocês ficam?",
    "payment": "Como posso pagar?",
    "preorder": "Posso encomendar para outro dia?",
    "allergens": "Os produtos têm alérgenos?",
    "contact": "Como falar com vocês?",
}


def normalized_question(text: str) -> str:
    """A pergunta sem acento, caixa, pontuação e espaço sobrando.

    "Posso encomendar para outro dia?" e "posso  encomendar para outro dia" são a
    mesma pergunta; é por esta forma que a FAQ pública deduplica.
    """
    folded = unicodedata.normalize("NFKD", str(text or "").casefold())
    folded = "".join(char for char in folded if not unicodedata.combining(char))
    return " ".join(re.findall(r"[a-z0-9]+", folded))


_OPERATIONAL_BY_NORMALIZED = {
    normalized_question(question): ref for ref, question in OPERATIONAL_QUESTIONS.items()
}

#: O assunto que a configuração responde mesmo quando a curada vem com outras palavras (#3709,
#: #3433). Cada assunto usa só o vocabulário dele: "encomendar" e "sábado" sozinhos não entram.
_OPERATIONAL_TOPICS = {
    "hours": re.compile(
        r"\b(?:abre|abrem|aberto|abertos|aberta|abertas|fecha|fecham|fechado|fechados|fechada|"
        r"feriado|feriados|funcionamento|expediente)\b"
    ),
    "payment": re.compile(
        r"\b(?:formas? de pagamento|meios? de pagamento|opcoes? de pagamento|"
        r"como (?:eu )?(?:posso )?(?:pagar|pago)|quais (?:sao )?(?:as )?formas de pagamento|"
        r"aceitam (?:pix|cartao|cartoes|dinheiro|credito|debito))\b"
    ),
    "allergens": re.compile(
        r"\b(?:alergenos?|alergias?|alergenic[oa]s?|gluten|sem gluten|lactose|intolerancias?)\b"
    ),
    "preorder": re.compile(
        r"\b(?:outro dia|outra data|outros dias|outras datas|antecedencia|quantos dias antes)\b"
    ),
}


def repeated_operational_question(question: str) -> str:
    """A pergunta operacional que ``question`` repete, ou ``""`` (OC-31).

    Repete quando é a mesma pergunta (sem acento, caixa e pontuação) ou quando trata do assunto
    que a configuração responde (horário, pagamento, encomenda ou alérgenos).
    """
    subjects = FAQEntry.operational_subjects(question)
    return OPERATIONAL_QUESTIONS.get(subjects[0], "") if subjects else ""


class FAQEntry(models.Model):
    """A curated public answer, independent from any delivery provider."""

    RESERVED_OPERATIONAL_QUESTIONS = {
        "voces-fazem-entrega",
        "quais-sao-os-horarios-de-funcionamento",
        "onde-voces-ficam",
        "como-falar-com-voces",
    }

    ref = models.SlugField(
        "referência",
        max_length=96,
        unique=True,
        blank=True,
        help_text="Identificador estável gerado da pergunta no primeiro salvamento.",
    )
    question = models.CharField("pergunta", max_length=220)
    answer = models.TextField(
        "resposta",
        validators=[MaxLengthValidator(2000)],
        help_text="Até 2.000 caracteres. Não repita preço, estoque, taxa, cobertura ou horário operacional.",
    )
    search_terms = models.CharField(
        "termos de busca",
        max_length=300,
        blank=True,
        help_text="Sinônimos separados por vírgula usados pela busca da Concierge.",
    )
    position = models.PositiveSmallIntegerField(
        "posição",
        default=0,
        help_text="Menor número aparece primeiro.",
    )
    is_published = models.BooleanField(
        "publicada",
        default=False,
        help_text="Publica a resposta no site e permite que a Concierge a use.",
    )
    created_at = models.DateTimeField("criada em", auto_now_add=True)
    updated_at = models.DateTimeField("atualizada em", auto_now=True)

    history = HistoricalRecords()

    class Meta:
        verbose_name = "pergunta frequente"
        verbose_name_plural = "perguntas frequentes"
        ordering = ("position", "id")
        indexes = [models.Index(fields=("is_published", "position"))]

    def __str__(self) -> str:
        return self.question

    @staticmethod
    def operational_subjects(question: str) -> tuple[str, ...]:
        """Os assuntos que ``question`` repete, ou ``()`` (OC-31, #3433).

        A comparação exata vem primeiro; depois, o vocabulário de cada assunto. Uma pergunta pode
        tocar dois assuntos, e a tupla devolve os dois na ordem de ``_OPERATIONAL_TOPICS``.
        """
        key = normalized_question(question)
        subjects: list[str] = []
        if exact := _OPERATIONAL_BY_NORMALIZED.get(key):
            subjects.append(exact)
        for subject, pattern in _OPERATIONAL_TOPICS.items():
            if subject not in subjects and pattern.search(key):
                subjects.append(subject)
        return tuple(subjects)

    @property
    def repeated_operational_question(self) -> str:
        """A pergunta operacional que esta curada repete, ou ``""``."""
        return repeated_operational_question(self.question)

    def clean(self):
        super().clean()
        self._validate_operational_question()

    def _validate_operational_question(self):
        if self.is_published and slugify(self.question) in self.RESERVED_OPERATIONAL_QUESTIONS:
            raise ValidationError(
                {
                    "question": (
                        "Esta resposta é operacional e já vem da configuração canônica da loja. "
                        "Edite entrega, horários, endereço ou contato na seção correspondente."
                    )
                }
            )

    def save(self, *args, **kwargs):
        self._validate_operational_question()
        if not self.ref:
            base = slugify(self.question)[:80] or "pergunta"
            candidate = base
            suffix = 2
            while type(self).objects.exclude(pk=self.pk).filter(ref=candidate).exists():
                candidate = f"{base[: max(1, 91 - len(str(suffix)))]}-{suffix}"
                suffix += 1
            self.ref = candidate
        return super().save(*args, **kwargs)
