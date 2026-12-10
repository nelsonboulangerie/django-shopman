"""#4883: o apt precisa de índice fresco antes das dependências do Playwright, por um caminho só."""

from __future__ import annotations

from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
EXERCISES = (
    "scripts/install_playwright_browsers.mjs",
    ".github/workflows/surfaces-gate.yml",
    ".github/workflows/journeys-nightly.yml",
)


def test_nenhum_workflow_chama_o_install_with_deps_direto():
    for nome in ("surfaces-gate.yml", "journeys-nightly.yml"):
        texto = (RAIZ / ".github" / "workflows" / nome).read_text(encoding="utf-8")
        direto = [
            linha
            for linha in texto.splitlines()
            if "playwright install" in linha and "--with-deps" in linha and not linha.lstrip().startswith("#")
        ]
        assert not direto, f"{nome} instala com --with-deps sem passar pelo script: {direto}"
        assert "install_playwright_browsers.mjs chromium --with-deps" in texto


def test_o_script_atualiza_o_indice_do_apt_antes_das_dependencias():
    fonte = (RAIZ / "scripts" / "install_playwright_browsers.mjs").read_text(encoding="utf-8")
    corpo = fonte.split("async function installSystemDeps()", 1)[1].split("async function installBrowsers", 1)[0]
    assert "refreshAptIndex(attempt)" in corpo
    assert corpo.index("refreshAptIndex(attempt)") < corpo.index('"install-deps"')
    assert '["apt-get", "update"]' in fonte
