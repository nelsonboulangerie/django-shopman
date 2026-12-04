#!/usr/bin/env python3
"""Vigia da máquina local: a seção `== Máquina` do `make estado` (DEV-2026-175).

Em 04/12/2026 o Mac de 8 GB travou (carga 12 a 16 em 8 núcleos, swap 8,1 de 9 GB) com um
`pytest -n 8` local rodando a suíte pesada havia 17 min, contra a regra de que ela vai pelo
preflight na nuvem. O dono teve de avisar. Aqui o Chefe vê antes: carga, memória, disco e os
processos que violam a regra (PID, tempo e worktree, para saber de quem cobrar).

O `local_ci.py` EVITA a disputa (vagas por `flock` para quem passa por ele); este script MEDE
a máquina inteira, inclusive o que nunca passou pela trava. Só stdlib. Nunca mata processo.
Saída sempre 0: medida impossível vira `não medido (<motivo>)`.

    python3 scripts/vigia_maquina.py [--notificar]
"""
from __future__ import annotations

import argparse
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

LIMITE_CARGA_15 = 1.5  # carga de 15 min acima de N vezes os núcleos
LIMITE_SWAP_PCT = 75.0  # swap usado sobre o total
LIMITE_DISCO_PCT = 85.0  # uso do volume do repositório
LIMITE_PYTEST_MIN = 10  # pytest rodando há mais que isso é suíte pesada
NIVEIS_PESADOS = ("preflight", "full")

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


def _argumentos_do_pytest(partes: list[str]) -> list[str] | None:
    """Argumentos do pytest se o processo É o pytest (executável ou `python [flags] -m pytest`),
    ou ``None``. Um `pytest` solto como argumento (`grep -n pytest x`) não conta."""
    if not partes:
        return None
    exe = partes[0].rsplit("/", 1)[-1]
    if exe in ("pytest", "py.test"):
        return partes[1:]
    if exe == "coverage":  # `coverage run [opções] -m pytest`
        return _argumentos_do_pytest(["python", "-m", "coverage", *partes[1:]])
    if exe == "uv" and "run" in partes:  # `uv run [opções] pytest|python -m pytest|coverage run ...`
        resto, i = partes[partes.index("run") + 1 :], 0
        while i < len(resto) and resto[i].startswith("-"):
            i += 2 if resto[i] in ("--with", "--python", "-p", "--project", "--directory", "--group", "--extra") else 1
        return _argumentos_do_pytest(resto[i:])
    if not re.fullmatch(r"python[\d.]*", exe):
        return None
    i, via_coverage = 1, False
    while i < len(partes):
        t = partes[i]
        if t == "-mpytest" or (t == "-m" and partes[i + 1 : i + 2] == ["pytest"]):
            return partes[i + (1 if t == "-mpytest" else 2) :]
        if t == "-mcoverage" or (t == "-m" and partes[i + 1 : i + 2] == ["coverage"]):
            via_coverage = True  # `python -m coverage run [opções] -m pytest ...`
        elif not t.startswith("-") and not via_coverage:
            return None  # um script: o que vem depois é argumento dele
        i += 2 if t in ("-W", "-X", "-m", "-c") else 1
    return None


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
    if any(p.endswith("local_ci.py") for p in partes[:3]) and "run" in partes:
        nivel = next((a for a in partes[partes.index("run") + 1 :] if not a.startswith("-")), None)
        if nivel in NIVEIS_PESADOS:
            return f"preflight local ({nivel})"
    return None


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
    args = ap.parse_args(argv)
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
