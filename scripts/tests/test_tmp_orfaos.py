"""Aceite da DEV-2026-1010: pasta temporária órfã do revisor e da esteira sai; o resto do TMPDIR fica.

Processo morto não chega ao `finally`: `shopman-revisor-*` e `esteira-*` sobram no TMPDIR. A régua única é
`scripts/tmp_orfaos.py` (prefixo próprio, mais de 12 h, nunca link); o revisor e a esteira a chamam ao começar e o
`make limpeza` lista e remove pelo mesmo critério. Todo teste usa `tmp_path` como pasta-mãe: o TMPDIR real não é tocado.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from scripts import limpeza

try:
    from scripts import tmp_orfaos
except ImportError:  # o aceite cai por asserção (não por erro de coleta) enquanto a régua não existe
    tmp_orfaos = None

AGORA = time.time()
HORA = 3600


def _a_regua_existe():
    assert tmp_orfaos is not None, "scripts/tmp_orfaos.py não existe"
    assert "tmp_orfaos" in open(limpeza.__file__, encoding="utf-8").read(), "o make limpeza não usa a régua"


def _pasta(base: Path, nome: str, idade_h: float) -> Path:
    p = base / nome
    (p / "copia").mkdir(parents=True)
    (p / "copia" / "arq.txt").write_text("x" * 100)
    t = AGORA - idade_h * HORA
    os.utime(p, (t, t))
    return p


def test_pasta_antiga_com_prefixo_sai_a_recente_e_a_de_outro_prefixo_ficam(tmp_path):
    _a_regua_existe()
    velha = _pasta(tmp_path, "shopman-revisor-abc", 13)
    velha_main = _pasta(tmp_path, "shopman-revisor-main-abc", 30)
    velha_esteira = _pasta(tmp_path, "esteira-xyz", 13)
    recente = _pasta(tmp_path, "shopman-revisor-novo", 1)
    recente_esteira = _pasta(tmp_path, "esteira-novo", 11)
    outra = _pasta(tmp_path, "pytest-of-fulano", 500)
    arquivo = tmp_path / "esteira-arquivo.log"
    arquivo.write_text("log")
    os.utime(arquivo, (AGORA - 99 * HORA,) * 2)

    saiu = tmp_orfaos.varrer(base=tmp_path, agora=AGORA, vivos=lambda: [])

    assert sorted(saiu) == sorted([velha, velha_main, velha_esteira])
    assert not velha.exists() and not velha_main.exists() and not velha_esteira.exists()
    assert recente.exists() and recente_esteira.exists() and outra.exists() and arquivo.exists()


def test_cada_script_varre_so_o_prefixo_dele(tmp_path):
    _a_regua_existe()
    revisor = _pasta(tmp_path, "shopman-revisor-a", 20)
    esteira = _pasta(tmp_path, "esteira-a", 20)
    tmp_orfaos.varrer(("esteira-",), tmp_path, AGORA, vivos=lambda: [])
    assert revisor.exists() and not esteira.exists()


def test_link_simbolico_nunca_e_seguido(tmp_path):
    _a_regua_existe()
    alvo = _pasta(tmp_path, "importante", 500)
    link = tmp_path / "esteira-link"
    link.symlink_to(alvo, target_is_directory=True)
    os.utime(link, (AGORA - 99 * HORA,) * 2, follow_symlinks=False)
    assert tmp_orfaos.varrer(base=tmp_path, agora=AGORA, vivos=lambda: []) == []
    assert link.is_symlink() and (alvo / "copia" / "arq.txt").exists()


def test_base_que_nao_existe_nao_quebra(tmp_path):
    _a_regua_existe()
    assert tmp_orfaos.varrer(base=tmp_path / "nada", agora=AGORA) == []


def test_make_limpeza_lista_no_ensaio_e_remove_de_verdade(tmp_path):
    _a_regua_existe()
    repo = tmp_path / "repo"
    repo.mkdir()
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    velha = _pasta(tmp, "esteira-morta", 13)
    recente = _pasta(tmp, "esteira-viva", 2)
    outra = _pasta(tmp, "outra-coisa", 500)
    ctx = limpeza.Contexto(casa=tmp_path / "casa", repo=repo, agora=AGORA, tmp=tmp_path / "claude", tmpdir=tmp,
                           gh=lambda *_: [], cwds=lambda: [], git=lambda *_: "")

    saida: list[str] = []
    limpeza.rodar(ctx, ensaio=True, saida=saida.append)
    assert any(str(velha) in s and s.startswith("sairia") for s in saida)
    assert not any(str(recente) in s or str(outra) in s for s in saida)
    assert velha.exists()

    limpeza.rodar(ctx, ensaio=False, saida=saida.append)
    assert not velha.exists()
    assert recente.exists() and outra.exists()


def test_limpeza_sem_tmpdir_nao_procura_orfa(tmp_path):
    _a_regua_existe()
    ctx = limpeza.Contexto(casa=tmp_path, repo=tmp_path, agora=AGORA)
    assert limpeza.alvos_orfaos(ctx) == []


def test_pasta_de_processo_vivo_fica_mesmo_com_mais_de_12h(tmp_path):
    _a_regua_existe()
    pasta = _pasta(tmp_path, "shopman-revisor-vivo", 13)
    processo = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], cwd=pasta)
    try:
        assert tmp_orfaos.varrer(base=tmp_path, agora=AGORA) == []
        assert pasta.exists(), "varredura apagou a pasta usada por processo vivo"
    finally:
        processo.terminate()
        processo.wait()


def test_lsof_mudo_na_duvida_fica(tmp_path):
    _a_regua_existe()
    pasta = _pasta(tmp_path, "esteira-duvida", 20)
    assert tmp_orfaos.varrer(base=tmp_path, agora=AGORA, vivos=lambda: None) == []
    assert pasta.exists()


def test_base_por_link_simbolico_casa_com_o_caminho_real_do_lsof(tmp_path):
    _a_regua_existe()
    real = tmp_path / "real"
    real.mkdir()
    pasta = _pasta(real, "shopman-revisor-vivo", 13)
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    # o `lsof` fala o caminho real; quem varre chega pelo link (TMPDIR do macOS)
    saiu = tmp_orfaos.varrer(base=link, agora=AGORA, vivos=lambda: [str(pasta.resolve() / "copia")])
    assert saiu == [] and pasta.exists()
