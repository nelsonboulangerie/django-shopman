"""Aceite da DEV-2026-270 (tarefa 1): o pendente em TS (Vitest e Playwright).

Sem Django, sem rede, sem `node_modules`: o `rodar` é um dublê que responde por comando (como o
`pytest_falso` de `test_revisor.py`) e as configs do repositório se leem como texto."""
from __future__ import annotations

import inspect
import json
import os
import posixpath
import re
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
ROOT = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))

import check_commitments as guard  # noqa: E402
import revisor  # noqa: E402
from check_frentes import caminho_pendente  # noqa: E402

SUP = "surfaces/s"
VT, VT2 = f"{SUP}/tests/pages/pendente_a.test.ts", f"{SUP}/tests/pages/pendente_b.test.ts"
PW, PWN = f"{SUP}/tests/e2e/pendente_p.spec.ts", f"{SUP}/tests/e2e/alpha/journeys/pendente_j.spec.ts"
PWV = f"{SUP}/tests/e2e/visual/shots/pendente_v.spec.ts"
PY = "t/pendente_test_x.py"
LEIT = '(subpath "/marca-leitura-do-node")'
CFG_RAIZ, CFG_ALPHA = "playwright.config.ts", "tests/e2e/alpha/playwright.config.ts"
ASSERCAO = {"vt": "AssertionError: expected 1 to be 2", "pw": "Error: expect(received).toBe(expected)"}
ERRO = "TypeError: x is not a function"


def seguro(fn, *args, **kw):
    """Roda `fn`; qualquer exceção que não seja de asserção ou `Indisponivel` vira falha de asserção."""
    try:
        return fn(*args, **kw)
    except (AssertionError, revisor.Indisponivel):
        raise
    except Exception as exc:  # noqa: BLE001
        assert False, f"{type(exc).__name__}: {exc}"  # noqa: B011, PT015


def exige_indisponivel(fn) -> None:
    try:
        fn()
    except revisor.Indisponivel:
        return
    except Exception as exc:  # noqa: BLE001
        assert False, f"esperava Indisponivel, veio {type(exc).__name__}: {exc}"  # noqa: B011, PT015
    assert False, "esperava Indisponivel e nada foi levantado"  # noqa: B011, PT015


def existe(*nomes: str) -> None:
    for nome in nomes:
        assert callable(getattr(revisor, nome, None)), f"revisor.{nome} não existe"


def caso(**kw) -> dict:
    return {"rc": 1, "estado": "failed", "json": True, **kw}


def tipo_do(cmd: list[str]) -> str:
    if cmd[0] == "npm":
        return "npm"
    if cmd[3:5] == ["/bin/sh", "-c"]:
        return "post"
    return ("vt" if cmd[4].endswith("vitest.mjs") else "pw") + ("-controle" if {"list", "--list"} & set(cmd) else "")


