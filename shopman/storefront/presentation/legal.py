"""Projeção das páginas legais — o que a loja AFIRMA ao cliente, saindo de onde é verdade.

A política de privacidade listava os operadores em prosa, dentro do `.vue`. Em
23/09/2026 cinco terceiros já recebiam dado de cliente sem estar naquela lista, e a
página continuava dizendo "é a lista inteira". Ninguém errou de propósito: a lista era
uma cópia, e cópia não sabe que a verdade mudou.

Aqui ela deixa de ser cópia. A fonte é `shopman.shop.privacy_inventory`, o mesmo lugar
que a trava de `test_privacy_inventory.py` obriga a estar completo — então o caminho
para um operador novo chegar à tela passa a ser o mesmo caminho que o faz existir.

⚠️ A **data** também sai daqui, e pelo mesmo motivo: ela estava cravada no `.vue` e a
página prometia que mudaria junto com o texto. Não mudou — a página de termos foi editada em
28/08 e em 22/09 e a data continuava em 20/08. Prometer o que o código não faz é a
forma mais cara de mentir, porque parece cuidado.
"""

from __future__ import annotations

from dataclasses import dataclass

from shopman.shop.privacy_inventory import Processor, active_processors


@dataclass(frozen=True)
class ProcessorProjection:
    name: str
    role: str
    shares: str


@dataclass(frozen=True)
class LegalProjection:
    #: Versão do documento. Muda quando o texto muda — é o que a trava cobra.
    version: str
    #: A data que o cliente lê, derivada da versão.
    updated_at: str
    processors: tuple[ProcessorProjection, ...]


#: A versão vigente dos documentos legais. **Mexeu no texto de `privacidade.vue` ou de
#: `termos.vue`? Mexa aqui.** `surfaces/storefront-nuxt/tests/legalVersion.test.ts`
#: reprova se um mudar sem o outro — foi a promessa quebrada que originou a trava.
LEGAL_VERSION = "2026-12-29"
LEGAL_UPDATED_AT = "29 de dezembro de 2026"


