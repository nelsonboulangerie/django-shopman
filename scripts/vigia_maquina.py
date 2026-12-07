#!/usr/bin/env python3
"""Vigia da máquina local: a seção `== Máquina` do `make estado` (DEV-2026-175).

Em 04/12/2026 o Mac de 8 GB travou (carga 12 a 16 em 8 núcleos, swap 8,1 de 9 GB) com um
`pytest -n 8` local rodando a suíte pesada havia 17 min, contra a regra de que ela vai pelo
preflight na nuvem. O dono teve de avisar. Aqui o Chefe vê antes: carga, memória, disco e os
processos que violam a regra (PID, tempo e worktree, para saber de quem cobrar).

O `local_ci.py` EVITA a disputa (vagas por `flock` para quem passa por ele); este script MEDE
a máquina inteira, inclusive o que nunca passou pela trava. Só stdlib. Nunca mata processo.
Saída sempre 0: medida impossível vira `não medido (<motivo>)`.

A linha `trava do git:` (DEV-2026-222, #4001) lê o `~/.shopman-trava/<data>.jsonl` da trava do commit do Chefe
(`layer_decision_guard._record`): as barragens por falha do git nas últimas 24 h e a última. Mostra, não alerta.

    python3 scripts/vigia_maquina.py [--notificar]
"""
from __future__ import annotations

import argparse
import json
import math
import os
import platform
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

LIMITE_CARGA_15 = 1.5  # carga de 15 min acima de N vezes os núcleos
LIMITE_SWAP_PCT = 75.0  # swap usado sobre o total
LIMITE_DISCO_PCT = 85.0  # uso do volume do repositório
LIMITE_PYTEST_MIN = 10  # pytest rodando há mais que isso é suíte pesada
NIVEIS_PESADOS = ("preflight", "full")
PASTA_TRAVA = ".shopman-trava"  # relativa ao Path.home(), resolvida na chamada
JANELA_TRAVA_H = 24

DICA_PESADO = "suíte pesada vai pelo preflight na nuvem: git push origin HEAD:refs/heads/ci-preflight/<nome>"


def executar(*cmd: str) -> str:
    try:
        saida = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"{cmd[0]}: {exc.__class__.__name__}") from exc
    if saida.returncode != 0:
        raise RuntimeError(f"{cmd[0]} saiu com {saida.returncode}")
    return saida.stdout


def parse_swap(texto: str) -> tuple[float, float]:
    """`vm.swapusage: total = 9216.00M  used = 8294.50M ...` -> (usado_mb, total_mb)."""
    total = re.search(r"total\s*=\s*([\d.,]+)M", texto)
    usado = re.search(r"used\s*=\s*([\d.,]+)M", texto)
    if not (total and usado):
        raise ValueError("vm.swapusage em formato desconhecido")
    return float(usado.group(1).replace(",", ".")), float(total.group(1).replace(",", "."))


def parse_vm_stat(texto: str) -> tuple[int, int]:
    """`vm_stat` -> (páginas livres, bytes por página)."""
    pagina = re.search(r"page size of (\d+) bytes", texto)
    livres = re.search(r"Pages free:\s+(\d+)", texto)
    if not (pagina and livres):
        raise ValueError("vm_stat em formato desconhecido")
    return int(livres.group(1)), int(pagina.group(1))


def parse_df(texto: str) -> tuple[float, float]:
    """`df -Pk <caminho>` -> (uso em %, GB livres)."""
    linhas = [ln.split() for ln in texto.strip().splitlines()]
    if len(linhas) < 2 or len(linhas[-1]) < 5 or not linhas[-1][4].endswith("%"):
        raise ValueError("df em formato desconhecido")
    campos = linhas[-1]
    return float(campos[4].rstrip("%")), int(campos[3]) / 1024 / 1024


def parse_etime(valor: str) -> int:
    """`[[dd-]hh:]mm:ss` do `ps` -> segundos."""
    dias, _, resto = valor.rpartition("-")
    segundos = 0
    for parte in resto.split(":"):
        segundos = segundos * 60 + int(parte)
    return segundos + (int(dias) * 86400 if dias else 0)


def parse_ps(texto: str) -> list[dict]:
    """`ps -axo pid=,etime=,command=` -> [{pid, segundos, cmd}]."""
    achados = []
    for linha in texto.splitlines():
        m = re.match(r"\s*(\d+)\s+([\d:-]+)\s+(.+)", linha)
        if m:
            achados.append({"pid": int(m.group(1)), "segundos": parse_etime(m.group(2)), "cmd": m.group(3)})
    return achados


def parse_cwd(texto: str) -> str:
    """Saída `lsof -a -p PID -d cwd -Fn`: a linha `n/caminho`."""
    return next((ln[1:] for ln in texto.splitlines() if ln.startswith("n")), "?")


def _usa_n(argumentos: list[str]) -> bool:
    return any(re.fullmatch(r"-n\d*|-nauto|--numprocesses(=.*)?|-n=.*", a) for a in argumentos)


