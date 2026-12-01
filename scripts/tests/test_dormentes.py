from __future__ import annotations

import datetime as dt

from scripts import dormentes as d

AGORA = dt.datetime(2026, 12, 1, 12, 0, tzinfo=dt.timezone.utc)


def _t(horas: float) -> str:
    return (AGORA - dt.timedelta(hours=horas)).isoformat().replace("+00:00", "Z")


def _pr(n=1, draft=False, fila=False, auto=False, horas=3, removido=None, falha=None, autor="pablo"):
    ctx = [{"name": falha, "conclusion": "FAILURE", "startedAt": _t(horas), "completedAt": _t(horas)}] if falha else []
    return {
        "number": n, "isDraft": draft, "isInMergeQueue": fila, "headRefName": f"b{n}",
        "autoMergeRequest": {"enabledAt": _t(horas)} if auto else None,
        "author": {"login": autor},
        "timelineItems": {"nodes": [{"createdAt": _t(removido), "reason": "x"}] if removido is not None else []},
        "commits": {"nodes": [{"commit": {"committedDate": _t(horas),
                                          "statusCheckRollup": {"contexts": {"nodes": ctx}}}}]},
    }


def _tipos(prs):
    return [(t, txt.split(" ")[0]) for t, txt in d.achados_prs(prs, AGORA)]


def test_pr_parado_fora_da_fila():
    assert _tipos([_pr(horas=2)]) == [("PRs parados", "#1")]


def test_pr_recente_ou_com_auto_ou_na_fila_nao_acusa():
    assert _tipos([_pr(horas=0.5), _pr(2, auto=True), _pr(3, fila=True)]) == []


def test_draft_so_apos_24h():
    assert _tipos([_pr(draft=True, horas=23)]) == []
    assert _tipos([_pr(draft=True, horas=25)]) == [("drafts parados", "#1")]


def test_saiu_da_fila_traz_o_check_que_reprovou():
    achados = d.achados_prs([_pr(horas=1, removido=0.5, falha="Ficou de fora")], AGORA)
    assert len(achados) == 1 and "Ficou de fora" in achados[0][1] and achados[0][0] == "PRs fora da fila"


def test_dependabot_e_ignorado():
    assert _tipos([_pr(horas=9, autor="dependabot[bot]")]) == []


def test_ficou_de_fora_so_apos_7_dias_e_sem_pr():
    velha = (AGORA - dt.timedelta(days=8)).isoformat()
    nova = (AGORA - dt.timedelta(days=2)).isoformat()
    issues = [
        {"number": 1, "createdAt": velha, "closedByPullRequestsReferences": []},
        {"number": 2, "createdAt": velha, "closedByPullRequestsReferences": [{"number": 9}]},
        {"number": 3, "createdAt": nova, "closedByPullRequestsReferences": []},
    ]
    assert [t.split(" ")[0] for _k, t in d.achados_ficou_de_fora(issues, AGORA)] == ["#1"]


def _wt(**kw):
    base = {"name": "w", "branch": "feat", "dirty_mtime": None, "unpushed": "", "last_commit": None}
    return base | kw


def test_worktree_suja_ha_mais_de_2h():
    velho = AGORA - dt.timedelta(hours=3)
    assert len(d.achados_worktrees([_wt(dirty_mtime=velho)], set(), AGORA)) == 1
    assert d.achados_worktrees([_wt(dirty_mtime=AGORA - dt.timedelta(hours=1))], set(), AGORA) == []


def test_worktree_com_commit_nao_publicado_e_com_pr_aberto():
    velho = AGORA - dt.timedelta(hours=5)
    w = _wt(unpushed="2 commit(s) não publicados", last_commit=velho)
    assert len(d.achados_worktrees([w], set(), AGORA)) == 1
    assert d.achados_worktrees([w], {"feat"}, AGORA) == []


def test_limitar_resume_o_excedente():
    achados = [("x", f"l{i}") for i in range(12)]
    linhas = d.limitar(achados)
    assert len(linhas) == d.LIMITE_POR_TIPO + 1 and linhas[-1].startswith("… +4 x")
    assert len(d.limitar(achados, todos=True)) == 12


def test_idade():
    assert d.idade(dt.timedelta(minutes=5)) == "5 min"
    assert d.idade(dt.timedelta(hours=5)) == "5 h"
    assert d.idade(dt.timedelta(days=3)) == "3 d"