#: Cópias permanentes das versões publicadas: versão → SHA-256 de cada arquivo em
#: `surfaces/storefront-nuxt/public/documentos-legais/<privacidade|termos>/<versão>.html`.
#:
#: A página viva muda; o pedido precisa continuar apontando para o texto que valia
#: quando foi feito. Por isso cada versão vira um ARQUIVO NOVO, que nunca é reescrito
#: (`scripts/check_legal_archive.py` reprova alteração ou remoção no CI), e o
#: checkout grava no pedido a versão, a URL e o hash (`order_legal_snapshot`).
#:
#: ⚠️ Arquivar vem DEPOIS do deploy, e não junto da troca de texto: a lista de
#: operadores sai da configuração do ambiente (`privacy_inventory`), então só a
#: página publicada mostra o que o cliente leu. Trocou `LEGAL_VERSION`? Depois que o
#: deploy subir, rode `python scripts/archive_legal_version.py` e cole aqui a linha
#: que ele imprime. Até lá, o pedido grava versão e URL, sem hash, e diz
#: `archived: False` — é lacuna declarada, não prova inventada.
LEGAL_ARCHIVE: dict[str, dict[str, str]] = {
    "2026-09-24": {
        "privacy": "cdfdde12a9817d1941f5bece934b1d4abfb6d5e337653567ad202a176c9815aa",
        "terms": "f3dbb90e983fe586bb4022345837a448a86016230eec0bd9ad157d329f2da778",
    },
    "2026-09-25": {
        "privacy": "87bb9f32385ef65ee8973a07facdd059b156d3b7aa00c759707b2d91fe859b51",
        "terms": "f247af6dde1039d4126ed639e07c34eb51d1980587b2e3b9d215becc9512ec15",
    },
    "2026-10-23": {
        "privacy": "bc88410c44ca6d5968809d4b3bcc5246d89b5ceacbfc09456cd0198bb73c97a1",
        "terms": "c06a036f0916cdb94af67b6b43c2f1f0bb34d67e6749ebe2ff2303dbf8fd82fe",
    },
    "2026-11-05": {
        "privacy": "46e2699b1e1da361bc2922a2d2ce7ce1e0882d86c4907cc2d76ba0becb876dba",
        "terms": "ca329d4b4465ea7ee228efa9030d8f6bd3892d08656593bf88aca31e4bc16c5c",
    },
    "2026-11-06": {
        "privacy": "732a7dc3aeb0bbb482e2969ebf21ec71bb30c8a5b054dfe7acb3c2059b34509d",
        "terms": "a23914f2d0119ebcd5f5a8dccbae6b95572647614e184720ff60b7bcc84d0f5f",
    },
    "2026-11-12": {
        "privacy": "ceb7d1e62cf2c8055611ad6c18f35ae1ba14394753df1030869d5c1ca27e7732",
        "terms": "7c13ca2185415c993c9a6a1d567ff81ea6c3cfcddbb2606f750f5a877ef56c54",
    },
    "2026-11-18": {
        "privacy": "6c8c239500a0260d3f4f0f19b473d43d9aeec965b9ba9a77fad70abf4aea554f",
        "terms": "d90bf86f45a4f3a4fc71f6a58b24fad922729269549830e76b2c5fe5cafa8557",
    },
    "2026-11-20": {
        "privacy": "731e938ddf4356600a22001b29e6bbb13a12f4da3e595a7b237f5f4a13ee78ee",
        "terms": "59f482deb98e29526954c47cd6ec9e3bd04a6b09bb8fad8493d9b9fafc3cf304",
    },
    "2026-11-24": {
        "privacy": "5894987fc5e1b0fa9ffbdf4b4503fd1d8768e871beb38f4961b1c86960facc37",
        "terms": "6573bb9ba06dce1ac31cb754a1b5fe17b7e47f56d980b74c72ae6cee046cc1fb",
    },
    "2026-12-28": {
        "privacy": "a3d565a8240f6efd7cfc561630199079479a75d143317d1beb73a6402fb6d791",
        "terms": "6f0c2b39b681d040a69e8782764f0eee300b2755980c558e3008bbaa18121141",
    },
}

LEGAL_ARCHIVE_KINDS = ("privacy", "terms")

#: O caminho é da loja, e a loja fala português com o cliente: a URL citada no pedido
#: é `/documentos-legais/privacidade/…` e `/documentos-legais/termos/…`.
LEGAL_ARCHIVE_SEGMENTS = {"privacy": "privacidade", "terms": "termos"}


def legal_archive_path(kind: str, version: str) -> str:
    """URL pública (relativa à loja) da cópia permanente de uma versão."""
    if kind not in LEGAL_ARCHIVE_KINDS:
        raise ValueError(f"documento legal desconhecido: {kind!r}")
    return f"/documentos-legais/{LEGAL_ARCHIVE_SEGMENTS[kind]}/{version}.html"


def order_legal_snapshot(version: str = LEGAL_VERSION) -> dict:
    """O que o pedido guarda sobre os documentos que valiam no momento do checkout.

    Vai para `Session.data["legal"]` e, pelo commit, para `Order.snapshot["data"]`
    — a parte selada do pedido, que não muda depois. Versão e URL sempre; o SHA-256
    só quando a versão já foi arquivada (ver `LEGAL_ARCHIVE`).
    """
    hashes = LEGAL_ARCHIVE.get(version)
    snapshot: dict = {"version": version, "archived": hashes is not None}
    for kind in LEGAL_ARCHIVE_KINDS:
        snapshot[f"{kind}_url"] = legal_archive_path(kind, version)
        if hashes is not None:
            snapshot[f"{kind}_sha256"] = hashes[kind]
    return snapshot


def _project(processor: Processor) -> ProcessorProjection:
    return ProcessorProjection(name=processor.name, role=processor.role, shares=processor.shares)


def build_legal() -> LegalProjection:
    return LegalProjection(
        version=LEGAL_VERSION,
        updated_at=LEGAL_UPDATED_AT,
        processors=tuple(_project(processor) for processor in active_processors()),
    )
