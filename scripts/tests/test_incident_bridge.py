from __future__ import annotations

import importlib.util
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("incident_bridge", ROOT / "scripts/incident_bridge.py")
bridge = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = bridge
SPEC.loader.exec_module(bridge)

NOW = datetime(2026, 11, 21, 18, 0, tzinfo=UTC)


class FakeGitHub(bridge.GitHub):
    def __init__(self, issues, comments=None):
        super().__init__(repo="o/r", token="t")
        self.issues = issues
        self._comments = comments or {}
        self.calls = []
        self.next_number = 9000

    def alert_issues(self):
        return self.issues

    def comments(self, number):
        return self._comments.get(number, [])

    def write(self, method, path, body):
        self.calls.append((method, path, body))
        if method == "POST" and path == "/issues":
            self.next_number += 1
            return {"number": self.next_number}
        return {}


def _group(alert_type="webhook_failed", *, open_count=1, green_hours=None, episodes=1, recurring=False):
    return {
        "fingerprint": f"shop:{alert_type}",
        "type": alert_type,
        "label": "Webhook falhou",
        "owner": "Engenharia",
        "audience": "operations",
        "severity": "critical",
        "open_count": open_count,
        "open_since": (NOW - timedelta(hours=2)).isoformat() if open_count else None,
        "last_seen": (NOW - timedelta(hours=2)).isoformat(),
        "green_since": (NOW - timedelta(hours=green_hours)).isoformat() if green_hours else None,
        "episodes": episodes,
        "recurring": recurring,
        "home": "",
        "order_refs": ["IFOOD-1"],
    }


def _incidents(*groups):
    return bridge.incidents_from_shop({"schema_version": 1, "groups": list(groups)})


def _issue(number, title, *, body="", state="open", labels=("alerta",)):
    return {"number": number, "title": title, "body": body, "state": state, "labels": [{"name": n} for n in labels]}


def test_open_incident_without_issue_opens_one_with_marker_and_status():
    gh = FakeGitHub([])
    actions = bridge.plan_and_apply(_incidents(_group()), gh, now=NOW)
    assert [a.kind for a in actions] == ["abrir"]
    method, path, body = gh.calls[0]
    assert (method, path) == ("POST", "/issues")
    assert "<!-- incident:shop:webhook_failed -->" in body["body"]
    assert body["labels"] == ["alerta"]
    assert "Aberto" in gh.calls[1][2]["body"]


def test_hand_written_issue_is_adopted_not_duplicated_and_never_closed_by_the_bridge():
    gh = FakeGitHub([_issue(3029, "Alerta: lifecycle_phase_stuck")])
    bridge.plan_and_apply(_incidents(_group("lifecycle_phase_stuck")), gh, now=NOW)
    assert not any(path == "/issues" for _m, path, _b in gh.calls)

    gh = FakeGitHub([_issue(3029, "Alerta: lifecycle_phase_stuck")])
    actions = bridge.plan_and_apply(_incidents(_group("lifecycle_phase_stuck", open_count=0, green_hours=30)), gh, now=NOW)
    assert "verde-adotada" in [a.kind for a in actions]
    assert not any(b.get("state") == "closed" for _m, _p, b in gh.calls)


def test_adoption_matches_the_whole_type_only():
    gh = FakeGitHub([_issue(1, "Alerta: ifood_store_sync_failed_v2 outra coisa")])
    bridge.plan_and_apply(_incidents(_group("ifood_store_sync_failed")), gh, now=NOW)
    assert any(path == "/issues" for _m, path, _b in gh.calls)


def test_bridge_issue_closes_after_24h_green_but_not_before():
    own = _issue(10, "Alerta: webhook_failed", body="<!-- incident:shop:webhook_failed -->")
    gh = FakeGitHub([own])
    bridge.plan_and_apply(_incidents(_group(open_count=0, green_hours=5)), gh, now=NOW)
    assert not any(b.get("state") == "closed" for _m, _p, b in gh.calls)

    gh = FakeGitHub([own])
    actions = bridge.plan_and_apply(_incidents(_group(open_count=0, green_hours=25)), gh, now=NOW)
    assert "fechar" in [a.kind for a in actions]


def test_closed_bridge_issue_reopens_when_it_comes_back():
    own = _issue(10, "Alerta: webhook_failed", body="<!-- incident:shop:webhook_failed -->", state="closed")
    gh = FakeGitHub([own])
    actions = bridge.plan_and_apply(_incidents(_group()), gh, now=NOW)
    assert [a.kind for a in actions][0] == "reabrir"