class Mundo:
    def __init__(self, tmp: Path):
        self.tmp, self.raiz, self.copia = tmp, tmp / "raiz", tmp / "pasta" / "copia"
        self.medicao = self.copia / ".revisor" / "medicao"
        self.node, self.navegador = tmp / "nodebin" / "node", tmp / "browsers" / "chromium_headless_shell-1234"
        self.chamadas, self.irmaos, self.saidas, self.rodadas, self.ambiente_py = [], [], [], [], False
        self.cfg = {"npm": 0, "post": 0, "controle": 0, "controle_out": None, "caso": lambda rel, ci: caso()}

    def escreve(self, rel: str, texto: str = "") -> None:
        (arq := self.copia / rel).parent.mkdir(parents=True, exist_ok=True)
        arq.write_text(texto)

    def perfil(self) -> str:
        arq = self.copia.parent / "pendente-ts.sb"
        assert arq.is_file(), "o perfil pendente-ts.sb não foi escrito"
        return arq.read_text()

    def medir(self, *pendentes: str):
        return seguro(revisor.medir_pendentes, self.copia, list(pendentes), "base", self.rodar)

    def tipos(self) -> list[str]:
        return [tipo_do(c) if "pytest" not in c else "py" for c, _ in self.chamadas]

    def de(self, tipo: str) -> list[tuple[list[str], dict]]:
        return [(c, kw) for c, kw in self.chamadas if "pytest" not in c and tipo_do(c) == tipo]

    def rodar(self, cmd, **kw):
        self.chamadas.append((cmd, kw))
        env, cwd = kw["env"], Path(kw["cwd"])
        assert "segredo" not in env.values()  # nenhum segredo do ambiente chega a nenhum comando
        for arg in cmd:  # todo caminho de teste ou de config existe relativo ao cwd do comando
            arg = arg.removeprefix("--config=")
            assert not arg.endswith((".test.ts", ".spec.ts", ".config.ts")) or (cwd / arg).is_file(), f"{arg} em {cwd}"
        if "pytest" in cmd:
            falha = "--collect-only" not in cmd
            return subprocess.CompletedProcess(cmd, int(falha), f"=== short test summary info ===\nFAILED {cmd[-1]}::test_x" if falha else "", "")
        tipo = tipo_do(cmd)
        if tipo in ("npm", "vt", "pw"):
            assert kw["timeout"] == revisor.LIMITE_PENDENTE
        if tipo in ("npm", "post", "vt-controle", "pw-controle"):
            rc = self.cfg[{"npm": "npm", "post": "post"}.get(tipo, "controle")]
            if rc == "timeout":
                raise subprocess.TimeoutExpired(cmd, kw["timeout"])
            saida = self.cfg["controle_out"] if self.cfg["controle_out"] is not None else cmd[-1]
            return subprocess.CompletedProcess(cmd, rc, saida + "\n" if tipo == "vt-controle" else "", "")
        return self._rodada(cmd, kw, tipo, cwd)

    def _rodada(self, cmd, kw, tipo, cwd):
        rel = next(a for a in cmd[5:] if a.endswith((".test.ts", ".spec.ts")))
        ci = "GITHUB_REF" in kw["env"]
        sp = self.cfg["caso"](rel, ci)
        if sp == "timeout":
            raise subprocess.TimeoutExpired(cmd, kw["timeout"])
        if tipo == "vt":
            saida = Path(next(a for a in cmd if a.startswith("--outputFile=")).split("=", 1)[1])
        else:
            saida = Path(kw["env"]["PLAYWRIGHT_JSON_OUTPUT_NAME"])
        assert saida.parent == self.medicao and not saida.exists() and saida not in self.saidas  # arquivo novo a cada rodada
        self.saidas.append(saida)
        self.rodadas.append((tipo, rel, ci))
        msg = sp.get("msg") or ASSERCAO[tipo]
        if sp["json"]:
            saida.parent.mkdir(parents=True, exist_ok=True)
            saida.write_text("{ não é json" if sp["json"] == "lixo" else json.dumps(self._dado(tipo, cwd, rel, sp, msg)))
        return subprocess.CompletedProcess(cmd, sp["rc"], f"SAIDA-CRUA-{tipo}", "")

    @staticmethod
    def _dado(tipo, cwd, rel, sp, msg):
        estado = sp["estado"]
        if tipo == "vt":
            entradas = [{"name": str(cwd / "tests/outro.test.ts"), "status": "failed",
                         "assertionResults": [{"status": "failed", "failureMessages": [ERRO]}]}]  # o vizinho que falha não conta
            if estado in ("failed", "passed"):
                entradas.append({"name": str(cwd / rel), "status": estado, "assertionResults": [
                    {"status": estado, "failureMessages": [msg] if estado == "failed" else []}]})
            elif estado == "vazio":  # arquivo sem teste: status failed e nenhum assertionResult
                entradas.append({"name": str(cwd / rel), "status": "failed", "assertionResults": []})
            return {"testResults": entradas}
        raiz = (cwd / rel).parent  # o rootDir do JSON é a pasta do pendente, não a testDir
        feito = {"file": Path(rel).name, "tests": [{"status": "unexpected" if estado == "failed" else "expected",
                                                    "results": [{"errors": [{"message": msg}] if estado == "failed" else []}]}]}
        outro = {"file": "outro.spec.ts", "tests": [{"status": "unexpected", "results": [{"errors": [{"message": ERRO}]}]}]}
        suites = [{"title": "outro.spec.ts", "file": "outro.spec.ts", "specs": [outro]}]
        if estado is not None:
            plano = [{"title": "d", "specs": [feito]}] if sp.get("plano") else [{"title": "d", "suites": [{"title": "e", "specs": [feito]}]}]
            suites.append({"title": Path(rel).name, "file": Path(rel).name, "suites": plano})
        return {"config": {"rootDir": str(raiz)}, "suites": suites}


