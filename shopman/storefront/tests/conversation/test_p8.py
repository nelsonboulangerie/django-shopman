"""A prova do relógio (P8): as contas por relógio e a forma do conjunto. Sem IA e sem loja."""
from __future__ import annotations

import json
from pathlib import Path

from . import p8

SET = Path(__file__).with_name("clock_train.json")


def row(clock: str, config: str = "flash:pensa", *, light=(), technical: str = "", seconds=(2.0,), house: int = 0) -> dict:
    return {"relógio": clock, "config": config, "leves": list(light), "graves": [], "tecnica": technical,
            "medidas": {"segundos_por_mensagem": list(seconds), "frase_da_casa": house, "mensagens_da_casa": len(seconds), "observacao_com_hora": house}}


def test_the_counts_by_clock_tell_who_did_not_reach_the_order():
    done = [row("A fechada", light=["não fechou: o site gravaria o pedido, e a conversa não gravou"], seconds=(30.0, 40.0), house=1),
            row("A fechada", seconds=(3.0,)), row("F controle", seconds=(2.0, 4.0)), row("F controle", technical="o relógio cruzou uma virada")]
    lines = p8.by_clock(done, ["flash:pensa"]).split("\n")
    closed, control, everyone = lines[1].split(), lines[2].split(), lines[3].split()
    assert closed[-7:] == ["2", "0", "1", "1/3", "1", "30.0", "40.0"], closed        # conversas, técnica, não chegou, casa, obs c/ hora, p50, p90
    assert control[-7:] == ["2", "1", "0", "0/2", "0", "4.0", "4.0"], "a técnica não entra nas contas"
    assert everyone[0] == "todos" and everyone[-7:-4] == ["4", "1", "1"]


def test_the_training_set_covers_seven_clocks_with_at_least_four_conversations_each():
    cases = json.loads(SET.read_text(encoding="utf-8"))
    names = [one["id"] for one in cases]
    assert len(cases) == 45 and len(set(names)) == 45 and not any(a != b and b.startswith(a) for a in names for b in names)
    clocks = {}
    for one in cases:
        clock = one["relógio"]
        assert set(clock) >= {"nome", "dia", "hora"} and one["id"][0] == clock["nome"][0]
        clocks.setdefault(clock["nome"], []).append(one["id"])
        assert 2 <= len(one["falas"]) and one["resumo"] and one["quer"].get("pedido") is True, "da primeira mensagem ao pedido registrado"
        assert clock.get("cruza") or int(clock["hora"][3:]) % 30 not in (0, 28, 29), "longe da virada da meia hora: a conversa leva minutos"
    assert len(clocks) == 7 and all(len(ids) >= 4 for ids in clocks.values())
    assert sum(one["relógio"].get("loja", "").endswith("-real") for one in cases) == 6, "o relógio do calendário real da casa"
    assert sum("h" in one["id"].split()[0][1:] for one in cases) == 12, "os casos da hora dita"
    assert sum(bool(one["relógio"].get("cruza")) for one in cases) == 1 and any("ponto" in str(one["respostas"]) for one in cases)
    early = [one["id"] for one in cases if any(reply.get("cedo") for reply in one["resumo"])]
    assert early, "ao menos uma conversa em que ela responde o sim cedo demais"
    for one in cases:
        if any(reply.get("cedo") for reply in one["resumo"]):
            assert one["resumo"][0].get("cedo") and not one["resumo"][-1].get("cedo"), "o sim cedo vem primeiro, e o que vale vem depois"