def test_recurring_gets_the_label_once():
    own = _issue(10, "Alerta: webhook_failed", body="<!-- incident:shop:webhook_failed -->")
    gh = FakeGitHub([own])
    bridge.plan_and_apply(_incidents(_group(episodes=3, recurring=True)), gh, now=NOW)
    assert ("POST", "/issues/10/labels", {"labels": ["defeito-recorrente"]}) in gh.calls

    labelled = _issue(10, "Alerta: webhook_failed", body="<!-- incident:shop:webhook_failed -->",
                      labels=("alerta", "defeito-recorrente"))
    gh = FakeGitHub([labelled])
    bridge.plan_and_apply(_incidents(_group(episodes=3, recurring=True)), gh, now=NOW)
    assert not any(p.endswith("/labels") for _m, p, _b in gh.calls)


def _watchman_group(*checks, recurring=False):
    group = _group("watchman_check_failed", episodes=max(c[2] for c in checks), recurring=recurring)
    group["order_refs"] = []
    group["checks"] = [
        {"check": name, "open_count": open_count, "episodes": episodes, "recurring": episodes >= 3,
         "last_seen": NOW.isoformat()}
        for name, open_count, episodes in checks
    ]
    return group


def test_watchman_status_says_which_check_is_open_and_how_many_times_each_came_back():
    """#5566: quem lê a issue sabe qual conferência reprova sem abrir o banco."""
    group = _watchman_group(("search_soft404", 1, 1), ("incident_bridge", 0, 1), ("web_operator", 0, 1))
    text = bridge.status_text(_incidents(group)[0], now=NOW)
    assert "  - `search_soft404`: aberta (1), 1 episódio\n" in text
    assert "  - `incident_bridge`: verde, 1 episódio\n" in text
    assert "Episódios em 7 dias" not in text, "a soma de checks diferentes não é contagem de nada"


def test_recurring_watchman_names_the_check_that_came_back():
    own = _issue(5508, "Alerta: watchman_check_failed", body="<!-- incident:shop:watchman_check_failed -->")
    gh = FakeGitHub([own])
    group = _watchman_group(("search_soft404", 1, 3), ("web_operator", 0, 1), recurring=True)
    bridge.plan_and_apply(_incidents(group), gh, now=NOW)
    assert ("POST", "/issues/5508/labels", {"labels": ["defeito-recorrente"]}) in gh.calls
    [said] = [b["body"] for _m, p, b in gh.calls if p.endswith("/comments") and "defeito" in b["body"]]
    assert said.startswith("Em 7 dias, a conferência `search_soft404` voltou 3 vezes.")
    assert "web_operator" not in said


def test_round_without_state_change_stamps_the_current_round_in_place():
    """A rodada sem mudança de estado carimba o "Conferido em" dela: vigia viva não parece parada (#4025)."""

    own = _issue(10, "Alerta: webhook_failed", body="<!-- incident:shop:webhook_failed -->")
    incident = _incidents(_group())[0]
    text = bridge.status_text(incident, now=NOW - timedelta(days=13))
    gh = FakeGitHub([own], comments={10: [{"id": 77, "body": text}]})
    actions = bridge.plan_and_apply([incident], gh, now=NOW)
    edits = [body["body"] for method, path, body in gh.calls if (method, path) == ("PATCH", "/issues/comments/77")]
    assert len(edits) == 1, gh.calls
    assert f"Conferido em {bridge.local(NOW)}." in edits[0]
    # Só o carimbo mudou: edita o mesmo comentário, não posta outro e não conta como mudança de estado.
    assert [method for method, _p, _b in gh.calls] == ["PATCH"]
    assert actions == []


def test_state_change_edits_the_status_comment_and_counts_as_action():
    own = _issue(10, "Alerta: webhook_failed", body="<!-- incident:shop:webhook_failed -->")
    before = bridge.status_text(_incidents(_group(open_count=1))[0], now=NOW - timedelta(hours=1))
    incident = _incidents(_group(open_count=2))[0]
    gh = FakeGitHub([own], comments={10: [{"id": 77, "body": before}]})
    actions = bridge.plan_and_apply([incident], gh, now=NOW)
    assert gh.calls == [("PATCH", "/issues/comments/77", {"body": bridge.status_text(incident, now=NOW)})]
    assert [a.kind for a in actions] == ["estado"]


def test_bridge_issue_whose_type_left_the_window_closes():
    own = _issue(10, "Alerta: stock_low", body="<!-- incident:shop:stock_low -->")
    gh = FakeGitHub([own])
    actions = bridge.plan_and_apply([], gh, now=NOW)
    assert [a.kind for a in actions] == ["fechar"]


