"""No Admin, o texto do campo começa depois do prefixo, termina antes do sufixo e cabe inteiro, medido no navegador (DEV-2026-1713).

Roda no job "Admin CSP" (``scripts/run_admin_csp_gate.sh``), com o servidor e o login de ``test_admin_csp``.
"""

from __future__ import annotations

import pytest
from django.urls import reverse
from unfold.widgets import UnfoldAdminTextInputWidget

from shopman.shop.tests.e2e.test_admin_csp import admin_page  # noqa: F401
from shopman.shop.tests.test_admin_prefixo_do_campo import SCREENS

pytestmark = pytest.mark.browser

#: Mede cada campo com texto por cima, com "1.234,56" dentro. Aba fechada não tem medida: abre os pais escondidos antes.
MEASURE = """() => [...document.querySelectorAll('.relative > span.absolute')].flatMap((span) => {
  const input = span.parentElement.querySelector('input');
  if (!input || input.name.includes('__prefix__')) return [];
  for (let el = span; el; el = el.parentElement) {
    if (getComputedStyle(el).display === 'none') el.style.setProperty('display', 'block', 'important');
  }
  input.value = '1.234,56';
  const box = input.getBoundingClientRect(), css = getComputedStyle(input), over = span.getBoundingClientRect();
  const start = box.left + parseFloat(css.borderLeftWidth) + parseFloat(css.paddingLeft);
  const end = box.right - parseFloat(css.borderRightWidth) - parseFloat(css.paddingRight);
  const before = span.compareDocumentPosition(input) & Node.DOCUMENT_POSITION_FOLLOWING;
  return [{name: input.name.split('-').pop(), width: over.width, cut: input.scrollWidth - input.clientWidth,
    gap: before ? start - over.right : over.left - end}];
})"""


#: Nenhum campo tem sufixo hoje: o widget do Unfold desenha as três formas, na célula estreita em que a linha de tabela aperta.
SAMPLES = {"prefix": {"prefix": "R$"}, "suffix": {"suffix": "%"}, "both": {"prefix": "R$", "suffix": "%"}}


def _add_samples(page) -> None:
    cells = "".join(f"<td>{UnfoldAdminTextInputWidget(attrs=dict(attrs)).render(name, '')}</td>" for name, attrs in SAMPLES.items())
    page.evaluate("(html) => document.body.insertAdjacentHTML('beforeend', html)", f'<table style="width: 1px"><tr>{cells}</tr></table>')


def _first_record(page, base_url: str, label: str) -> str:
    page.goto(f"{base_url}{reverse(f'admin:{label}_changelist')}", wait_until="networkidle")
    href = page.locator("#result_list a[href*='/change/']").first.get_attribute("href")
    return page.evaluate("(href) => new URL(href, location.href).href", href)


@pytest.mark.parametrize("width", [1024, 375])
def test_o_valor_do_campo_com_prefixo_se_le_inteiro(admin_page, operator_base_url, width):  # noqa: F811
    page, _ = admin_page
    page.set_viewport_size({"width": width, "height": 900})
    covered = set()
    for label, names in SCREENS.items():
        page.goto(_first_record(page, operator_base_url, label.replace(".", "_")), wait_until="networkidle")
        _add_samples(page)
        fields = page.evaluate(MEASURE)
        assert names | set(SAMPLES) <= {field["name"] for field in fields if field["width"] > 0}, f"{label}: faltou medir {fields}"
        covered |= {f"{label} {field}" for field in fields if field["gap"] <= 0 or field["cut"] > 0}
    assert not covered, f"em {width} px, o valor do campo não se lê inteiro: {sorted(covered)}"