@pytest.fixture
def mundo(tmp_path, monkeypatch):
    m = Mundo(tmp_path.resolve())
    for nome in ("GH_TOKEN", "GITHUB_TOKEN", "DATABASE_URL", "PYTHONPATH"):
        monkeypatch.setenv(nome, "segredo")
    for rel in ("surfaces/operator-kit/package.json", "surfaces/s/package.json"):
        m.escreve(rel, '{"name": "x"}')
    m.escreve("surfaces/s/nuxt.config.ts", "export default defineNuxtConfig({})")
    m.escreve("surfaces/s/playwright.config.ts", "export default defineConfig({ testDir: './tests/e2e' })")
    m.escreve("surfaces/s/tests/e2e/alpha/playwright.config.ts", 'export default defineConfig({ testDir: "./journeys" })')
    m.escreve("surfaces/s/tests/e2e/visual/playwright.visual.config.ts",
              "export default defineOperatorVisualConfig({ testDir: './shots', webServer: [{ command: 'x' }] })")
    for rel in (VT, VT2, PW, PWN, PWV, "surfaces/s/tests/irmao.test.ts", "surfaces/s/tests/e2e/irmao.spec.ts", PY,
                "outros/tests/pendente_z.test.ts", f"{SUP}/tests/pendente_z.txt", "t/test_irmao.py"):
        m.escreve(rel)
    for arq in (m.raiz / ".venv/bin/python", m.tmp / "sandbox-exec", m.node):
        arq.parent.mkdir(parents=True, exist_ok=True)
        arq.write_text("")
    m.navegador.mkdir(parents=True)

    def irmao(pendente, base, *a, **k):
        m.irmaos.append((pendente, base, k))
        return "t/test_irmao.py" if pendente.endswith(".py") else (
            "surfaces/s/tests/e2e/irmao.spec.ts" if pendente.endswith(".spec.ts") else "surfaces/s/tests/irmao.test.ts")

    def ambiente_py(copia):
        m.ambiente_py = True
        return m.raiz / ".venv/bin/python", copia.parent / "pendente.sb", {"PATH": "/usr/bin", "HOME": str(copia)}

    monkeypatch.setattr(revisor, "checkouts", lambda root=None: [m.raiz])
    monkeypatch.setattr(revisor, "SANDBOX", str(m.tmp / "sandbox-exec"))
    monkeypatch.setattr(revisor, "perfil_sandbox", lambda c, estado, root=None: "PERFIL-BASE\n")
    monkeypatch.setattr(revisor, "irmao_no_main", irmao)
    monkeypatch.setattr(revisor, "ambiente_da_medicao", ambiente_py)
    monkeypatch.setattr(revisor, "node_da_maquina", lambda: str(m.node), raising=False)
    monkeypatch.setattr(revisor, "leitura_do_node", lambda node: [LEIT], raising=False)
    monkeypatch.setattr(revisor, "navegador_do_playwright", lambda superficie: m.navegador, raising=False)
    return m


def linhas(resumo: str) -> list[str]:
    return resumo.split("; ")


# ── Os comandos e o ambiente ────────────────────────────────────────────────────────────────────────────────────


def test_vitest_comandos_ambiente_e_o_controle_relativo_a_superficie(mundo):
    m, sup, perfil = mundo, mundo.copia / SUP, str(mundo.copia.parent / "pendente-ts.sb")
    achados, resumo, crua = m.medir(VT)
    assert (achados, resumo) == ([], f"{VT}: prova sim, motivo failed, falha AssertionError") and "SAIDA-CRUA-vt" in crua[VT]
    assert not m.ambiente_py  # só `.test.ts` e `.spec.ts`: o ambiente do Python não se monta
    assert m.tipos() == ["npm", "vt-controle", "vt", "vt"]  # a segunda rodada do pendente é sob o ambiente da CI
    (npm, kw_npm), (ctl, kw_c), (run, kw), (_, kw_ci) = m.chamadas
    assert npm == ["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund", "--prefer-offline"]
    assert kw_npm["cwd"] == sup and kw_npm["env"] == revisor.ambiente_minimo(m.medicao)
    assert ctl == [revisor.SANDBOX, "-f", perfil, str(m.node), "node_modules/vitest/vitest.mjs", "list", "--filesOnly",
                   "tests/irmao.test.ts"] and kw_c["cwd"] == sup
    pendente_rel = VT.removeprefix(SUP + "/")
    assert run[:7] == [revisor.SANDBOX, "-f", perfil, str(m.node), "node_modules/vitest/vitest.mjs", "run", pendente_rel]
    assert run[7] == "--reporter=json" and run[8].startswith("--outputFile=") and len(run) == 9 and kw["cwd"] == sup
    assert kw["env"] == {**revisor.ambiente_minimo(m.medicao), "HOME": str(m.medicao), "SHOPMAN_PENDENTE": "1",
                         "OPENSSL_CONF": "/dev/null"}
    assert set(kw_ci["env"]) - set(kw["env"]) == set(revisor.CI)
    pendente, base, k = m.irmaos[0]
    assert (pendente, base) == (VT, "base") and str(k["ate"]).endswith(SUP)  # o irmão sai relativo à raiz; o controle o passa à superfície


