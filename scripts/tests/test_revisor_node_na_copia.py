"""Aceite da DEV-2026-1549 (#4532): o revisor roda o aceite em vitest na cópia de revisão.

A cópia de revisão vem do `git archive`, sem `node_modules`, e sob o sandbox o `npx` não grava no `~/.npm`: a prova
`cd surfaces/s && npx vitest run tests/a.test.ts` de uma ficha nunca rodava, nem para o modelo nem para o `provar`.
Agora o `npm ci` roda fora do sandbox, uma vez por conteúdo de lockfile, numa pasta própria do revisor, e a cópia
recebe um clone dela: o vitest existe na cópia, o comando roda, e o que ele grava fica na cópia.

O `npx` é o de verdade, sem rede (`npm_config_offline`, como sob o perfil do pendente, que nega a rede): não acha o
vitest, não baixa nada e falha. Falsos, só na fronteira: o `npm ci` (um dublê que monta um `vitest` mínimo, um script
que grava os argumentos) e o `sandbox-exec` do macOS, que a CI não tem (um script que só repassa o comando).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import revisor  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which("npx") is None, reason="sem npx no PATH: o aceite roda o npx de verdade")

SUP, OUTRA = "surfaces/loja-nuxt", "surfaces/painel"
FICHA = "docs/frentes/DEV-2099-001.md"
PROVA = {"afirma": "o aceite passa", "comando": f"cd {SUP} && npx vitest run tests/a.test.ts", "saida": 0}
GREP = f"grep -q marca {SUP}/arquivo.txt"
VITEST = """#!/bin/sh
printf '%s\\n' "$@" > vitest-rodou.txt
mkdir -p node_modules/.vite && echo escrita > node_modules/.vite/cache
"""


class Mundo:
    def __init__(self, tmp: Path, monkeypatch):
        self.tmp, self.npm, self.n = tmp, [], 0
        self.falha_npm = False
        self.cache = tmp / "pasta-do-revisor"
        repassa = tmp / "repassa"  # no lugar do `sandbox-exec -f perfil comando...`: roda só o comando
        repassa.write_text('#!/bin/sh\nshift 2\nexec "$@"\n', encoding="utf-8")
        repassa.chmod(0o755)
        original = revisor.run

        def rodar(cmd, **kw):
            if list(cmd[:2]) == ["npm", "ci"]:
                return self.npm_ci(cmd, **kw)
            return original(cmd, **kw)

        monkeypatch.setattr(revisor, "run", rodar)
        monkeypatch.setattr(revisor, "SANDBOX", str(repassa))
        monkeypatch.setattr(revisor, "pasta_do_node", lambda: self.cache, raising=False)
        monkeypatch.setattr(revisor, "perfil_sandbox", lambda copia, estado, root=None: "(version 1)\n")
        monkeypatch.setattr(revisor, "leitura_do_node", lambda node: [])
        monkeypatch.setattr(revisor, "ambiente_da_medicao", self.ambiente)
        monkeypatch.setenv("GH_TOKEN", "ghp_segredo")

    def ambiente(self, copia: Path):
        """O ambiente da medição sem rede: o sandbox do pendente nega a rede, aqui o npm não a usa."""
        (pasta := copia / ".revisor" / "medicao").mkdir(parents=True, exist_ok=True)
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(pasta), "TMPDIR": str(pasta),
               "npm_config_offline": "true", "npm_config_yes": "false", "npm_config_update_notifier": "false"}
        return Path(sys.executable), copia.parent / "pendente.sb", env

    def npm_ci(self, cmd, **kw):
        """O dublê do `npm ci`: um `vitest` mínimo no `node_modules` de `cwd`, como o registro o daria."""
        self.npm.append((list(cmd), kw))
        if self.falha_npm:
            return subprocess.CompletedProcess(cmd, 1, "", "npm ERR! code ENOTCACHED")
        pacote = Path(kw["cwd"]) / "node_modules" / "vitest"
        pacote.mkdir(parents=True)
        (pacote / "package.json").write_text(json.dumps({"name": "vitest", "version": "0.0.0", "bin": {"vitest": "vitest.sh"}}))
        (pacote / "vitest.sh").write_text(VITEST)
        (pacote / "vitest.sh").chmod(0o755)
        (Path(kw["cwd"]) / "node_modules" / ".bin").mkdir()
        (Path(kw["cwd"]) / "node_modules" / ".bin" / "vitest").symlink_to("../vitest/vitest.sh")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    def copia(self, lockfile: str = '{"lockfileVersion": 3}') -> Path:
        """Uma cópia de revisão como a do `na_copia`: só a árvore, sem `node_modules`."""
        self.n += 1
        copia = self.tmp / f"pasta-{self.n}" / "copia"
        for sup, lock in ((SUP, lockfile), (OUTRA, '{"lockfileVersion": 3}')):
            (copia / sup / "tests").mkdir(parents=True)
            (copia / sup / "package.json").write_text(json.dumps({"name": sup, "private": True, "devDependencies": {"vitest": "0.0.0"}}))
            (copia / sup / "package-lock.json").write_text(lock)
            (copia / sup / "tests" / "a.test.ts").write_text("test('a', () => expect(1).toBe(1))\n")
        (copia / SUP / "arquivo.txt").write_text("marca\n")
        (copia / ".revisor").mkdir()
        return copia


@pytest.fixture
def mundo(tmp_path, monkeypatch):
    return Mundo(tmp_path.resolve(), monkeypatch)


def test_a_prova_em_npx_vitest_roda_na_copia_de_revisao(mundo):
    copia = mundo.copia()
    achados = revisor.confere_provas(copia, FICHA, [PROVA])
    assert achados == [], f"a prova `{PROVA['comando']}` não rodou na cópia: {achados}"
    rodou = copia / SUP / "vitest-rodou.txt"
    assert rodou.is_file(), "o vitest da cópia não rodou"
    assert rodou.read_text().split() == ["run", "tests/a.test.ts"]


def test_o_modelo_acha_o_vitest_na_copia_e_o_npm_grava_so_na_copia(mundo, monkeypatch):
    assert callable(getattr(revisor, "node_na_copia", None)), "revisor.node_na_copia não existe: a cópia do modelo não ganha node_modules"
    copia = mundo.copia()
    assert revisor.node_na_copia(copia, [f"{SUP}/tests/a.test.ts", "scripts/revisor.py"]) == []
    tmp = copia / ".revisor" / "tmp"
    tmp.mkdir()
    vistos = {}

    def cli(cmd, **kw):  # no lugar do `dsh`: o que o modelo rodaria, com o ambiente que o revisor lhe dá
        vistos["env"] = kw["env"]
        proc = subprocess.run(["bash", "-c", PROVA["comando"]], cwd=kw["cwd"], env=kw["env"], capture_output=True, text=True)
        vistos["rc"], vistos["saida"] = proc.returncode, proc.stdout + proc.stderr
        return subprocess.CompletedProcess(cmd, 0, "{}", "")

    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-teste")
    monkeypatch.setattr(revisor, "run", cli)
    revisor.chamar_revisor("deepseek", copia, "pedido")
    assert vistos["rc"] == 0, f"o `npx vitest run` do modelo saiu {vistos['rc']}: {vistos['saida'][-600:]}"
    assert (copia / SUP / "vitest-rodou.txt").read_text().split() == ["run", "tests/a.test.ts"]
    cache_do_npm = Path(vistos["env"].get("npm_config_cache", str(Path.home() / ".npm")))
    assert cache_do_npm.is_relative_to(copia), f"o npm do modelo grava em {cache_do_npm}, fora da cópia (o EPERM do ~/.npm)"


def test_npm_ci_uma_vez_por_lockfile_fora_da_copia_e_a_pasta_do_revisor_nao_muda(mundo):
    for _ in range(2):
        assert revisor.confere_provas(mundo.copia(), FICHA, [PROVA]) == []
    assert len(mundo.npm) == 1, f"o mesmo lockfile instalou {len(mundo.npm)} vez(es); devia ser uma"
    cmd, kw = mundo.npm[0]
    assert "--ignore-scripts" in cmd and cmd[cmd.index("--cache") + 1].startswith(str(mundo.cache))
    assert Path(kw["cwd"]).is_relative_to(mundo.cache) and "ghp_segredo" not in kw["env"].values()
    assert not list(mundo.cache.glob("*/node_modules/.vite")), "o vitest da cópia gravou na pasta do revisor"
    assert revisor.confere_provas(mundo.copia('{"lockfileVersion": 3, "outro": 1}'), FICHA, [PROVA]) == []
    assert len(mundo.npm) == 2, "lockfile novo não instalou"


def test_preparacao_que_falha_diz_que_o_aceite_de_frontend_nao_rodou_e_nao_reprova(mundo):
    mundo.falha_npm = True
    achados = revisor.confere_provas(mundo.copia(), FICHA, [PROVA])
    assert [a.get("medido") for a in achados] == ["nao_medido"], f"esperava um nao_medido, veio {achados}"
    assert achados[0]["rebaixado"].startswith("aceite de frontend não rodou: ") and "ENOTCACHED" in achados[0]["rebaixado"]
    assert achados[0]["arquivo"] == f"{SUP}/package-lock.json"
    veredito = revisor.com_medicao({"aceite_rodado": {"comando": "-", "resultado": "-"}, "achados": []}, (achados, "", {}))
    assert veredito["veredito"] == "APROVA", "a preparação que falhou reprovou o PR: o defeito é da máquina, não do código"


@pytest.mark.parametrize("comando, falha_npm, rodou", [
    pytest.param(GREP, False, [], id="achado-1-a-prova-de-grep-que-cita-a-superficie-roda"),
    pytest.param(f"cd {SUP} && vitest run tests/a.test.ts", False, [SUP], id="achado-2-vitest-direto-acha-o-bin-no-PATH"),
    pytest.param(f"cd {OUTRA} && npx vitest run tests/a.test.ts && cd ../loja-nuxt && npx vitest run tests/a.test.ts", False,
                 [SUP, OUTRA], id="achado-3-cd-relativo-prepara-as-duas-superficies"),
    pytest.param(GREP, True, [], id="preparacao-caida-e-a-prova-de-grep-roda-e-passa"),
])
def test_a_prova_roda_sempre_com_o_node_das_superficies_que_cita(mundo, comando, falha_npm, rodou):
    mundo.falha_npm = falha_npm
    copia = mundo.copia()
    achados = revisor.confere_provas(copia, FICHA, [{"afirma": "x", "comando": comando, "saida": 0}])
    assert achados == [], f"a prova `{comando}` não passou: {achados}"
    assert sorted(s for s in (SUP, OUTRA) if (copia / s / "vitest-rodou.txt").is_file()) == sorted(rodou)
