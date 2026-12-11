"""O aviso de rascunho salvo é discreto, mora junto da ação e some sozinho (#2444, MKT-16).

A decisão do dono em #2444 (b) mudou a apresentação de um estado local que já existe. O
teste lê a superfície que desenha o aviso e o lugar em que os três formulários o montam;
no main de antes, a linha discreta e o temporizador não existem.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
NOTICE = "surfaces/marketing-nuxt/app/components/DraftRecoveryNotice.vue"


def _source(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_saved_notice_is_an_inline_line_with_a_short_timer():
    source = _source(NOTICE)

    assert "data-draft-recovery-inline" in source
    assert "INLINE_DISMISS_MS = 4000" in source
    assert "inlineVisible.value = false" in source
    assert "Rascunho salvo" in source
    assert "neste dispositivo" not in source


def test_notice_is_inside_the_action_footer_of_the_three_forms():
    pairs = (
        (
            "surfaces/marketing-nuxt/app/components/CampaignForm.vue",
            "flex flex-wrap items-center gap-2 border-t",
        ),
        (
            "surfaces/marketing-nuxt/app/components/AnnouncementTemplateForm.vue",
            "flex items-center justify-end gap-2",
        ),
        (
            "surfaces/marketing-nuxt/app/components/AnnouncementCard.vue",
            "data-review-actions",
        ),
    )
    for path, marker in pairs:
        source = _source(path)
        start = source.find(marker)
        assert start >= 0, path
        notice = source.find("<DraftRecoveryNotice", start)
        assert notice > start, path
        close = source.find("</div>", start)
        assert 0 < notice < close, path

    page = _source("surfaces/marketing-nuxt/app/pages/announcements/[id].vue")
    notice = page.find("<DraftRecoveryNotice\n")
    action = page.find("<OperatorActionBar\n")
    assert notice >= 0
    assert action > notice
    desk = page.find("data-review-desk-actions")
    assert desk >= 0
    desk_close = page.find("</div>", desk)
    assert 0 < page.find("<DraftRecoveryNotice", desk) < desk_close