def test_playwright_comandos_ambiente_e_a_config_de_testdir_mais_funda(mundo):
    m, sup, perfil = mundo, mundo.copia / SUP, str(mundo.copia.parent / "pendente-ts.sb")
    achados, resumo, _ = m.medir(PWN)
    assert (achados, resumo) == ([], f"{PWN}: prova sim, motivo failed, falha AssertionError")
    assert m.tipos() == ["npm", "pw-controle", "pw", "pw"]
    (_, _), (ctl, kw_c), (run, kw), (_, kw_ci) = m.chamadas
    cli = "node_modules/@playwright/test/cli.js"
    assert ctl == [revisor.SANDBOX, "-f", perfil, str(m.node), cli, "test", "--list", f"--config={CFG_ALPHA}",
                   "tests/e2e/irmao.spec.ts"] and kw_c["cwd"] == sup
    assert run == [revisor.SANDBOX, "-f", perfil, str(m.node), cli, "test", f"--config={CFG_ALPHA}",
                   PWN.removeprefix(SUP + "/"), "--reporter=json"] and kw["cwd"] == sup
    saida = kw["env"]["PLAYWRIGHT_JSON_OUTPUT_NAME"]
    assert Path(saida).parent == m.medicao and saida != kw_ci["env"]["PLAYWRIGHT_JSON_OUTPUT_NAME"]
    assert kw["env"] == {**revisor.ambiente_minimo(m.medicao), "HOME": str(m.medicao), "SHOPMAN_PENDENTE": "1",
                         "OPENSSL_CONF": "/dev/null", "PLAYWRIGHT_BROWSERS_PATH": str(m.navegador.parent),
                         "PLAYWRIGHT_JSON_OUTPUT_NAME": saida}  # a raiz que contém chromium_headless_shell-<rev>, não a pasta dele
    assert set(kw_ci["env"]) - set(kw["env"]) == set(revisor.CI)


def test_o_npm_ci_nao_leva_segredo_do_ambiente(mundo, monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "ghp_falso")
    mundo.medir(VT)
    assert mundo.de("npm"), "o npm ci não rodou"
    env = mundo.de("npm")[0][1]["env"]
    assert env == revisor.ambiente_minimo(mundo.medicao) and "GH_TOKEN" not in env and "ghp_falso" not in env.values()


def test_instalacao_uma_vez_por_superficie_e_o_controle_uma_vez_por_runner_e_config(mundo):
    mundo.medir(VT, VT2, PW, PWN)
    tipos = mundo.tipos()
    assert tipos.count("npm") == 1 and tipos.count("vt-controle") == 1 and tipos.count("pw-controle") == 2
    configs = sorted(c[c.index("--list") + 1] for c, _ in mundo.de("pw-controle"))
    assert configs == [f"--config={CFG_RAIZ}", f"--config={CFG_ALPHA}"]
    usadas = {a for c, _ in mundo.de("pw") for a in c if a.startswith("--config=")}
    assert usadas == {f"--config={CFG_ALPHA}", f"--config={CFG_RAIZ}"}


@pytest.mark.parametrize("config, kit", [("extends: ['../operator-kit'],", True), ('extends: ["../operator-kit"],', True),
                                         ("extends: [],", False), ("// extends: ['../operator-kit']\nextends: [],", False)])
def test_o_operator_kit_se_instala_antes_so_se_o_nuxt_config_o_estende(mundo, config, kit):
    mundo.escreve("surfaces/s/nuxt.config.ts", f"export default defineNuxtConfig({{\n{config}\n}})")
    mundo.medir(VT)
    npms = mundo.de("npm")
    assert [kw["cwd"] for _, kw in npms] == ([mundo.copia / "surfaces/operator-kit"] if kit else []) + [mundo.copia / SUP]
    assert mundo.tipos()[:len(npms)] == ["npm"] * len(npms)


def test_o_postinstall_roda_sob_o_perfil_logo_depois_do_npm_ci_com_o_path_do_projeto(mundo):
    m = mundo
    m.escreve("surfaces/s/nuxt.config.ts", "export default defineNuxtConfig({ extends: ['../operator-kit'] })")
    m.escreve("surfaces/operator-kit/package.json", json.dumps({"scripts": {"postinstall": "echo kit"}}))
    m.escreve("surfaces/s/package.json", json.dumps({"scripts": {"postinstall": "nuxt prepare"}}))
    m.medir(VT)
    assert m.tipos() == ["npm", "post", "npm", "post", "vt-controle", "vt", "vt"]
    assert m.de("vt") and len(m.de("post")) == 2, "faltam a rodada do Vitest ou os postinstall"
    perfil, rodada_env = str(m.copia.parent / "pendente-ts.sb"), m.de("vt")[0][1]["env"]
    for (cmd, kw), pasta, texto in zip(m.de("post"), ("surfaces/operator-kit", SUP), ("echo kit", "nuxt prepare"), strict=True):
        assert cmd == [revisor.SANDBOX, "-f", perfil, "/bin/sh", "-c", texto] and kw["cwd"] == m.copia / pasta
        caminho = kw["env"]["PATH"].split(":")
        assert set(caminho[:2]) == {str(m.copia / pasta / "node_modules/.bin"), str(m.node.parent)}
        assert {k: v for k, v in kw["env"].items() if k != "PATH"} == {k: v for k, v in rodada_env.items() if k != "PATH"}


