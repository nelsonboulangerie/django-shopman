#!/usr/bin/env python3
"""A suíte da fila com o relógio deslocado, de madrugada no `main` (#5120, causa 3; DEV-2026-1578).

Medido de 14 a 23/12/2026 (L214): teste que lê o relógio real derrubou a fila 7 vezes. O iFood
com data fixa, a data parada do #5736, a geometria e o relógio dos #5412 e #5675. Cada um só
apareceu na hora em que quebrava, e reprovou PR alheio antes do conserto.

O workflow `clock-shift-nightly.yml` roda os mesmos shards do Runtime Gate (shop, backstage e
storefront) com o relógio do processo do pytest deslocado pelo libfaketime para três horas de
Brasília: 10h00, 23h55 (a rodada cruza a meia-noite) e 00h05. Os shards usam SQLite no próprio
processo, então o "agora" do banco desloca junto. O teste que depende da hora quebra ali, e não
na fila.

Subcomandos (só stdlib; o job do aviso não instala dependência):

- ``plano``: a matriz (horas e shards) em JSON, a única fonte do workflow e do aviso;
- ``deslocamento <hora>``: o instante alvo e o ``FAKETIME`` relativo, no formato do ``GITHUB_OUTPUT``;
- ``confere --alvo <ISO>``: prova que o relógio do Python e o do SQLite estão no alvo (sem isso,
  um libfaketime que não carregou rodaria a suíte na hora real e daria verde sem provar nada);
- ``resultado``: o JSON que cada job da matriz deixa no artefato;
- ``aviso``: abre a issue fixa ou comenta na aberta (teste, hora simulada e link do run); run cortado
  (cancelado ou tempo esgotado) também avisa, como "cortado"; só o verde completo fecha. Fora do `main` é ensaio: escreve o que faria e não toca em issue.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))

from issue_aberta import criar_issue, gh_cli, issue_aberta  # noqa: E402

BRASILIA = ZoneInfo("America/Sao_Paulo")
#: As horas de risco: o meio do expediente, cinco minutos antes da virada (a rodada cruza a
#: meia-noite) e cinco minutos depois dela.
HORAS = ("10h00", "23h55", "00h05")
#: Os shards do Runtime Gate (`tests-shop-shards`, `tests-backstage-shards` e o test-storefront
#: da matriz `tests`), como alvo do Makefile sem o `test-`. A trava
#: `scripts/tests/test_relogio_deslocado_na_ci.py` reprova se o gate mudar e isto não.
ALVOS = (
    "shop-heavy", "shop-rest-1", "shop-rest-2",
    "backstage-seed-1", "backstage-seed-2", "backstage-heavy-1", "backstage-heavy-2",
    "backstage-rest-1", "backstage-rest-2", "backstage-rest-3",
    "storefront",
)
#: Testes que o libfaketime não sabe deslocar, e por quê. Eles provam o relógio de teste por arquivo
#: (`config/test_clock.py`), que mede o "agora" a partir do mtime do arquivo. O mtime vem do kernel,
#: na hora real, e o libfaketime do Ubuntu (0.9.10) não o desloca no `stat` do Python: medido no run
#: 51290716991, os três deram exatamente a diferença do deslocamento, nas três horas. Fora da máquina
#: com libfaketime eles leem um relógio só e passam (rodam na fila). Só encolhe.
FORA_DO_RELOGIO = {
    "shopman/shop/tests/e2e/test_experience_compare_clock.py::test_as_quatro_rodadas_gravam_o_mesmo_instante":
        "mtime do arquivo do relógio de teste",
    "shopman/shop/tests/test_experience_compare_closed.py::test_o_relogio_fixo_governa_o_localtime_do_seed":
        "mtime do arquivo do relógio de teste",
    "shopman/shop/tests/test_journeys_stack_clock.py::test_sem_relogio_o_seed_comeca_hoje_as_19h_na_casa":
        "mtime do arquivo do relógio de teste",
}
TITLE = "Teste de relógio reprovou com a hora deslocada no main"
LABEL = "alerta"
WORKFLOW = "clock-shift-nightly.yml"
#: Quanto o relógio conferido pode se afastar do alvo: o tempo entre o deslocamento e a conferência.
FOLGA = timedelta(minutes=5)
ERRO_MAX = 200  # o repositório é público: a mensagem do teste vai cortada
LINHAS_MAX = 40


def plano() -> dict:
    return {"hora": list(HORAS), "alvo": list(ALVOS)}


def alvo_de(hora: str, agora: datetime) -> datetime:
    """O instante de Brasília na `hora` (``23h55``) do dia de hoje em Brasília."""
    hh, mm = (int(p) for p in hora.split("h"))
    hoje = agora.astimezone(BRASILIA).date()
    return datetime(hoje.year, hoje.month, hoje.day, hh, mm, tzinfo=BRASILIA)


def deslocamento(hora: str, agora: datetime) -> tuple[datetime, str]:
    """O alvo e o ``FAKETIME`` relativo (segundos com sinal) que leva o relógio do processo até ele."""
    alvo = alvo_de(hora, agora)
    segundos = round((alvo - agora).total_seconds())
    return alvo, f"{segundos:+d}"


def relogios() -> dict[str, datetime]:
    """O "agora" de cada relógio que a suíte lê: o do Python (datetime e time) e o do SQLite."""
    with sqlite3.connect(":memory:") as db:
        (sqlite_epoch,) = db.execute("select strftime('%s', 'now')").fetchone()
    return {
        "datetime.now": datetime.now(UTC),
        "time.time": datetime.fromtimestamp(time.time(), UTC),
        "sqlite now": datetime.fromtimestamp(int(sqlite_epoch), UTC),
    }


def confere(alvo: datetime, lidos: dict[str, datetime]) -> list[str]:
    """Os relógios fora do alvo, um por linha; vazio quando todos deslocaram."""
    return [f"{nome} marca {valor.astimezone(BRASILIA):%d/%m %H:%M:%S}, longe de {alvo:%d/%m %H:%M} (Brasília)"
            for nome, valor in lidos.items() if abs(valor - alvo) > FOLGA]


def falhas_do_junit(caminho: Path) -> list[tuple[str, str]]:
    """(teste, primeira linha do erro) de cada caso que reprovou ou deu erro no junit do pytest."""
    try:
        raiz = ET.parse(caminho).getroot()
    except (OSError, ET.ParseError):
        return []
    achados = []
    for caso in raiz.iter("testcase"):
        for tipo in ("failure", "error"):
            no = caso.find(tipo)
            if no is not None:
                teste = f"{caso.get('classname', '')}::{caso.get('name', '')}"
                erro = " ".join((no.get("message") or no.text or tipo).split())[:ERRO_MAX]
                achados.append((teste, erro))
                break
    return achados


def ler_resultados(pasta: Path) -> dict[tuple[str, str], dict]:
    """Os resultados que os jobs da matriz deixaram (``<pasta>/<artefato>/resultado.json``), por (hora, alvo)."""
    lidos = {}
    for arquivo in sorted(pasta.glob("*/resultado.json")):
        try:
            dado = json.loads(arquivo.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        dado["falhas"] = falhas_do_junit(arquivo.parent / "junit.xml")
        lidos[(dado.get("hora", ""), dado.get("alvo", ""))] = dado
    return lidos


def linhas_de_falha(resultados: dict[tuple[str, str], dict]) -> list[str]:
    """Uma linha de tabela por teste reprovado; o job que reprovou sem teste nomeado também vira linha."""
    linhas = []
    for hora in HORAS:
        for alvo in ALVOS:
            dado = resultados.get((hora, alvo))
            quando = f"{hora} ({dado['alvo_iso'][8:10]}/{dado['alvo_iso'][5:7]})" if dado and dado.get("alvo_iso") else hora
            if dado is None:
                linhas.append(f"| {quando} | `{alvo}` | (cortado) | o job foi cortado (cancelado ou tempo esgotado) antes de guardar o resultado: veja o log do run |")
            elif "cancelled" in (dado.get("job"), dado.get("conferido"), dado.get("conclusao")):
                linhas.append(f"| {quando} | `{alvo}` | (cortado) | a suíte foi cortada (cancelada ou tempo esgotado) antes de terminar: veja o log do run |")
            elif dado.get("conferido") == "failure":
                linhas.append(f"| {quando} | `{alvo}` | (relógio) | o relógio não deslocou: a suíte não rodou na hora simulada |")
            elif dado.get("conferido") != "success":
                linhas.append(f"| {quando} | `{alvo}` | (preparo) | o job reprovou antes do relógio (instalação): veja o log do run |")
            elif dado.get("conclusao") != "success":
                if dado["falhas"]:
                    linhas += [f"| {quando} | `{alvo}` | `{teste}` | {erro.replace('|', '/')} |" for teste, erro in dado["falhas"]]
                else:
                    linhas.append(f"| {quando} | `{alvo}` | (nenhum teste nomeado) | reprovou fora dos testes (coleta ou tempo): veja o log do run |")
    return linhas


def corpo_da_falha(linhas: list[str], run_url: str, sha: str, agora: datetime) -> str:
    cortadas = linhas[:LINHAS_MAX]
    resto = len(linhas) - len(cortadas)
    return "\n".join([
        f"A rodada da madrugada com o relógio deslocado não passou inteira (reprovou ou foi cortada) em {agora.astimezone(BRASILIA):%d/%m/%Y %H:%M} "
        f"(Brasília), no `main` `{sha[:9]}`: {run_url}",
        "",
        "| hora simulada | shard | teste | erro |",
        "|---|---|---|---|",
        *cortadas,
        *([f"| | | e mais {resto} | no run |"] if resto else []),
        "",
        "O que fazer: o teste lê o relógio real e só passa em algumas horas. Fixe o relógio dentro dele "
        "(o padrão da casa: `patch` de `timezone.now`, como no #5704 e no #5761) e rode de novo "
        f"`gh workflow run {WORKFLOW} --ref main`. Teste que reprova nas três horas não é de relógio: "
        "o `main` está vermelho.",
        "",
        "Esta issue fecha sozinha quando uma rodada inteira passar. #5120, DEV-2026-1578.",
    ])


def decidir(resultado_plano: str, resultado_matriz: str, resultados: dict) -> tuple[str, list[str]]:
    """``success`` só para a rodada inteira verde; qualquer outra coisa é ``failure``, com as linhas da falha.

    Run cortado (cancelado ou tempo esgotado) é falha silenciosa se não avisar: conta como falha e diz "cortado".
    """
    if resultado_plano == "cancelled":
        return "failure", ["| todas | todos | (cortado) | o plano foi cortado (cancelado ou tempo esgotado) e nenhuma hora rodou: veja o log do run |"]
    if resultado_plano != "success":
        return "failure", ["| todas | todos | (plano) | o libfaketime não instalou e nenhuma hora rodou: veja o log do run |"]
    linhas = linhas_de_falha(resultados)
    if resultado_matriz == "success" and not linhas:
        return "success", []
    if resultado_matriz == "cancelled" and not any("(cortado)" in linha for linha in linhas):
        linhas.append("| ? | ? | (cortado) | a matriz foi cortada (cancelada ou tempo esgotado): veja o log do run |")
    return "failure", linhas or ["| ? | ? | (matriz) | a matriz reprovou sem resultado legível: veja o log do run |"]


def aviso(decisao: str, linhas: list[str], gh, run_url: str, sha: str, assignee: str = "",
          ensaio: bool = False, agora: datetime | None = None) -> str:
    """Aplica a decisão à issue fixa e diz o que fez. Em ensaio, diz o que faria e não chama o gh."""
    corpo = corpo_da_falha(linhas, run_url, sha, agora or datetime.now(UTC)) if decisao == "failure" else ""
    if ensaio:
        if decisao == "success":
            return f"ensaio: verde nas {len(HORAS)} horas; no main fecharia a issue \"{TITLE}\" se aberta"
        return f"ensaio: no main abriria ou comentaria a issue \"{TITLE}\" com:\n\n{corpo}"
    aberta = issue_aberta(gh, TITLE)
    if decisao == "success":
        if aberta is None:
            return "verde nas três horas, sem issue: nada a fazer"
        n = str(aberta["number"])
        gh("issue", "comment", n, "--body", f"A rodada com o relógio deslocado voltou a passar nas três horas: {run_url}. Fechando.")
        gh("issue", "close", n)
        return f"issue #{n} fechada"
    if aberta is not None:
        gh("issue", "comment", str(aberta["number"]), "--body", corpo)
        return f"issue #{aberta['number']} comentada:\n\n{corpo}"
    criar_issue(gh, TITLE, LABEL, corpo, assignee)
    return f"issue aberta:\n\n{corpo}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("plano")
    p = sub.add_parser("deslocamento")
    p.add_argument("hora", choices=HORAS)
    p = sub.add_parser("confere")
    p.add_argument("--alvo", required=True)
    p = sub.add_parser("resultado")
    for nome in ("--hora", "--alvo", "--alvo-iso", "--job", "--conferido", "--conclusao"):
        p.add_argument(nome, default="")
    p = sub.add_parser("aviso")
    p.add_argument("--plano", required=True, help="needs.plano.result")
    p.add_argument("--matriz", required=True, help="needs.relogio.result")
    p.add_argument("--dir", type=Path, required=True, help="pasta com um artefato por job da matriz")
    p.add_argument("--ensaio", action="store_true", help="fora do main: diz o que faria, sem tocar em issue")
    args = parser.parse_args(argv)

    if args.cmd == "plano":
        print(json.dumps(plano(), separators=(",", ":")))
    elif args.cmd == "deslocamento":
        alvo, faketime = deslocamento(args.hora, datetime.now(UTC))
        deselect = " ".join(f"--deselect {teste}" for teste in FORA_DO_RELOGIO)
        print(f"alvo={alvo.isoformat()}\nfaketime={faketime}\ndeselect={deselect}")
    elif args.cmd == "confere":
        alvo = datetime.fromisoformat(args.alvo)
        fora = confere(alvo, relogios())
        for linha in fora:
            print(f"::error title=Relógio não deslocou::{linha}")
        if fora:
            return 1
        print(f"relógio do Python e do SQLite em {alvo:%d/%m %H:%M} (Brasília)")
    elif args.cmd == "resultado":
        print(json.dumps({"hora": args.hora, "alvo": args.alvo, "alvo_iso": args.alvo_iso, "job": args.job,
                          "conferido": args.conferido, "conclusao": args.conclusao}))
    else:
        decisao, linhas = decidir(args.plano, args.matriz, ler_resultados(args.dir))
        texto = aviso(decisao, linhas, gh_cli, os.environ["RUN_URL"], os.environ.get("GITHUB_SHA", ""),
                      os.environ.get("ASSIGNEE", ""), ensaio=args.ensaio)
        print(texto)
        resumo = os.environ.get("GITHUB_STEP_SUMMARY")
        if resumo:
            with open(resumo, "a", encoding="utf-8") as fh:
                fh.write(texto + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
