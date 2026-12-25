"""Leva ao banco vivo os textos e o grupo padrão que só o seed recebeu (DEV-2026-1631).

Cada troca só acontece se o valor ainda for o antigo: o que a casa editou fica.
"""

from django.db import migrations

UNDERBAKED = ("Pálido, miolo cru", "Pálido, mas próprio para consumo")

ROLE_HINTS = {
    "bebida-preparada": (
        "Café, chá, frappé, soda da casa — feita aqui, bebida aqui",
        "Café, chá, frappé, soda da casa: feita aqui, bebida aqui",
    ),
    "bebida-pronta": (
        "Água, refrigerante, suco de garrafa — abre e bebe aqui",
        "Água, refrigerante, suco de garrafa: abre e bebe aqui",
    ),
    "leva": (
        "Pão, geleia, café em grão — o que sai pela porta",
        "Pão, geleia, café em grão: o que sai pela porta",
    ),
}

CHECKLIST_BEFORE = "Checklist canônico Nelson para operação diária."
CHECKLISTS = {
    "nelson-opening": "O que se confere antes de abrir a loja.",
    "nelson-routine": "O que se confere ao longo do dia.",
    "nelson-closing": "O que se confere antes de fechar a loja.",
}

TEMPLATE_BEFORE = ("Saiu do forno", "{{product_name}} acabou de sair do forno! {{price}} 🥖\n{{link}}")
TEMPLATE_AFTER = (
    "Lote disponível",
    "{{product_name}} disponível a partir das {{time}}! {{price}} 🥖\n{{link}}",
)

#: O anúncio de apresentação dizia um horário escrito à mão, e errado: a casa abre de terça a sábado, até as 17h.
INTRO_HOURS = "Segunda a sábado, das 9h às 18h.\n"
INTRO = (
    "Um lugar onde o tempo é bem-vindo.\n\nNelson Boulangerie®\nPadaria artesanal desde 1997\n—\n"
    + INTRO_HOURS + "Av. Madre Leônia Milito, 446 – Bela Suíça, Londrina – PR"
)


def forwards(apps, schema_editor):
    apps.get_model("shop", "QualityDefect").objects.filter(
        ref="underbaked", hint=UNDERBAKED[0],
    ).update(hint=UNDERBAKED[1])

    for ref, (before, after) in ROLE_HINTS.items():
        apps.get_model("backstage", "ConsumptionRole").objects.filter(ref=ref, hint=before).update(hint=after)

    for ref, after in CHECKLISTS.items():
        apps.get_model("backstage", "OperationChecklistTemplate").objects.filter(
            ref=ref, description=CHECKLIST_BEFORE,
        ).update(description=after)

    # O mesmo registro muda de nome e de texto: as campanhas que o usam seguem ligadas a ele.
    Template = apps.get_model("shop", "AnnouncementTemplate")
    if not Template.objects.filter(name=TEMPLATE_AFTER[0]).exists():
        Template.objects.filter(name=TEMPLATE_BEFORE[0], body=TEMPLATE_BEFORE[1]).update(
            name=TEMPLATE_AFTER[0], body=TEMPLATE_AFTER[1],
        )

    Template.objects.filter(body=INTRO).update(body=INTRO.replace(INTRO_HOURS, ""))

    # Sem grupo padrão, cliente novo nasce sem grupo nenhum.
    PriceTier = apps.get_model("guestman", "PriceTier")
    if not PriceTier.objects.filter(is_default=True).exists():
        PriceTier.objects.filter(ref="varejo").update(is_default=True)


class Migration(migrations.Migration):
    dependencies = [
        ("backstage", "0127_maca_melonpan_e_ensaios"),
        ("guestman", "0009_historicalpricetier_historicalpricetieradvantage"),
        ("shop", "0157_shop_operator_pin_forced_change"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