@pytest.mark.parametrize("onde, rc", [("npm", 1), ("npm", "timeout"), ("post", 1), ("post", "timeout"), ("controle", 1)])
def test_instalacao_postinstall_ou_controle_que_falha_e_revisor_fora(mundo, onde, rc):
    mundo.escreve("surfaces/s/package.json", json.dumps({"scripts": {"postinstall": "nuxt prepare"}}))
    mundo.cfg[onde] = rc
    exige_indisponivel(lambda: mundo.medir(VT))
    assert "vt" not in mundo.tipos()


def test_vitest_que_sai_0_sem_listar_o_irmao_e_controle_falho(mundo):
    mundo.cfg["controle_out"] = "tests/outro.test.ts"
    exige_indisponivel(lambda: mundo.medir(VT))


def test_playwright_controle_que_sai_1_navegador_ou_node_ausentes_sao_revisor_fora(mundo, monkeypatch):
    mundo.cfg["controle"] = 1
    exige_indisponivel(lambda: mundo.medir(PW))
    mundo.cfg["controle"] = 0

    def sem(*a):
        raise revisor.Indisponivel("falta")

    monkeypatch.setattr(revisor, "navegador_do_playwright", sem)
    exige_indisponivel(lambda: mundo.medir(PW))
    monkeypatch.setattr(revisor, "node_da_maquina", lambda: sem())
    exige_indisponivel(lambda: mundo.medir(VT))


def test_o_perfil_do_pendente_ts_leva_a_leitura_do_node_e_no_playwright_a_do_navegador(mundo):
    mundo.medir(VT)
    texto = mundo.perfil()
    assert "PERFIL-BASE" in texto and LEIT in texto and texto.index("PERFIL-BASE") < texto.index(LEIT)
    mundo.medir(PW)
    assert str(mundo.navegador) in mundo.perfil() and LEIT in mundo.perfil()


# ── O que cada caso de saída vira ───────────────────────────────────────────────────────────────────────────────

CASOS = [  # (id, runner, caso, motivo, prova)
    ("falhou", "vt", caso(), "failed", True), ("falhou", "pw", caso(), "failed", True),
    ("passou", "vt", caso(rc=0, estado="passed"), "saida_0", False), ("passou", "pw", caso(rc=0, estado="passed"), "saida_0", False),
    ("json-sem-o-pendente", "vt", caso(estado=None), "nada_coletado", False),
    ("json-sem-o-pendente", "pw", caso(estado=None), "nada_coletado", False),
    ("entrada-sem-teste", "vt", caso(estado="vazio"), "nada_coletado", False),
    ("sem-json", "vt", caso(json=False), "outra", False), ("sem-json", "pw", caso(json=False), "outra", False),
    ("json-ilegivel", "vt", caso(json="lixo"), "outra", False), ("json-ilegivel", "pw", caso(json="lixo"), "outra", False),
    ("outra-saida", "vt", caso(rc=2), "outra", False), ("outra-saida", "pw", caso(rc=2), "outra", False),
    ("saida-1-sem-teste-falho", "vt", caso(estado="passed"), "outra", False),
    ("saida-1-sem-teste-falho", "pw", caso(estado="passed"), "outra", False),
    ("rede-ERR", "pw", caso(msg="page.goto: net::ERR_CONNECTION_REFUSED"), "outra", False),
    ("rede-ECONNREFUSED", "pw", caso(msg="connect ECONNREFUSED 127.0.0.1:3000"), "outra", False),
]


@pytest.mark.parametrize("runner, sp, motivo, prova", [c[1:] for c in CASOS], ids=[f"{c[0]}-{c[1]}" for c in CASOS])
def test_cada_caso_de_saida_tem_o_seu_motivo(mundo, runner, sp, motivo, prova):
    pendente = VT if runner == "vt" else PW
    mundo.cfg["caso"] = lambda rel, ci: sp
    achados, resumo, _ = mundo.medir(pendente)
    if prova:
        assert resumo == f"{pendente}: prova sim, motivo failed, falha AssertionError" and achados == []
    else:
        assert resumo.startswith(f"{pendente}: prova não, motivo {motivo}, falha ") and achados == [revisor.achado_medido(pendente, motivo)]


@pytest.mark.parametrize("runner", ["vt", "pw"])
def test_a_classe_da_falha_e_assercao_ou_outra(mundo, runner):
    pendente = VT if runner == "vt" else PW
    assert mundo.medir(pendente)[1] == f"{pendente}: prova sim, motivo failed, falha AssertionError"
    mundo.cfg["caso"] = lambda rel, ci: caso(msg=ERRO)
    assert mundo.medir(pendente)[1] == f"{pendente}: prova sim, motivo failed, falha outra"


