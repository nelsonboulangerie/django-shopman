"""
Composed SkuValidator — Offerman (vendáveis) + Buyman (insumos) + neutro.

Resolves a sku as a sellable Product (Offerman) first, then as an ingredient
Material (Buyman). Implements Stockman's SkuValidator protocol.

Ligado em STOCKMAN["SKU_VALIDATOR"] (config/settings.py) — é este validador que
responde disponibilidade e shelf-life de todo sku do sistema.

Um SKU pode ter cadastro de venda (Product) e de compra (Material) ao mesmo
tempo — a coisa comprada que também se vende —, e aqui a precedência é do
produto. Diferente do catálogo composto, este caminho é QUENTE (disponibilidade
da loja), então não paga consulta extra para conferir a unidade: quem impede a
incoerência de nascer é o porteiro em shopman/shop/services/sku_namespace.py
(pre_save nos dois modelos), e quem denuncia a preexistente é o SHOPMAN_W015.
"""

from __future__ import annotations

import threading

from shopman.shop.request_memo import memoized, rows_by_sku


class ComposedSkuValidator:
    """SkuValidator chaining Offerman (products) then Buyman (materials)."""

    def __init__(self):
        from shopman.buyman.adapters.sku_validator import MaterialSkuValidator
        from shopman.offerman.adapters.sku_validator import SkuValidator as OffermanSkuValidator

        self._offerman = OffermanSkuValidator()
        self._buyman = MaterialSkuValidator()

    def validate_sku(self, sku: str):
        # Uma leitura por SKU por request (``request_memo``): fechar uma venda
        # pergunta o MESMO SKU dezenas de vezes (reserva, escopo, disponibilidade,
        # promessa), e cada pergunta eram uma a três consultas. O cadastro não
        # muda no meio de uma venda; quem grava produto, coleção ou insumo no
        # request esvazia o memo (sinais no fim do módulo ``request_memo``).
        return memoized(("sku_validator.validate", sku), lambda: self._validate_sku(sku))

    def _validate_sku(self, sku: str):
        result = self._offerman.validate_sku(sku)
        if result.valid:
            return result
        material = self._buyman.validate_sku(sku)
        return material if material.valid else result

    def validate_skus(self, skus: list[str]) -> dict:
        from shopman.stockman.protocols.sku import SkuValidationResult

        infos = self._offerman_infos(skus)
        merged = {
            sku: SkuValidationResult(valid=False, sku=sku, error_code="not_found") if info is None
            else SkuValidationResult(
                valid=True, sku=sku, product_name=info.name,
                is_published=info.is_published, is_sellable=info.is_sellable,
            )
            for sku, info in infos.items()
        }
        missing = [sku for sku, r in merged.items() if not r.valid]
        if missing:
            for sku, r in self._buyman.validate_skus(missing).items():
                if r.valid:
                    merged[sku] = r
        return merged

    def get_sku_info(self, sku: str):
        return memoized(
            ("sku_validator.info", sku),
            lambda: self._offerman.get_sku_info(sku) or self._buyman.get_sku_info(sku),
        )

    def _offerman_infos(self, skus: list[str]) -> dict:
        return rows_by_sku("sku_info", skus, self._offerman.get_sku_infos)

    def get_sku_infos(self, skus: list[str]) -> dict:
        merged = self._offerman_infos(skus)
        missing = [sku for sku, info in merged.items() if info is None]
        if missing:
            for sku, info in self._buyman.get_sku_infos(missing).items():
                if info is not None:
                    merged[sku] = info
        return merged

    def search_skus(self, query: str, limit: int = 20, include_inactive: bool = False) -> list:
        results = list(self._offerman.search_skus(query, limit=limit, include_inactive=include_inactive))
        seen = {info.sku for info in results}
        for info in self._buyman.search_skus(query, limit=limit, include_inactive=include_inactive):
            if info.sku not in seen and len(results) < limit:
                results.append(info)
                seen.add(info.sku)
        return results


_lock = threading.Lock()
_instance: ComposedSkuValidator | None = None


def get_composed_sku_validator() -> ComposedSkuValidator:
    """Return the singleton ComposedSkuValidator."""
    global _instance
    if _instance is None:
        with _lock:
            if _instance is None:
                _instance = ComposedSkuValidator()
    return _instance


def reset_composed_sku_validator() -> None:
    """Reset the singleton (for tests)."""
    global _instance
    _instance = None