def _nome(token: str) -> str:
    return token.rsplit("/", 1)[-1]


def _argumentos_do_pytest(partes: list[str]) -> list[str] | None:
    """Detecção por PRESENÇA de palavra, nunca por gramática (DEV-2026-175): o processo é pytest
    se o 1º token é um lançador e algum token é `pytest`/`py.test` (pelo nome do arquivo) ou
    `-mpytest`. Devolve os tokens depois dele, ou ``None``. Errar para mais (mostrar um processo a
    mais) é aceito, pois o vigia nunca mata; errar para menos é defeito."""
    if not partes or not re.fullmatch(r"python.*|pytest|py\.test|coverage|uv", _nome(partes[0])):
        return None
    for i, token in enumerate(partes):
        if _nome(token) in ("pytest", "py.test") or token == "-mpytest":
            return partes[i + 1 :]
    return None


def _preflight_local(partes: list[str]) -> str | None:
    """Nível pesado do `local_ci.py run`, em qualquer posição depois do `run`."""
    if "run" not in partes or not any(_nome(p) == "local_ci.py" for p in partes):
        return None
    return next((a for a in partes[partes.index("run") + 1 :] if a in NIVEIS_PESADOS), None)


def motivo_pesado(proc: dict, proprio: int = -1) -> str | None:
    """Por que este processo viola a regra, ou ``None``."""
    if proc["pid"] == proprio:
        return None
    partes = proc["cmd"].split()
    argumentos_pytest = _argumentos_do_pytest(partes)
    if argumentos_pytest is not None:
        if _usa_n(argumentos_pytest):
            return "pytest com -n"
        if proc["segundos"] > LIMITE_PYTEST_MIN * 60:
            return f"pytest há mais de {LIMITE_PYTEST_MIN} min"
    nivel = _preflight_local(partes)
    return f"preflight local ({nivel})" if nivel else None


def formatar_tempo(segundos: int) -> str:
    return f"{segundos // 3600}h{segundos % 3600 // 60:02d}" if segundos >= 3600 else f"{segundos // 60}min"


def avaliar(carga15: float | None, nucleos: int, swap: tuple[float, float] | None,
            disco: tuple[float, float] | None, pesados: list[dict]) -> list[str]:
    """As linhas de alerta, cada uma com o que fazer."""
    alertas = []
    if carga15 is not None and carga15 > LIMITE_CARGA_15 * nucleos:
        alertas.append(f"carga de 15 min {carga15:.1f} em {nucleos} núcleos: pare a suíte mais pesada "
                       "(quem a iniciou decide) e deixe a CI na nuvem fazer o resto")
    if swap and swap[1] > 0 and swap[0] / swap[1] * 100 > LIMITE_SWAP_PCT:
        alertas.append(f"swap em {swap[0] / swap[1] * 100:.0f}%: feche sessões e navegadores que não "
                       "estão em uso antes de abrir outro agente")
    if disco and disco[0] > LIMITE_DISCO_PCT:
        alertas.append(f"disco em {disco[0]:.0f}%: rode `make limpeza ensaio=1` e depois `make limpeza`")
    for p in pesados:
        alertas.append(f"PID {p['pid']} em {p['cwd']} ({p['motivo']}, {formatar_tempo(p['segundos'])}): {DICA_PESADO}")
    return alertas


def cwd_do_processo(pid: int) -> str:
    try:
        return parse_cwd(executar("lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"))
    except RuntimeError:
        return "? (cwd não medido)"


def listar_pesados(ps_texto: str, proprio: int = -1, cwd_de=cwd_do_processo) -> list[dict]:
    pesados = []
    for proc in parse_ps(ps_texto):
        motivo = motivo_pesado(proc, proprio)
        if motivo:
            pesados.append({**proc, "motivo": motivo, "cwd": cwd_de(proc["pid"])})
    return pesados


def _barragem(texto: str, agora: datetime) -> dict | None:
    """Uma linha do registro com as cinco chaves do gravador (``layer_decision_guard._record``), ou ``None``."""
    try:
        dado = json.loads(texto)
        hora = datetime.fromisoformat(dado["hora"])
        textos = [dado[chave] for chave in ("worktree", "comando", "motivo")]
        duracao = dado["duracao_s"]
    except (ValueError, TypeError, KeyError):
        return None
    if hora.tzinfo is None or hora > agora or not all(isinstance(t, str) for t in textos) or isinstance(duracao, bool) or not isinstance(duracao, (int, float)) or not -math.inf < duracao < math.inf:
        return None  # o `json` lê NaN e Infinity, que não são número de JSON; comparar não converte o int ao float
    try:
        hora = hora.astimezone()  # o fuso local da máquina
    except OverflowError:
        pass  # nos limites do calendário, fica no fuso do registro
    worktree, comando, motivo = (" ".join(t.split()) for t in textos)  # uma barragem, uma linha do painel
    return {"hora": hora, "worktree": worktree, "comando": comando, "motivo": motivo, "duracao_s": duracao}


