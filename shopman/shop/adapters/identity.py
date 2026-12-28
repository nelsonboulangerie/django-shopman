"""Quem é o dono de um contato, na porta de entrada desta casa.

O Doorman pergunta ao resolvedor escolhido em ``DOORMAN["IDENTITY_RESOLVER_CLASS"]``. O do
Guestman conta como dono todo cadastro que guarda o contato, inclusive a ficha que a equipe
unificou em outra: ela fica inativa e ainda leva o próprio telefone, como histórico. Os dois
"donos" são a mesma pessoa, e a entrada por código era recusada por conflito.
"""

from __future__ import annotations

from shopman.guestman.adapters.auth import IdentityResolver as GuestmanIdentityResolver


class IdentityResolver(GuestmanIdentityResolver):
    """O resolvedor do Guestman, sem contar a ficha absorvida que só guarda a cópia."""

    @classmethod
    def _holders(cls, kind: str, normalized: str) -> tuple[set[int], set[int]]:
        holder_ids, verified_ids = super()._holders(kind, normalized)
        if len(holder_ids) < 2:
            return holder_ids, verified_ids
        return holder_ids - cls._absorbed_into(holder_ids), verified_ids

    @classmethod
    def _absorbed_into(cls, holder_ids: set[int]) -> set[int]:
        """As fichas unificadas em outra ficha DESTE conjunto, seguindo a cadeia.

        Só sai quem foi unificado em quem também guarda o contato: absorvido por um
        terceiro que não o guarda continua valendo, e o conflito continua recusado.
        """
        from shopman.guestman.contrib.merge.models import MergeAudit, MergeStatus
        from shopman.guestman.models import Customer

        refs = dict(Customer.objects.filter(pk__in=holder_ids).values_list("ref", "pk"))
        inactive = set(Customer.objects.filter(pk__in=holder_ids, is_active=False).values_list("ref", flat=True))
        absorbed: set[int] = set()
        for ref in inactive:
            seen, current = {ref}, ref
            while current:
                current = (
                    MergeAudit.objects.filter(source_ref=current, status=MergeStatus.COMPLETED)
                    .order_by("-merged_at").values_list("target_ref", flat=True).first()
                )
                if current in seen:
                    break
                seen.add(current)
                if current in refs and current not in inactive:
                    absorbed.add(refs[ref])
                    break
        return absorbed
