"""O rótulo acessível de formulário do Marketing tem uma fonte só (#2399).

A spec visual consulta os campos pelo nome acessível. O texto morava no
componente e na spec; renomear no componente não alcançava a spec e a quebra
aparecia como retrato visual (#1513). O aceite de tela é o vitest
`tests/components/accessibleFormLabels.test.ts`, que troca a constante por um
sentinela; aqui a prova vermelho-verde lê a fonte e os vínculos diretos, sem
depender do `node_modules` da superfície.
"""

from __future__ import annotations

from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
MODULO = RAIZ / "surfaces/marketing-nuxt/app/presentation/formLabels.ts"
SPEC = RAIZ / "surfaces/marketing-nuxt/tests/visual/marketing-matrix.spec.ts"

ESPERADOS = {
    "announcementBody": "Texto",
    "announcementHashtags": "Hashtags",
    "dispatchVia": "Disparado via",
    "campaignName": "Nome da campanha",
    "campaignWhen": "Quando acontecer",
    "offerCouponCode": "Código do cupom",
    "offerProducts": "Produtos",
    "offerValidityPeriod": "Período de validade",
    "offerValidityTimes": "Horário de início e fim",
}

# Vínculo direto no atributo e quantas vezes ele aparece. O período e o horário
# têm dois vínculos cada: o rótulo externo do NuxtFormField e o label interno do
# campo de intervalo, que é o nome acessível consultado pela spec visual.
VINCULOS = {
    "surfaces/marketing-nuxt/app/components/AnnouncementCard.vue": {
        ':label="MARKETING_FORM_LABELS.announcementBody"': 1,
        "body: MARKETING_FORM_LABELS.announcementBody": 1,
        ':aria-label="MARKETING_FORM_LABELS.announcementHashtags"': 1,
        "hashtags: MARKETING_FORM_LABELS.announcementHashtags": 1,
        "{{ MARKETING_FORM_LABELS.dispatchVia }}": 1,
    },
    "surfaces/marketing-nuxt/app/components/AnnouncementTemplateForm.vue": {
        ':label="MARKETING_FORM_LABELS.announcementBody"': 1,
        "body: MARKETING_FORM_LABELS.announcementBody": 1,
    },
    "surfaces/marketing-nuxt/app/components/CampaignForm.vue": {
        ':label="MARKETING_FORM_LABELS.campaignName"': 1,
        ':label="MARKETING_FORM_LABELS.campaignWhen"': 1,
        "{{ MARKETING_FORM_LABELS.dispatchVia }}": 1,
    },
    "surfaces/marketing-nuxt/app/components/MarketingOfferForm.vue": {
        ':label="MARKETING_FORM_LABELS.offerCouponCode"': 1,
        "coupon_code: MARKETING_FORM_LABELS.offerCouponCode": 1,
        ':legend="MARKETING_FORM_LABELS.offerProducts"': 1,
        "skus: MARKETING_FORM_LABELS.offerProducts": 1,
        ':label="MARKETING_FORM_LABELS.offerValidityPeriod"': 2,
        ':label="MARKETING_FORM_LABELS.offerValidityTimes"': 2,
    },
}

LITERAIS = {
    "surfaces/marketing-nuxt/app/components/AnnouncementCard.vue": [
        "Texto",
        "Hashtags",
        "Disparado via",
    ],
    "surfaces/marketing-nuxt/app/components/AnnouncementTemplateForm.vue": [
        "Texto"
    ],
    "surfaces/marketing-nuxt/app/components/CampaignForm.vue": [
        "Nome da campanha",
        "Quando acontecer",
        "Disparado via",
    ],
    "surfaces/marketing-nuxt/app/components/MarketingOfferForm.vue": [
        "Código do cupom",
        "Produtos",
        "Período de validade",
        "Horário de início e fim",
    ],
}

SPEC_CHAVES = (
    "announcementBody",
    "announcementHashtags",
    "dispatchVia",
    "campaignName",
    "campaignWhen",
    "offerCouponCode",
    "offerProducts",
    "offerValidityPeriod",
)


def sem_comentarios(source: str) -> str:
    """O texto da tela sem comentário: um vínculo escondido em comentário não conta."""
    import re

    source = re.sub(r"<!--.*?-->", "", source, flags=re.S)
    source = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
    return re.sub(r"^\s*//.*$", "", source, flags=re.M)


def test_fonte_unica_existe_e_exporta():
    assert MODULO.is_file(), "o módulo da fonte única não existe"

    fonte = MODULO.read_text(encoding="utf-8")
    assert "export const MARKETING_FORM_LABELS" in fonte
    for chave, valor in ESPERADOS.items():
        assert f'{chave}: "{valor}"' in fonte


def test_componentes_vinculam_a_constante_direto():
    for caminho, vinculos in VINCULOS.items():
        texto = sem_comentarios((RAIZ / caminho).read_text(encoding="utf-8"))
        assert 'from "~/presentation/formLabels"' in texto, caminho

        for vinculo, vezes in vinculos.items():
            assert texto.count(vinculo) == vezes, f"{caminho}: {vinculo}"

        for literal in LITERAIS[caminho]:
            for aspa in ('"', "'", "`"):
                assert f"{aspa}{literal}{aspa}" not in texto, f"{caminho}: {literal}"


def test_spec_visual_consulta_a_constante_sem_copiar_o_texto():
    spec = SPEC.read_text(encoding="utf-8")
    assert 'from "../../app/presentation/formLabels"' in spec

    for chave in SPEC_CHAVES:
        assert f"MARKETING_FORM_LABELS.{chave}" in spec, chave
        for aspa in ('"', "'", "`"):
            assert f"{aspa}{ESPERADOS[chave]}{aspa}" not in spec, chave