def test_sentry_issue_quiet_for_a_day_is_green():
    issues = [
        {"shortId": "SHOPMAN-12", "status": "unresolved", "lastSeen": (NOW - timedelta(hours=30)).isoformat(),
         "title": "Downtime detected", "level": "error"},
        {"shortId": "SHOPMAN-13", "status": "unresolved", "lastSeen": (NOW - timedelta(hours=1)).isoformat(),
         "firstSeen": (NOW - timedelta(hours=3)).isoformat(), "title": "KeyError", "level": "fatal", "count": "4"},
    ]
    quiet, loud = bridge.incidents_from_sentry(issues, now=NOW)
    assert quiet.is_open is False and quiet.green_since is not None
    assert loud.is_open is True and loud.severity == "critical"


def test_unknown_schema_fails_loudly():
    import pytest

    with pytest.raises(RuntimeError):
        bridge.incidents_from_shop({"schema_version": 2, "groups": []})


def test_status_shows_the_domain_remedy_score():
    group = _group()
    group["remedy"] = {"label": "Reprocessar a NFC-e", "by_outcome": {"resolved": 2, "not_resolved": 1, "skipped": 1}}
    text = bridge.status_text(_incidents(group)[0], now=NOW)
    assert "Remédio do domínio (Reprocessar a NFC-e), 7 dias: 2 resolveu, 1 não resolveu, 1 ficou com gente" in text
    assert bridge.remedy_line({}) == ""


def test_status_shows_ai_readings_and_cost():
    line = bridge.remedy_line({"label": "Reprocessar a NFC-e", "by_outcome": {"resolved": 1}, "ai_readings": 2, "ai_cost_usd": 0.00006})
    assert line.endswith("2 leitura(s) de IA, US$ 0,00006")


# ── DigitalOcean (#3044) ─────────────────────────────────────────────────────


def _metric(*series):
    """``series``: listas de ``(horas_atrás, valor)``, uma por instância."""
    return {
        "status": "success",
        "data": {
            "resultType": "matrix",
            "result": [
                {"metric": {"app_component": "worker"},
                 "values": [[int((NOW - timedelta(hours=h)).timestamp()), str(v)] for h, v in points]}
                for points in series
            ],
        },
    }


def test_restart_counter_counts_only_rises_and_survives_instance_swap():
    payload = _metric([(40, 0), (30, 1), (20, 1)], [(10, 0), (5, 2)])  # instância trocada no deploy
    moments = bridge.restarts_in(payload)
    assert len(moments) == 3
    assert moments[0] == NOW - timedelta(hours=30)


def test_component_that_restarted_today_is_open_with_engineering():
    incidents = bridge.incidents_from_digitalocean(
        {"worker": {"restart": _metric([(30, 0), (3, 1)]), "memory": _metric([(3, 55.0)])}}, now=NOW,
    )
    restart = next(i for i in incidents if i.fingerprint == "do:worker:restart")
    memory = next(i for i in incidents if i.fingerprint == "do:worker:memoria")
    assert restart.is_open and restart.owner == "Engenharia" and restart.open_count == 1
    assert not memory.is_open


def test_component_quiet_for_a_day_is_green_since_its_last_restart_and_closes():
    incidents = bridge.incidents_from_digitalocean(
        {"worker": {"restart": _metric([(40, 0), (30, 1), (1, 1)]), "memory": _metric([(1, 96.0)])}}, now=NOW,
    )
    restart = next(i for i in incidents if i.fingerprint == "do:worker:restart")
    memory = next(i for i in incidents if i.fingerprint == "do:worker:memoria")
    assert not restart.is_open and restart.green_since == NOW - timedelta(hours=30)
    assert memory.is_open, "memória acima de 90% hoje é incidente"

    own = _issue(10, "Alerta: worker (reinícios do componente, DigitalOcean)", body="<!-- incident:do:worker:restart -->")
    gh = FakeGitHub([own])
    actions = bridge.plan_and_apply([restart], gh, now=NOW)
    assert "fechar" in [a.kind for a in actions]


def test_digitalocean_failure_does_not_stop_the_round(monkeypatch, capsys):
    monkeypatch.setenv("INCIDENTS_URL", "https://loja/incidents/")
    monkeypatch.setenv("INCIDENTS_TOKEN", "x")
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setenv("GITHUB_TOKEN", "g")
    monkeypatch.setenv("DO_READ_TOKEN", "d")
    monkeypatch.setenv("DO_APP_NAME", "shopman")
    monkeypatch.delenv("SENTRY_AUTH_TOKEN", raising=False)
    monkeypatch.setattr(bridge, "_get_json", lambda url, **_: ({"schema_version": 1, "groups": []}, ""))
    monkeypatch.setattr(bridge, "_do_components", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("sem app")))
    monkeypatch.setattr(bridge.GitHub, "alert_issues", lambda self: [])
    assert bridge.main(["--dry-run"]) == 0
    assert "DigitalOcean não leu" in capsys.readouterr().out