def linha_da_trava(pasta: Path, agora: datetime) -> str:
    """A linha da trava do git (DEV-2026-222), de ``pasta/*.jsonl``; arquivo que não se lê sobe (quem chama mede)."""
    linhas = [ln for arq in sorted(pasta.glob("*.jsonl")) for ln in arq.read_text(encoding="utf-8").splitlines()
              if ln.strip()]
    barragens = [b for ln in linhas if (b := _barragem(ln, agora))]
    ilegiveis = len(linhas) - len(barragens)
    sufixo = f"; {ilegiveis} {'linha ilegível' if ilegiveis == 1 else 'linhas ilegíveis'}" if ilegiveis else ""
    if not barragens:
        return f"trava do git: nenhuma barragem registrada (nada em {pasta}){sufixo}"
    ultima = max(reversed(barragens), key=lambda b: b["hora"])  # no empate, a gravada por último
    quando = f"{ultima['hora']:%d/%m/%Y às %H:%M}"
    causa = f"{ultima['comando']}: {ultima['motivo']}"
    recentes = sum(agora - b["hora"] <= timedelta(hours=JANELA_TRAVA_H) for b in barragens)
    if not recentes:
        return f"trava do git: nenhuma barragem nas últimas {JANELA_TRAVA_H} h; a última foi em {quando} ({causa}){sufixo}"
    return (f"trava do git: {recentes} {'barragem' if recentes == 1 else 'barragens'} nas últimas {JANELA_TRAVA_H} h; a última em "
            f"{quando}, em {ultima['worktree']} ({causa}, {ultima['duracao_s']} s); o registro está em {pasta}{sufixo}")


def _so_mac():
    raise RuntimeError("só no macOS")


def medir(chamada):
    """(valor, None) ou (None, motivo): medida impossível nunca vira erro."""
    try:
        return chamada(), None
    except (RuntimeError, ValueError, OSError) as exc:
        return None, str(exc)


def relatorio(raiz: Path) -> tuple[list[str], list[str]]:
    mac = platform.system() == "Darwin"
    nucleos = os.cpu_count() or 1
    linhas = ["== Máquina"]
    carga, motivo = medir(os.getloadavg)
    carga15 = carga[2] if carga else None
    linhas.append(f"carga 1/5/15 min: {carga[0]:.1f} / {carga[1]:.1f} / {carga[2]:.1f} em {nucleos} núcleos" if carga
                  else f"carga: não medido ({motivo})")
    swap, motivo = medir(lambda: parse_swap(executar("sysctl", "vm.swapusage")) if mac else _so_mac())
    linhas.append(f"swap: {swap[0]:.0f} de {swap[1]:.0f} MB usados" if swap else f"swap: não medido ({motivo})")
    livres, motivo = medir(lambda: parse_vm_stat(executar("vm_stat")) if mac else _so_mac())
    linhas.append(f"memória: {livres[0]} páginas livres ({livres[0] * livres[1] / 2**20:.0f} MB)" if livres
                  else f"memória: não medido ({motivo})")
    disco, motivo = medir(lambda: parse_df(executar("df", "-Pk", str(raiz))))
    linhas.append(f"disco do repositório: {disco[0]:.0f}% usado, {disco[1]:.1f} GB livres" if disco
                  else f"disco: não medido ({motivo})")
    ps_texto, motivo = medir(lambda: executar("ps", "-axo", "pid=,etime=,command="))
    pesados = listar_pesados(ps_texto, os.getpid()) if ps_texto else []
    if ps_texto is None:
        linhas.append(f"processos pesados: não medido ({motivo})")
    for p in pesados:
        linhas.append(f"processo pesado: PID {p['pid']} há {formatar_tempo(p['segundos'])} em {p['cwd']} ({p['motivo']})")
    trava, motivo = medir(lambda: linha_da_trava(Path.home() / PASTA_TRAVA, datetime.now().astimezone()))
    linhas.append(trava or f"trava do git: não medido ({motivo})")
    alertas = avaliar(carga15, nucleos, swap, disco, pesados)
    linhas += [f"ALERTA: {a}" for a in alertas] or ["sem alerta: a máquina está folgada"]
    return linhas, alertas


def notificar(alertas: list[str]) -> None:
    if platform.system() != "Darwin" or not alertas or not shutil.which("osascript"):
        return
    texto = f"{len(alertas)} alerta(s): {alertas[0]}".replace("\\", " ").replace('"', "'")
    subprocess.run(["osascript", "-e", f'display notification "{texto}" with title "Shopman: máquina local"'],
                   capture_output=True, timeout=15, check=False)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--notificar", action="store_true", help="com alerta, notificação do macOS")
    args, _ = ap.parse_known_args(argv)  # opção desconhecida não derruba o make estado
    try:
        linhas, alertas = relatorio(Path(__file__).resolve().parents[1])
        print("\n".join(linhas))
        if args.notificar:
            notificar(alertas)
    except Exception as exc:  # o vigia nunca quebra o `make estado`
        print(f"== Máquina\nnão medido ({exc.__class__.__name__}: {exc})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
