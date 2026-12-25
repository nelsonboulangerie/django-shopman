"""O checkout da CI desiste de uma conexão parada, e aí a action tenta de novo.

Em 25/12/2026 o ``git fetch`` do ``actions/checkout`` ficou 10 e 21 minutos sem
terminar na fila de merge. A action repete o fetch quando o git falha; conexão
parada não falha sozinha. Estes testes medem o comportamento: o git, com o
``env:`` que o workflow da fila declara, sai com erro num servidor que aceita e
emudece, e num que goteja. E o gate reprova workflow novo sem a proteção.
"""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import textwrap
import threading
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.varredura

REPO_ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
GATE = REPO_ROOT / "scripts" / "check_workflow_budgets.py"
KEYS = ("GIT_HTTP_LOW_SPEED_LIMIT", "GIT_HTTP_LOW_SPEED_TIME")


def queue_workflows_with_checkout() -> dict[str, dict]:
    found = {}
    for path in sorted(WORKFLOWS.glob("*.yml")):
        text = path.read_text(encoding="utf-8")
        data = yaml.safe_load(text)
        if "merge_group" in (data.get("on") or data.get(True) or {}) and "actions/checkout@" in text:
            found[path.name] = data.get("env") or {}
    return found


def test_queue_workflows_declare_when_git_gives_up():
    found = queue_workflows_with_checkout()
    assert "surfaces-gate.yml" in found
    missing = [name for name, env in found.items() if not all(env.get(k) for k in KEYS)]
    assert missing == []


def _serve(bytes_per_second: int) -> socket.socket:
    """Servidor que aceita e, se pedido, goteja uma resposta que nunca acaba."""
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    held: list[socket.socket] = []

    def drip(conn: socket.socket) -> None:
        try:
            conn.recv(65536)
            conn.sendall(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/x-git-upload-pack-advertisement\r\n"
                b"Content-Length: 100000000\r\n\r\n001e# service=git-upload-pack\n0000"
            )
            while True:
                conn.sendall(b"x" * (bytes_per_second // 10))
                threading.Event().wait(0.1)
        except OSError:
            pass

    def accept() -> None:
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return
            held.append(conn)
            if bytes_per_second:
                threading.Thread(target=drip, args=(conn,), daemon=True).start()

    threading.Thread(target=accept, daemon=True).start()
    return server


@pytest.mark.parametrize("bytes_per_second", [0, 150_000], ids=["mute", "trickle"])
def test_git_fails_on_stalled_fetch(tmp_path: Path, bytes_per_second: int):
    declared = queue_workflows_with_checkout()["surfaces-gate.yml"]
    assert all(declared.get(k) for k in KEYS), "a fila não diz quando o git desiste"
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    server = _serve(bytes_per_second)
    env = {k: v for k, v in os.environ.items() if "proxy" not in k.lower()}
    env["GIT_HTTP_LOW_SPEED_LIMIT"] = str(declared[KEYS[0]])
    # O limite é o do workflow; o tempo encurta para o teste não esperar 60 s.
    env["GIT_HTTP_LOW_SPEED_TIME"] = "2"
    process = subprocess.Popen(
        ["git", "-C", str(tmp_path), "fetch", f"http://127.0.0.1:{server.getsockname()[1]}/r.git"],
        env=env,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        _, stderr = process.communicate(timeout=30)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        stderr = None
    finally:
        server.close()
    assert stderr is not None, "o git seguiu esperando a conexão parada"
    assert process.returncode != 0
    assert "Operation too slow" in stderr


def test_gate_rejects_new_queue_workflow_without_protection(tmp_path: Path):
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "novo.yml").write_text(
        textwrap.dedent(
            """
            name: Novo
            "on":
              merge_group:
            jobs:
              build:
                runs-on: ubuntu-latest
                steps:
                  - uses: actions/checkout@v7
            """
        ),
        encoding="utf-8",
    )
    gate = tmp_path / "scripts" / "check_workflow_budgets.py"
    gate.parent.mkdir()
    gate.write_text(GATE.read_text(encoding="utf-8"), encoding="utf-8")
    result = subprocess.run([sys.executable, str(gate)], capture_output=True, text=True, check=False)
    assert result.returncode == 1, result.stdout
    assert "GIT_HTTP_LOW_SPEED_TIME" in result.stderr
