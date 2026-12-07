"""A vigia do audit npm abre, atualiza e fecha UMA issue (DEV-2026-132)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import npm_audit_watch as w  # noqa: E402

FAIL = {"marketing-nuxt": "- tar (high)\n  GHSA-25mm-r35j-6hgm: sem allowlist. UnpackSync"}


def fake(issues=()):
    calls = []

    def gh(*args):
        calls.append(args)
        if args[0] == "issue" and args[1] == "list":
            assert "--jq" not in args  # o falso não aplica jq: devolve o JSON que o gh devolveria
            campos = args[args.index("--json") + 1].split(",")
            return json.dumps([{c: issue[c] for c in campos} for issue in issues])
        if args[0] == "api":
            return json.dumps({"vulnerabilities": [{"package": {"name": "tar"}, "vulnerable_version_range": ">= 7.5.22, < 8.0.0", "first_patched_version": "8.0.0"}]})
        return ""
    return gh, calls


def test_abre_a_issue_com_ghsa_e_versao_corrigida():
    gh, calls = fake()
    assert w.reconcile(FAIL, gh, "url") == "issue aberta"
    create = next(c for c in calls if c[:2] == ("issue", "create"))
    assert create[3] == w.ISSUE_TITLE and "GHSA-25MM-R35J-6HGM" in create[5] and "→ 8.0.0" in create[5]


def test_mesmo_conjunto_nao_repete_nem_comenta():
    gh, calls = fake([{"number": 7, "title": w.ISSUE_TITLE, "body": "GHSA-25MM-R35J-6HGM"}])
    assert "nada a fazer" in w.reconcile(FAIL, gh, "url")
    assert not any(c[:2] in (("issue", "comment"), ("issue", "edit")) for c in calls)


def test_alerta_novo_atualiza_e_comenta():
    gh, calls = fake([{"number": 7, "title": w.ISSUE_TITLE, "body": "GHSA-aaaa-bbbb-cccc"}])
    assert w.reconcile(FAIL, gh, "url") == "issue #7 atualizada"
    assert any(c[:2] == ("issue", "edit") for c in calls)


def test_audit_verde_fecha_a_issue_aberta():
    gh, calls = fake([{"number": 7, "title": w.ISSUE_TITLE, "body": "x"}])
    assert w.reconcile({}, gh, "url") == "issue #7 fechada"
    assert any(c[:2] == ("issue", "close") for c in calls)


def test_audit_verde_sem_issue_nao_faz_nada():
    gh, calls = fake()
    assert "nada a fazer" in w.reconcile({}, gh, "url")
    assert not any(c[0] == "issue" and c[1] != "list" for c in calls)


def test_issue_de_titulo_parecido_nao_e_a_da_vigia():
    parecidas = [{"number": 3900, "title": f"{w.ISSUE_TITLE} de novo", "body": "GHSA-25MM-R35J-6HGM"},
                 {"number": 3901, "title": f"Investigar {w.ISSUE_TITLE.lower()}", "body": "x"}]
    exata = {"number": 7, "title": w.ISSUE_TITLE, "body": "x"}
    for falhas, issues, esperado in ((FAIL, parecidas, "issue aberta"),
                                     ({}, parecidas, "audit verde, sem issue: nada a fazer"),
                                     ({}, [*parecidas, exata], "issue #7 fechada")):
        gh, calls = fake(issues)
        assert w.reconcile(falhas, gh, "url") == esperado
        assert not any(n in c for c in calls for n in ("3900", "3901"))