@pytest.mark.parametrize("runner", ["vt", "pw"])
def test_estouro_do_limite_e_timeout_e_nao_derruba_a_medida_dos_outros(mundo, runner):
    a, b = (VT, VT2) if runner == "vt" else (PW, PWN)
    mundo.cfg["caso"] = lambda rel, ci: "timeout" if rel.endswith(Path(a).name) else caso()
    achados, resumo, _ = mundo.medir(a, b)
    assert linhas(resumo) == [f"{a}: prova não, motivo timeout, falha outra", f"{b}: prova sim, motivo failed, falha AssertionError"]
    assert achados == [revisor.achado_medido(a, "timeout")]


def test_o_navegador_que_nao_abriu_nao_prova_e_e_revisor_fora(mundo):
    mundo.cfg["caso"] = lambda rel, ci: caso(msg="browserType.launch: Executable doesn't exist at /x/chrome")
    exige_indisponivel(lambda: mundo.medir(PW))


def test_playwright_acha_a_spec_em_suites_de_suites_e_em_suites_rasas_pelo_rootdir(mundo):
    assert mundo.medir(PW)[1] == f"{PW}: prova sim, motivo failed, falha AssertionError"  # suites dentro de suites (`describe`)
    mundo.cfg["caso"] = lambda rel, ci: caso(plano=True)
    assert mundo.medir(PWN)[1] == f"{PWN}: prova sim, motivo failed, falha AssertionError"


def test_playwright_com_webserver_na_config_nao_roda_e_nem_instala(mundo):
    achados, resumo, _ = mundo.medir(PWV)
    assert resumo == f"{PWV}: prova não, motivo outra, falha outra" and achados == [revisor.achado_medido(PWV, "outra")]
    assert mundo.chamadas == []
    mundo.escreve("surfaces/s/tests/e2e/visual/playwright.visual.config.ts", "// webServer: antigo\nexport default defineConfig({ testDir: './shots' })")
    assert mundo.medir(PWV)[0] == [] and "npm" in mundo.tipos()  # `webServer` em linha de comentário não conta


@pytest.mark.parametrize("pendente", ["outros/tests/pendente_z.test.ts", f"{SUP}/tests/pendente_z.txt"])
def test_sem_package_json_ou_com_sufixo_desconhecido_e_prova_nao_motivo_outra(mundo, pendente):
    achados, resumo, _ = mundo.medir(pendente)
    assert resumo == f"{pendente}: prova não, motivo outra, falha outra" and achados == [revisor.achado_medido(pendente, "outra")]
    assert mundo.chamadas == []


def test_playwright_sem_config_de_testdir_que_contenha_o_pendente_e_outra(mundo):
    mundo.escreve(f"{SUP}/outro/pendente_o.spec.ts")
    assert mundo.medir(f"{SUP}/outro/pendente_o.spec.ts")[1].startswith(f"{SUP}/outro/pendente_o.spec.ts: prova não, motivo outra")
    assert mundo.chamadas == []


def test_o_pendente_ts_que_muda_sob_o_ambiente_da_ci_e_o_achado_sob_ci(mundo):
    mundo.cfg["caso"] = lambda rel, ci: caso(rc=0, estado="passed") if ci else caso()
    achados, resumo, _ = mundo.medir(VT)
    assert resumo == f"{VT}: prova sim, motivo failed, falha AssertionError"
    assert len(achados) == 1 and achados[0]["arquivo"] == VT and achados[0]["gravidade"] == "importante" and "CI" in achados[0]["cenario"]


def test_py_e_ts_na_mesma_chamada_o_py_segue_pelo_pytest_e_so_ele_monta_o_python(mundo):
    achados, resumo, _ = mundo.medir(PY, VT)
    primeira, segunda = linhas(resumo)
    assert primeira.startswith(f"{PY}: prova sim, motivo failed") and segunda.startswith(f"{VT}: prova sim, motivo failed")
    assert achados == [] and mundo.ambiente_py and {"py", "vt"} <= set(mundo.tipos())


# ── As funções novas, sem o dublê ───────────────────────────────────────────────────────────────────────────────


def test_node_da_maquina_e_o_node_do_path_ou_revisor_fora(tmp_path, monkeypatch):
    (tmp_path / "bin").mkdir()
    node = tmp_path / "bin" / "node"
    node.write_text("#!/bin/sh\n")
    node.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:/nada")
    existe("node_da_maquina")
    assert revisor.node_da_maquina() == str(node)
    monkeypatch.setenv("PATH", "/nada")
    exige_indisponivel(lambda: revisor.node_da_maquina())


