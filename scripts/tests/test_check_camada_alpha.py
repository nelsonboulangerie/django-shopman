"""PR que toca o seed diz o que acontece com o alpha (DEV-2026-1649)."""

from __future__ import annotations

import pytest

from scripts import check_camada

CAMADA = """## Camada
Camada: dado da casa, no seed e no banco vivo.
A base já resolve: o seed e a migração já têm a mesma lista.
Por que não é remendo: o dado muda onde ele nasce.
"""
SEED = "config/management/commands/seed.py"
TREE = ["shopman/backstage/migrations/0122_oleo_de_girassol_no_recheio.py", "packages/app2/migrations/0003_dois.py", "README.md"]


def _run(monkeypatch, body, files, created="2027-01-10T12:00:00Z"):
    """O check inteiro, com a API do GitHub trocada por respostas fixas.

    ``files`` são nomes, ou pares (antigo, novo) de arquivo renomeado, movido ou apagado.
    """

    def gh(args):
        path, query = args[-3], args[-1]
        if path.endswith("/files"):
            old = [file[0] for file in files if isinstance(file, tuple)] if "previous_filename" in query else []
            return "\n".join([*(file[1] if isinstance(file, tuple) else file for file in files), *old])
        return "abc123\n" if path.endswith("/pulls/7") else "\n".join(TREE)

    monkeypatch.setattr(check_camada, "_gh", gh)
    monkeypatch.setattr(check_camada, "_pr_from_gh", lambda number: {
        "number": number, "body": body, "title": "x", "author": "dev", "isDraft": False, "createdAt": created,
    })
    return check_camada.main(["--pr", "7", "--repo", "casa/loja"])


@pytest.mark.parametrize("line", [
    "",
    "Alpha: não muda,",
    "Alpha: não muda, <motivo>",
    "Alpha: muda, migração backstage.0199_nao_existe",
    "Alpha: muda, migração shop.0122_oleo_de_girassol_no_recheio",
    "Alpha: muda",
    "<!-- Alpha: não muda, só exemplo -->",
    "Alpha: não muda, nasce no banco novo\nAlpha: muda, migração backstage.0122_oleo_de_girassol_no_recheio",
])
def test_sem_dizer_do_alpha_o_pr_do_seed_reprova(monkeypatch, line):
    assert _run(monkeypatch, f"{line}\n{CAMADA}", [SEED]) == 1


@pytest.mark.parametrize("line", [
    "Alpha: muda, migração backstage.0122_oleo_de_girassol_no_recheio",
    "Alpha: muda, migração `backstage.0122_oleo_de_girassol_no_recheio`.",
    "Alpha: muda, migração app2.0003_dois",
    "Alpha: não muda, é dado de demonstração",
])
def test_com_uma_linha_certa_passa(monkeypatch, line):
    assert _run(monkeypatch, f"{line}\n{CAMADA}", [SEED]) == 0


@pytest.mark.parametrize("files", [
    [SEED],
    ["config/instances/nelson.json"],
    ["config/instances/nova/marca.yaml"],
    [(SEED, "config/management/commands/seed_nelson.py")],
    [(SEED, "docs/seed.md")],
    [("config/instances/nelson.json", "config/casas/nelson.json")],
    [("config/casas/nelson.json", "config/instances/nelson.json")],
])
def test_editar_criar_renomear_mover_e_apagar_pedem_a_linha_e_ela_vem_pronta(monkeypatch, capsys, files):
    """Editado, criado e apagado chegam da API do mesmo jeito: só o nome do arquivo."""
    assert _run(monkeypatch, CAMADA, files) == 1

    said = capsys.readouterr().out
    offered = [line.strip() for line in said.splitlines() if line.strip().startswith("Alpha:")]
    assert offered == ["Alpha: muda, migração backstage.0122_oleo_de_girassol_no_recheio", "Alpha: não muda, só comentário"]
    for line in offered:
        assert _run(monkeypatch, f"{line}\n{CAMADA}", files) == 0, "a linha oferecida passa como está"


def test_quem_nao_toca_o_seed_nao_precisa_dizer(monkeypatch):
    for path in ("shopman/shop/tests/test_seed.py", "config/instances/README.md", "config/management/commands/seed_extra.py"):
        assert _run(monkeypatch, CAMADA, [path, "shopman/shop/apps.py"]) == 0, path
    assert _run(monkeypatch, CAMADA, [SEED], created="2026-12-20T12:00:00Z") == 0
