"""Gate de versões das superfícies — as quatro regras que não são óbvias.

O guard responde "todos os apps de `surfaces/` estão na mesma versão?", e três
decisões dentro dele já nasceram erradas uma vez. Estes testes existem para que
elas não voltem:

1. **A referência é a versão mais ALTA, nunca a mais comum.** A primeira versão
   do guard elegia a maioria, e contra a medição de 19/09/2026 isso mandava
   REBAIXAR `@nuxt/eslint` (1.17.0 em dois apps, 1.16.0 em sete) e `@nuxt/icon`
   (2.5.1 contra 2.2.2 em cinco) — alinhado e velho, o oposto da decisão do dono.
2. **O lock conta tanto quanto a faixa.** `@nuxt/test-utils` tinha `^4.0.3`
   declarado nos dez apps — faixa idêntica, zero alarme — e três versões
   travadas diferentes. Quem instala no CI e no deploy é o `npm ci`, que lê o
   lock.
3. **Exceção autoriza divergir, não ficar para trás.** Senão ela vira
   esconderijo para a deriva que deveria conter.
4. **Exceção sem motivo escrito o script recusa.** É o que separa decisão de
   descuido com permissão.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.varredura

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "check_surface_versions.py"


def build_surface(
    root: Path,
    name: str,
    declared: dict[str, str],
    locked: dict[str, str] | None = None,
) -> None:
    """Cria um `surfaces/<name>/` de mentira, com manifesto e lock."""
    app = root / "surfaces" / name
    app.mkdir(parents=True, exist_ok=True)
    (app / "package.json").write_text(
        json.dumps({"name": name, "dependencies": declared}, indent=2) + "\n"
    )
    if locked is not None:
        packages = {"": {"dependencies": declared}}
        for package, version in locked.items():
            packages[f"node_modules/{package}"] = {"version": version}
        (app / "package-lock.json").write_text(
            json.dumps({"name": name, "lockfileVersion": 3, "packages": packages})
        )


def run_gate(root: Path) -> subprocess.CompletedProcess:
    """Roda o guard contra a árvore de mentira, sem tocar o repositório."""
    stub = root / "scripts" / "check_surface_versions.py"
    stub.parent.mkdir(parents=True, exist_ok=True)
    stub.write_text(SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(stub), "--json"],
        capture_output=True,
        text=True,
        check=False,
    )


def findings_of(result: subprocess.CompletedProcess) -> list[dict]:
    return json.loads(result.stdout)["findings"]


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path / "repo"


def test_acordo_completo_passa(root: Path) -> None:
    """Faixa e lock iguais nos dois apps: nada a reportar."""
    build_surface(root, "a-nuxt", {"vue": "^3.5.42"}, {"vue": "3.5.42"})
    build_surface(root, "b-nuxt", {"vue": "^3.5.42"}, {"vue": "3.5.42"})

    result = run_gate(root)

    assert result.returncode == 0, result.stdout + result.stderr
    assert findings_of(result) == []


def test_a_referencia_e_a_mais_alta_e_nao_a_maioria(root: Path) -> None:
    """Sete apps velhos não rebaixam os dois novos.

    Este é o caso do `@nuxt/eslint` medido em 19/09/2026. Por maioria, o guard
    mandaria os dois apps de 1.17.0 voltarem para 1.16.0.
    """
    for name in "abcdefg":
        build_surface(
            root, f"{name}-nuxt", {"@nuxt/eslint": "^1.16.0"}, {"@nuxt/eslint": "1.16.0"}
        )
    for name in "hi":
        build_surface(
            root, f"{name}-nuxt", {"@nuxt/eslint": "^1.17.0"}, {"@nuxt/eslint": "1.17.0"}
        )

    findings = findings_of(run_gate(root))

    assert {f["expected"] for f in findings} == {"^1.17.0", "1.17.0"}
    atrasados = {f["app"] for f in findings}
    assert atrasados == {f"{n}-nuxt" for n in "abcdefg"}
    assert "h-nuxt" not in atrasados and "i-nuxt" not in atrasados


def test_faixa_identica_com_lock_divergente_reprova(root: Path) -> None:
    """O defeito que um gate só-de-faixa deixaria passar inteiro."""
    build_surface(
        root, "a-nuxt", {"@nuxt/test-utils": "^4.0.3"}, {"@nuxt/test-utils": "4.0.3"}
    )
    build_surface(
        root, "b-nuxt", {"@nuxt/test-utils": "^4.0.3"}, {"@nuxt/test-utils": "4.1.0"}
    )

    findings = findings_of(run_gate(root))

    assert [f["dimension"] for f in findings] == ["lock"]
    assert findings[0]["app"] == "a-nuxt"
    assert findings[0]["found"] == "4.0.3"
    assert findings[0]["expected"] == "4.1.0"


def test_lock_identico_com_faixa_divergente_reprova(root: Path) -> None:
    """O inverso: faixa larga demais é permissão para divergir amanhã.

    É o caso do `vitest` do `purchase-nuxt` — `^4.0.14` contra `^4.1.11`, com o
    lock coincidindo em 4.1.11 só porque a última resolução subiu junto.
    """
    build_surface(root, "a-nuxt", {"vitest": "^4.0.14"}, {"vitest": "4.1.11"})
    build_surface(root, "b-nuxt", {"vitest": "^4.1.11"}, {"vitest": "4.1.11"})

    findings = findings_of(run_gate(root))

    assert [f["dimension"] for f in findings] == ["faixa"]
    assert findings[0]["found"] == "^4.0.14"
    assert findings[0]["expected"] == "^4.1.11"


def test_ordem_e_numerica_e_nao_textual(root: Path) -> None:
    """`^1.2.9` não pode ganhar de `^1.2.11` por comparação de string."""
    build_surface(root, "a-nuxt", {"pkg": "^1.2.9"}, {"pkg": "1.2.9"})
    build_surface(root, "b-nuxt", {"pkg": "^1.2.11"}, {"pkg": "1.2.11"})

    findings = findings_of(run_gate(root))

    assert {f["expected"] for f in findings} == {"^1.2.11", "1.2.11"}
    assert {f["app"] for f in findings} == {"a-nuxt"}


def test_pacote_de_um_app_so_nao_e_compartilhado(root: Path) -> None:
    """Dependência exclusiva de um app não tem com quem concordar."""
    build_surface(root, "a-nuxt", {"vue": "^3.5.42", "so-meu": "^1.0.0"}, {"vue": "3.5.42", "so-meu": "1.0.0"})
    build_surface(root, "b-nuxt", {"vue": "^3.5.42"}, {"vue": "3.5.42"})

    result = run_gate(root)

    assert result.returncode == 0
    assert findings_of(result) == []


def test_app_sem_dependencia_nao_entra_na_conta(root: Path) -> None:
    """App sem dependência declarada não tem com quem concordar."""
    build_surface(root, "a-nuxt", {"vue": "^3.5.42"}, {"vue": "3.5.42"})
    build_surface(root, "b-nuxt", {"vue": "^3.5.42"}, {"vue": "3.5.42"})
    build_surface(root, "app-sem-deps", {})

    result = run_gate(root)

    assert result.returncode == 0
    assert findings_of(result) == []


def test_excecao_declarada_silencia_o_app_excetuado(root: Path) -> None:
    """O pino exato do kit não é reportado — e não dita a faixa dos irmãos."""
    build_surface(
        root, "a-nuxt", {"@iconify-json/lucide": "^1.2.132"}, {"@iconify-json/lucide": "1.2.132"}
    )
    build_surface(
        root, "b-nuxt", {"@iconify-json/lucide": "^1.2.132"}, {"@iconify-json/lucide": "1.2.132"}
    )
    build_surface(
        root, "operator-kit", {"@iconify-json/lucide": "1.2.133"}, {"@iconify-json/lucide": "1.2.133"}
    )

    result = run_gate(root)

    assert result.returncode == 0, result.stdout
    assert findings_of(result) == []


def test_excecao_nao_autoriza_ficar_para_tras(root: Path) -> None:
    """Exceção não é esconderijo: o kit atrás dos irmãos volta a ser reportado."""
    build_surface(
        root, "a-nuxt", {"@iconify-json/lucide": "^1.2.140"}, {"@iconify-json/lucide": "1.2.140"}
    )
    build_surface(
        root, "b-nuxt", {"@iconify-json/lucide": "^1.2.140"}, {"@iconify-json/lucide": "1.2.140"}
    )
    build_surface(
        root, "operator-kit", {"@iconify-json/lucide": "1.2.133"}, {"@iconify-json/lucide": "1.2.133"}
    )

    result = run_gate(root)

    assert result.returncode == 1
    findings = findings_of(result)
    assert {f["app"] for f in findings} == {"operator-kit"}
    assert all(f["lagging_exception"] for f in findings)


def test_excecao_sem_motivo_o_script_recusa(root: Path, tmp_path: Path) -> None:
    """Exceção muda é a próxima deriva com crachá."""
    build_surface(root, "a-nuxt", {"vue": "^3.5.42"}, {"vue": "3.5.42"})
    build_surface(root, "b-nuxt", {"vue": "^3.5.42"}, {"vue": "3.5.42"})

    stub = root / "scripts" / "check_surface_versions.py"
    stub.parent.mkdir(parents=True, exist_ok=True)
    source = SCRIPT.read_text(encoding="utf-8")
    marker = 'EXCEPTIONS: dict[tuple[str, str], str] = {'
    assert marker in source
    stub.write_text(
        source.replace(marker, marker + '\n    ("a-nuxt", "vue"): "",'),
        encoding="utf-8",
    )

    result = subprocess.run(
        [sys.executable, str(stub)], capture_output=True, text=True, check=False
    )

    assert result.returncode == 2
    assert "sem motivo escrito" in result.stderr


def test_toda_excecao_do_repositorio_tem_motivo() -> None:
    """A trava valendo para o arquivo de verdade, não só para o de mentira."""
    spec = importlib.util.spec_from_file_location("check_surface_versions", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # o `if __name__ == "__main__"` segura o main()
    exceptions = module.EXCEPTIONS

    assert exceptions, "sem exceção declarada não há o que conferir aqui"
    for key, reason in exceptions.items():
        assert reason.strip(), f"EXCEPTIONS[{key!r}] está sem motivo"
        assert len(reason) > 40, f"EXCEPTIONS[{key!r}]: motivo curto demais para valer"


def _stub_with_quarantine(root: Path, entry: str) -> Path:
    stub = root / "scripts" / "check_surface_versions.py"
    stub.parent.mkdir(parents=True, exist_ok=True)
    source = SCRIPT.read_text(encoding="utf-8")
    marker = "QUARANTINE: dict[tuple[str, str], str] = {"
    assert marker in source
    stub.write_text(source.replace(marker, marker + "\n    " + entry), encoding="utf-8")
    return stub


def test_quarentena_com_issue_deixa_o_app_atras(root: Path) -> None:
    """Subida que reprova um app só: os irmãos sobem e ele espera, com issue."""
    build_surface(root, "a-nuxt", {"vue-router": "^5.5.3"}, {"vue-router": "5.5.3"})
    build_surface(root, "b-nuxt", {"vue-router": "^5.5.1"}, {"vue-router": "5.5.1"})
    stub = _stub_with_quarantine(root, '("b-nuxt", "vue-router"): "#1: WebKit reprova",')

    result = subprocess.run(
        [sys.executable, str(stub), "--json"], capture_output=True, text=True, check=False
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert findings_of(result) == []


def test_quarentena_sem_issue_o_script_recusa(root: Path) -> None:
    """Atrás sem issue aberta é deriva sem prazo."""
    build_surface(root, "a-nuxt", {"vue": "^3.5.42"}, {"vue": "3.5.42"})
    build_surface(root, "b-nuxt", {"vue": "^3.5.42"}, {"vue": "3.5.42"})
    stub = _stub_with_quarantine(root, '("b-nuxt", "vue"): "um dia a gente vê",')

    result = subprocess.run(
        [sys.executable, str(stub)], capture_output=True, text=True, check=False
    )

    assert result.returncode == 2
    assert "sem o #issue" in result.stderr


# glob, terser e node-forge são transitivos: a trava acima não os vê. Piso, não igualdade,
# para o Dependabot subir depois sem quebrar (DEV-2026-214, #3900; DEV-2026-1588, 1994).
APPS_COM_LOCK = tuple(sorted(lock.parent.name for lock in (REPO_ROOT / "surfaces").glob("*/package-lock.json")))
PISOS = {
    "glob": ((14, 0, 9), APPS_COM_LOCK),
    "terser": ((5, 51, 4), APPS_COM_LOCK),
    "node-forge": ((1, 5, 0), APPS_COM_LOCK),
}


def chave_semver(version: str) -> tuple:
    """Chave de ordem do semver: pré-lançamento vem antes do release (1.4.5-beta.1 < 1.4.5).

    Metadado de build (`+...`) não conta. Identificador numérico ordena antes do textual.
    """
    core, _, pre = version.split("+")[0].partition("-")
    numbers = tuple(int(part) for part in core.split("."))
    idents = tuple((0, int(i), "") if i.isdigit() else (1, 0, i) for i in pre.split(".")) if pre else ()
    return numbers, 0 if pre else 1, idents


def abaixo_do_piso(root: Path) -> list[str]:
    """Toda cópia travada conta, inclusive a aninhada (`node_modules/x/node_modules/terser`)."""
    abaixo = []
    for package, (floor, apps) in PISOS.items():
        for app in apps:
            lock = json.loads((root / "surfaces" / app / "package-lock.json").read_text(encoding="utf-8"))
            for path, entry in lock["packages"].items():
                if not f"/{path}".endswith(f"/node_modules/{package}"):
                    continue
                version = entry["version"]
                if chave_semver(version) < chave_semver(".".join(map(str, floor))):
                    abaixo.append(f"{app}: {package} {version} abaixo do piso {'.'.join(map(str, floor))}")
    return abaixo


def test_glob_terser_e_node_forge_nao_voltam_abaixo_do_piso() -> None:
    assert abaixo_do_piso(REPO_ROOT) == []


def test_piso_aceita_subida_e_recusa_descida(tmp_path: Path) -> None:
    apps = {app for _, (_, of) in PISOS.items() for app in of}

    def locks(terser_pos: str) -> None:
        for app in apps:
            terser = terser_pos if app == "pos-nuxt" else "5.51.5"
            packages = {"node_modules/terser": {"version": terser}, "node_modules/node-forge": {"version": "1.5.10"}}
            (tmp_path / "surfaces" / app).mkdir(parents=True, exist_ok=True)
            (tmp_path / "surfaces" / app / "package-lock.json").write_text(json.dumps({"packages": packages}))

    locks("5.51.5")
    assert abaixo_do_piso(tmp_path) == []  # subida do Dependabot; 1.5.10 não se compara como texto
    locks("5.51.3")
    [linha] = abaixo_do_piso(tmp_path)
    assert "pos-nuxt" in linha and "terser" in linha and "5.51.3" in linha

    locks("5.51.5")
    aninhada = {"node_modules/@rollup/plugin-terser/node_modules/terser": {"version": "5.51.2"}}
    (tmp_path / "surfaces" / "pos-nuxt" / "package-lock.json").write_text(json.dumps({"packages": aninhada}))
    [linha] = abaixo_do_piso(tmp_path)
    assert "pos-nuxt" in linha and "5.51.2" in linha


def test_producao_fora_da_quarentena() -> None:
    """#3920 resolvida (DEV-2026-214): a Produção sobe com os irmãos."""
    spec = importlib.util.spec_from_file_location("check_surface_versions", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert not [key for key in module.QUARANTINE if "production-nuxt" in key]
    assert "_QUARANTINE_3920" not in SCRIPT.read_text(encoding="utf-8")


def test_operator_router_lint_segue_o_padrao_das_superficies() -> None:
    """#2369: o roteador tem ESLint, com as mesmas devDependencies de lint da layer."""
    router = REPO_ROOT / "surfaces" / "operator-router"
    assert (router / "eslint.config.mjs").is_file(), "o operator-router não tem eslint.config.mjs"
    config = (router / "eslint.config.mjs").read_text(encoding="utf-8")
    assert 'from "@eslint/js"' in config
    assert "js.configs.recommended" in config
    assert 'from "eslint-config-prettier"' in config
    assert "globals.node" in config
    node = shutil.which("node")
    if node:  # a CI do trilho rápido tem Node; sem ele, o lint de verdade fica com o revisor/fila
        sintaxe = subprocess.run([node, "--check", str(router / "eslint.config.mjs")], capture_output=True, text=True)
        assert sintaxe.returncode == 0, sintaxe.stderr
        if (router / "node_modules").is_dir():
            carrega = subprocess.run(
                [node, "--input-type=module", "-e", "await import('./eslint.config.mjs')"],
                cwd=router, capture_output=True, text=True)
            assert carrega.returncode == 0, carrega.stderr

    package = json.loads((router / "package.json").read_text(encoding="utf-8"))
    assert package["scripts"]["lint"] == "eslint ."
    assert not {"dependencies", "optionalDependencies", "peerDependencies"} & set(package), (
        "o roteador é zero dependência de runtime (ADR-030)")
    layer_dir = REPO_ROOT / "surfaces" / "operator-kit"
    layer = json.loads((layer_dir / "package.json").read_text(encoding="utf-8"))
    router_lock = json.loads((router / "package-lock.json").read_text(encoding="utf-8"))["packages"]
    layer_lock = json.loads((layer_dir / "package-lock.json").read_text(encoding="utf-8"))["packages"]
    for pacote in ("eslint", "eslint-config-prettier", "@eslint/js", "globals"):
        assert package["devDependencies"][pacote] == layer["devDependencies"][pacote], pacote
        assert (router_lock[f"node_modules/{pacote}"]["version"]
                == layer_lock[f"node_modules/{pacote}"]["version"]), pacote

    makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    alvo = makefile.split("\nsurfaces-lint:", 1)[1].split("\n\n", 1)[0]
    laco = next((linha for linha in alvo.splitlines() if linha.lstrip().startswith("@for app in")), "")
    assert "@for app in $(SURFACES) operator-kit operator-router; do" in laco, (
        "make surfaces-lint não enumera o lint do roteador no laço")