def test_navegador_do_playwright_e_a_pasta_da_revisao_do_browsers_json(tmp_path, monkeypatch):
    sup = tmp_path / "sup"
    (sup / "node_modules/playwright-core").mkdir(parents=True)
    (sup / "node_modules/playwright-core/browsers.json").write_text(json.dumps({"browsers": [
        {"name": "chromium", "revision": "1111"}, {"name": "chromium-headless-shell", "revision": "1234"}]}))
    existe("navegador_do_playwright")
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "navegadores"))
    exige_indisponivel(lambda: revisor.navegador_do_playwright(sup))
    (pasta := tmp_path / "navegadores" / "chromium_headless_shell-1234").mkdir(parents=True)
    assert seguro(revisor.navegador_do_playwright, sup) == pasta
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH")
    monkeypatch.setenv("HOME", str(tmp_path / "casa"))
    (padrao := tmp_path / "casa/Library/Caches/ms-playwright/chromium_headless_shell-1234").mkdir(parents=True)
    assert seguro(revisor.navegador_do_playwright, sup) == padrao


def test_config_do_playwright_e_a_de_testdir_literal_mais_funda_que_contem_o_pendente(tmp_path):
    for rel, texto in {"playwright.config.ts": "defineConfig({ testDir: './tests/e2e' })",
                       "tests/e2e/alpha/playwright.config.ts": 'defineConfig({ testDir: "./journeys" })',
                       "playwright.dinamica.config.ts": "defineConfig({ testDir: dir })",
                       "node_modules/p/playwright.config.ts": "defineConfig({ testDir: './../../tests/e2e/alpha/journeys/fundo' })"}.items():
        (arq := tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        arq.write_text(texto)

    existe("config_do_playwright")

    def achar(rel):
        achou = seguro(revisor.config_do_playwright, tmp_path, rel)
        return achou and tuple(posixpath.normpath(p) for p in achou)

    assert achar("tests/e2e/pendente_a.spec.ts") == ("playwright.config.ts", "tests/e2e")
    assert achar("tests/e2e/alpha/journeys/pendente_b.spec.ts") == ("tests/e2e/alpha/playwright.config.ts", "tests/e2e/alpha/journeys")
    assert achar("tests/e2e/alpha/journeys/fundo/pendente_c.spec.ts") == ("tests/e2e/alpha/playwright.config.ts", "tests/e2e/alpha/journeys")
    assert achar("outro/pendente_d.spec.ts") is None


def test_irmao_no_main_acha_test_ts_e_spec_ts_sem_pendente_e_nao_sobe_acima_da_superficie(tmp_path):
    for rel in ("surfaces/outro.test.ts", "surfaces/s/tests/b.test.ts", "surfaces/s/tests/pages/pendente_a.test.ts",
                "surfaces/s/tests/e2e/z.test.ts", "surfaces/s/tests/e2e/q.spec.ts", "surfaces/s/tests/e2e/pendente_p.spec.ts",
                "surfaces/vazia/tests/pendente_v.test.ts"):
        (arq := tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        arq.write_text("")
    for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"]):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)
    assert "ate" in inspect.signature(revisor.irmao_no_main).parameters, "irmao_no_main não aceita `ate`"
    achar = lambda pendente, ate: seguro(revisor.irmao_no_main, pendente, "HEAD", root=tmp_path, ate=ate)  # noqa: E731
    assert achar("surfaces/s/tests/pages/pendente_a.test.ts", "surfaces/s") == "surfaces/s/tests/b.test.ts"
    assert achar("surfaces/s/tests/e2e/pendente_p.spec.ts", "surfaces/s") == "surfaces/s/tests/e2e/q.spec.ts"
    exige_indisponivel(lambda: achar("surfaces/vazia/tests/pendente_v.test.ts", "surfaces/vazia"))


# ── A T5 em TS: as provas 8 e 9 já passam hoje, por desenho ─────────────────────────────────────────────────────


@pytest.mark.parametrize("final", ["surfaces/s/tests/pages/a.test.ts", "surfaces/s/tests/e2e/b.spec.ts"])
def test_t5_aceita_o_par_pendente_em_ts_so_com_r100(final):
    pasta, _, nome = final.rpartition("/")
    assert caminho_pendente(final) == f"{pasta}/pendente_{nome}"
    frente = guard.Frente("DEV-2099-001", "frente", "ABERTA", ({"n": 2, "papel": "execucao", "modelo": "s", "pode_tocar": ["**"]},), (final,))
    assert guard.check_aceite(frente, frente.tarefas[0], {final: (("blob", None), (None, "blob"))}) == []  # git mv, R100
    ruim = guard.check_aceite(frente, frente.tarefas[0], {final: (("blob", None), (None, "outro"))})  # um byte mudou
    assert len(ruim) == 1 and ruim[0].startswith("T5")


# ── A suíte normal não coleta `pendente_*`: travas de texto sobre as configs (o contrato) ───────────────────────

CONSTANTE = re.compile(r"""^const pendente = process\.env\.SHOPMAN_PENDENTE \? \[\] : \[(["'])\*\*/pendente_\*\1\];?$""", re.M)
IMPORTA_DEFAULTS = re.compile(r"""import \{[^}]*\bconfigDefaults\b[^}]*\} from ["']vitest/config["']""")


def arquivos(padrao: str) -> list[Path]:
    achados = []
    for pasta, nomes, arqs in os.walk(ROOT / "surfaces"):
        nomes[:] = [n for n in nomes if n not in ("node_modules", ".nuxt", ".output")]
        achados += [Path(pasta) / a for a in arqs if re.fullmatch(padrao, a)]
    return sorted(achados)


def test_toda_superficie_com_vitest_tem_vitest_config():
    sem = [p.parent.name for p in (ROOT / "surfaces").glob("*/package.json")
           if "vitest" in {**json.loads(p.read_text()).get("dependencies", {}), **json.loads(p.read_text()).get("devDependencies", {})}
           and not (p.parent / "vitest.config.ts").is_file()]
    assert sem == []


@pytest.mark.parametrize("config", sorted((ROOT / "surfaces").glob("*/vitest.config.ts")), ids=lambda p: p.parent.name)
def test_vitest_exclui_o_pendente_em_cada_projeto_e_so_com_a_variavel_ele_volta(config):
    texto = config.read_text()
    assert len(CONSTANTE.findall(texto)) == 1, f"falta a constante `pendente` em {config.name}"
    pos = [m.start() for m in re.finditer(r"\binclude:\s*\[", texto)]
    assert len(re.findall(r"\.\.\.pendente\b", texto)) == max(len(pos), 1)
    for seg in [texto[a:b] for a, b in zip(pos, [*pos[1:], len(texto)][:len(pos)], strict=True)]:
        lista = re.search(r"\bexclude:\s*\[(.*?)\]", seg, re.S)
        assert lista and re.search(r"\.\.\.pendente,?\s*$", lista.group(1)), "cada include: tem o seu exclude: com ...pendente"
        if not re.search(r"""["']""", lista.group(1)):  # projeto sem `exclude`: não perde o padrão do Vitest
            assert " ".join(lista.group(1).split()) == "...configDefaults.exclude, ...pendente"
    assert "configDefaults" not in texto or IMPORTA_DEFAULTS.search(texto)
    assert not re.search(r"\bexclude:\s*\[\s*\.\.\.pendente", texto)


def test_status_nuxt_ganha_vitest_config_so_com_o_exclude_do_pendente():
    assert (ROOT / "surfaces/status-nuxt/vitest.config.ts").is_file(), "falta surfaces/status-nuxt/vitest.config.ts"
    texto = (ROOT / "surfaces/status-nuxt/vitest.config.ts").read_text()
    assert len(CONSTANTE.findall(texto)) == 1 and not re.search(r"\binclude:", texto) and len(re.findall(r"\.\.\.pendente\b", texto)) == 1
    assert "exclude: [...configDefaults.exclude, ...pendente]" in " ".join(texto.split()) and IMPORTA_DEFAULTS.search(texto)


@pytest.mark.parametrize("config", arquivos(r"playwright.*\.config\.ts"), ids=lambda p: f"{p.parent.name}/{p.name}")
def test_playwright_ignora_o_pendente_em_toda_config(config):
    texto = config.read_text()
    assert len(CONSTANTE.findall(texto)) == 1, f"falta a constante `pendente` em {config.name}"
    if config == ROOT / "surfaces/storefront-nuxt/playwright.config.ts":  # o que havia fica, e ganha `...pendente` no fim
        lista = re.search(r"\btestIgnore:\s*\[(.*?)\]", texto, re.S).group(1)
        assert re.findall(r"""["']([^"']+)["']""", lista) == ["alpha/**", "journeys/**"] and re.search(r"\.\.\.pendente,?\s*$", lista)
    else:
        assert len(re.findall(r"\btestIgnore:\s*pendente\b", texto)) >= max(len(re.findall(r"\bdefineOperatorVisualConfig\(", texto)), 1)


def test_o_helper_visual_aceita_testignore_e_o_poe_no_objeto_que_devolve():
    texto = (ROOT / "surfaces/operator-kit/visual/playwright.ts").read_text()
    funcao = texto.index("export function defineOperatorVisualConfig")
    assert re.search(r"\btestIgnore\??:", texto[:funcao]), "o helper não aceita testIgnore nas opções"
    assert "testIgnore: options.testIgnore" in texto[funcao:] and 'testMatch: "**/*.spec.ts"' in texto[funcao:]
