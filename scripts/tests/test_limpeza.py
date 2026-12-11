"""Aceite da limpeza segura do disco (DEV-2026-169): cada invariante com diretórios falsos."""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

from scripts import limpeza
from scripts.limpeza import Contexto

AGORA = time.time()
DIA = 24 * 3600


def BASE(tmp_path: Path) -> Path:  # noqa: N802
    return tmp_path / "repo/.claude/worktrees"


def _arq(p: Path, idade_h: float = 100, conteudo: str = "x" * 100) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(conteudo)
    t = AGORA - idade_h * 3600
    os.utime(p, (t, t))
    return p


def _envelhecer(raiz: Path, horas: float = 100):
    t = AGORA - horas * 3600
    for d, dirs, files in os.walk(raiz):
        for n in dirs + files:
            os.utime(Path(d, n), (t, t), follow_symlinks=False)
    os.utime(raiz, (t, t))


def _ctx(tmp_path: Path, estados=("MERGED",), limpa=True, fora=False, cwds=(), wts=None) -> Contexto:
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    wts = wts if wts is not None else ["principal", "wt"]

    def git(args, cwd):
        if args[:2] == ["worktree", "list"]:
            return "".join(f"worktree {BASE(tmp_path) / n}\nbranch refs/heads/{n}\n\n" for n in wts)
        if args[0] == "status":
            return "" if limpa else " M a.py\n"
        if args[0] == "log":
            return "abc commit\n" if fora else ""
        return ""

    return Contexto(casa=tmp_path / "casa", repo=repo, agora=AGORA, tmp=tmp_path / "tmp",
                    gh=lambda _r, _b: list(estados), cwds=lambda: list(cwds), git=git)


def _wt(tmp_path: Path, horas=100) -> Path:
    wt = BASE(tmp_path) / "wt"
    _arq(wt / "surfaces/kds/node_modules/pkg/index.js", horas)
    _arq(wt / "surfaces/kds/.nuxt/x.js", horas)
    _arq(wt / "app/__pycache__/m.pyc", horas)
    _arq(wt / "app/codigo.py", horas)
    _arq(wt / ".env", horas)
    _envelhecer(wt, horas)
    return wt


def _alvos(ctx):
    puladas: list[str] = []
    return limpeza.alvos_worktrees(ctx, puladas), puladas


def test_worktree_liberavel_so_sai_o_regeneravel(tmp_path):
    wt = _wt(tmp_path)
    alvos, _ = _alvos(_ctx(tmp_path))
    nomes = sorted(Path(a.caminho).name for a in alvos)
    assert nomes == [".nuxt", "__pycache__", "node_modules"]
    assert (wt / "app/codigo.py").exists() and (wt / ".env").exists()


def test_o_checkout_principal_nunca_entra(tmp_path):
    principal = BASE(tmp_path) / "principal"  # o caminho que o stub de _ctx devolve primeiro
    _arq(principal / "node_modules/a.js")
    _arq(principal / ".venv/b.py")
    _envelhecer(principal)
    assert (principal / "node_modules").is_dir()
    alvos, _ = _alvos(_ctx(tmp_path))
    assert alvos == []


def test_worktree_fica_se_falha_uma_das_tres_condicoes(tmp_path):
    _wt(tmp_path)
    for kw in ({"limpa": False}, {"fora": True}, {"estados": ("OPEN",)},
               {"estados": ()}, {"estados": ("MERGED", "OPEN")}):
        alvos, puladas = _alvos(_ctx(tmp_path, **kw))
        assert alvos == [] and len(puladas) == 1, kw


def test_worktree_com_sessao_viva_ou_modificada_ha_menos_de_24h_fica(tmp_path):
    wt = _wt(tmp_path)
    alvos, puladas = _alvos(_ctx(tmp_path, cwds=[str(wt / "surfaces")]))
    assert alvos == [] and "sessão viva" in puladas[0]
    _arq(wt / "app/novo.py", idade_h=2)
    alvos, puladas = _alvos(_ctx(tmp_path))
    assert alvos == [] and "24 h" in puladas[0]


def test_head_solta_e_a_worktree_da_propria_rodada_ficam(tmp_path):
    wt = _wt(tmp_path)
    ctx = _ctx(tmp_path)
    assert limpeza.worktree_liberavel(ctx, wt, None) == "HEAD solta"
    ctx.protegida = wt
    assert limpeza.worktree_liberavel(ctx, wt, "wt")


def test_gh_ilegivel_na_duvida_fica(tmp_path):
    _wt(tmp_path)
    ctx = _ctx(tmp_path)
    ctx.gh = lambda _r, _b: None
    alvos, _ = _alvos(ctx)
    assert alvos == []


def test_link_simbolico_nao_e_seguido_nem_o_alvo_do_link_apagado(tmp_path):
    wt = _wt(tmp_path)
    fora = tmp_path / "trabalho"
    _arq(fora / "precioso.txt")
    (wt / "surfaces/kds/node_modules/atalho").symlink_to(fora)
    (wt / "link_nm").symlink_to(fora)  # ate um link com nome permitido
    os.symlink(fora, wt / "node_modules", target_is_directory=True)
    _envelhecer(wt)
    ctx = _ctx(tmp_path)
    alvos, _ = _alvos(ctx)
    assert all(not os.path.islink(a.caminho) for a in alvos)
    for a in alvos:
        limpeza.apagar(ctx, a)
    assert (fora / "precioso.txt").exists()
    assert not (wt / "surfaces/kds/node_modules").exists()


def test_tmp_so_subpasta_com_mais_de_7_dias(tmp_path):
    raiz = tmp_path / "tmp/claude-501/s/abc"
    velha = raiz / "velha"
    nova = raiz / "nova"
    _arq(velha / "a.txt", idade_h=24 * 8)
    _arq(nova / "b.txt", idade_h=24 * 6)
    _envelhecer(velha, 24 * 8)
    _envelhecer(nova, 24 * 6)
    alvos = limpeza.alvos_tmp(_ctx(tmp_path))
    assert [a.caminho for a in alvos] == [str(velha)]
    assert limpeza.alvos_tmp(_ctx(tmp_path, cwds=[str(velha)])) == []


def test_cache_do_usuario_so_arquivos_com_mais_de_24h_e_playwright_fica(tmp_path):
    casa = tmp_path / "casa"
    velho = _arq(casa / ".npm/_cacache/a", idade_h=48)
    novo = _arq(casa / ".npm/_cacache/b", idade_h=2)
    banco = _arq(casa / ".cache/uv/dados.sqlite3", idade_h=48)
    pw = _arq(casa / "Library/Caches/ms-playwright/chromium/x", idade_h=500)
    ctx = _ctx(tmp_path)
    for a in limpeza.alvos_caches(ctx):
        limpeza.apagar(ctx, a)
    assert not velho.exists() and not banco.exists()  # sqlite3 DENTRO de cache é cache
    assert novo.exists() and pw.exists()


def test_nunca_toca_memoria_dumps_env_cofre_e_git(tmp_path):
    casa = tmp_path / "casa"
    memoria = _arq(casa / ".claude/projects/p/memory/MEMORY.md")
    backup = _arq(casa / ".shopman-memoria-backup/x.md")
    cofre = _arq(casa / ".shopman-cofre/segredo")
    ctx = _ctx(tmp_path)
    wt = _wt(tmp_path)
    for nome in ("banco.dump", "d.sql", "local.sqlite3", ".env.local"):
        _arq(wt / "node_modules" / nome)
    _arq(wt / "node_modules/.git/HEAD")
    _envelhecer(wt)
    alvos = _alvos(ctx)[0]
    assert alvos, "a worktree liberável tem de gerar alvo, senão o teste não prova nada"
    for a in alvos:
        limpeza.apagar(ctx, a)
    assert not (wt / "surfaces/kds/.nuxt").exists()
    for p in (memoria, backup, cofre, wt / "node_modules/banco.dump", wt / "node_modules/d.sql",
              wt / "node_modules/local.sqlite3", wt / "node_modules/.env.local",
              wt / "node_modules/.git/HEAD"):
        assert p.exists(), p
    ctx2 = _ctx(tmp_path)
    for protegida in (memoria.parent, backup.parent, cofre.parent):
        assert limpeza.apagar(ctx2, limpeza.Alvo(str(protegida), "teste", 0)) == 0
        assert protegida.exists()


def test_nunca_chama_kill_nem_o_codigo_menciona_processo_morto():
    fonte = Path(limpeza.__file__).read_text()
    assert "pkill" not in fonte and "killall" not in fonte
    assert ".kill(" not in fonte and "os.kill" not in fonte and "terminate" not in fonte


def test_ensaio_so_lista_e_grava_no_log_de_ensaio(tmp_path):
    wt = _wt(tmp_path)
    ctx = _ctx(tmp_path)
    saida: list[str] = []
    assert limpeza.rodar(ctx, ensaio=True, saida=saida.append) == 0
    assert (wt / "surfaces/kds/node_modules").exists()
    pasta = ctx.casa / ".shopman-limpeza"
    assert len(list(pasta.glob("*.ensaio.jsonl"))) == 1
    assert not [p for p in pasta.glob("*.jsonl") if ".ensaio" not in p.name]
    assert any(s.startswith("Total que sairia") for s in saida)


def test_rodada_real_apaga_grava_motivo_e_imprime_total(tmp_path):
    wt = _wt(tmp_path)
    ctx = _ctx(tmp_path)
    saida: list[str] = []
    limpeza.rodar(ctx, ensaio=False, saida=saida.append)  # sem ensaio gravado: roda de verdade
    assert not (wt / "surfaces/kds/node_modules").exists()
    assert (wt / "app/codigo.py").exists()
    log = [p for p in (ctx.casa / ".shopman-limpeza").glob("*.jsonl") if ".ensaio" not in p.name]
    assert len(log) == 1
    linhas = [json.loads(ln) for ln in log[0].read_text().splitlines()]
    assert any(ln["caminho"].endswith("node_modules") and ln["bytes"] > 0 and ln["motivo"]
               for ln in linhas)
    assert any(s.startswith("Total liberado") for s in saida)


def test_worktree_real_com_commit_fora_do_remoto_fica(tmp_path):
    def sh(*a, cwd):
        subprocess.run(a, cwd=cwd, check=True, capture_output=True)

    origem, repo = tmp_path / "origem.git", tmp_path / "top/.claude/worktrees/r"
    repo.parent.mkdir(parents=True)
    sh("git", "init", "--bare", str(origem), cwd=tmp_path)
    sh("git", "init", "-b", "main", str(repo), cwd=tmp_path)
    for k, v in (("user.email", "a@b.c"), ("user.name", "t")):
        sh("git", "config", k, v, cwd=repo)
    (repo / "a").write_text("1")
    sh("git", "add", "a", cwd=repo)
    sh("git", "commit", "-m", "um", cwd=repo)
    sh("git", "remote", "add", "origin", str(origem), cwd=repo)
    sh("git", "push", "origin", "main", cwd=repo)
    sh("git", "fetch", "origin", cwd=repo)
    ctx = Contexto(casa=tmp_path / "casa", repo=tmp_path / "top", agora=AGORA + 10 * DIA,
                   gh=lambda _r, _b: ["MERGED"], cwds=lambda: [])
    assert limpeza.worktree_liberavel(ctx, repo, "main") is None
    (repo / "a").write_text("2")
    assert limpeza.worktree_liberavel(ctx, repo, "main") == "árvore suja ou ilegível"
    sh("git", "commit", "-am", "dois", cwd=repo)
    assert limpeza.worktree_liberavel(ctx, repo, "main") == "commit fora do remoto"


def test_worktree_travada_ou_com_arquivo_aberto_ou_lsof_mudo_fica(tmp_path):
    wt = _wt(tmp_path)
    ctx = _ctx(tmp_path)
    assert limpeza.worktree_liberavel(ctx, wt, "wt", travada=True)
    ctx.cwds = lambda: [str(wt / "surfaces/kds/node_modules/pkg/index.js")]  # aberto, cwd fora
    assert limpeza.worktree_liberavel(ctx, wt, "wt") == "sessão viva"
    ctx.cwds = lambda: None  # lsof falhou: na dúvida, fica
    assert limpeza.worktree_liberavel(ctx, wt, "wt") == "sessão viva"
    assert limpeza.alvos_tmp(ctx) == []


def test_lista_de_worktrees_le_o_lock(tmp_path):
    ctx = _ctx(tmp_path)
    ctx.git = lambda a, c: "worktree /a\nbranch refs/heads/m\n\nworktree /b\nbranch refs/heads/b\nlocked x\n\n"
    assert limpeza.listar_worktrees(ctx) == [(Path("/b"), "b", True)]


def test_so_entram_worktrees_de_dot_claude_worktrees_do_repositorio(tmp_path):
    for nome in ("codex_wt", "deepseek_wt"):
        _arq(tmp_path / nome / "node_modules/a.js")
        _envelhecer(tmp_path / nome)
    ctx = _ctx(tmp_path)
    ctx.repo = tmp_path / "repo"
    (ctx.repo / ".claude/worktrees").mkdir(parents=True)
    dentro = ctx.repo / ".claude/worktrees/wt"
    _arq(dentro / "node_modules/a.js")
    _envelhecer(dentro)
    assert "fora de .claude" in limpeza.worktree_liberavel(ctx, tmp_path / "codex_wt", "b")
    assert "fora de .claude" in limpeza.worktree_liberavel(ctx, tmp_path / "deepseek_wt", "b")
    assert limpeza.worktree_liberavel(ctx, dentro, "b") is None


def test_renomear_arquivo_conta_como_modificacao_do_diretorio(tmp_path):
    wt = _wt(tmp_path)
    ctx = _ctx(tmp_path)
    assert limpeza.worktree_liberavel(ctx, wt, "wt") is None
    (wt / "app/codigo.py").rename(wt / "app/outro.py")  # só o mtime de app/ muda
    assert "24 h" in limpeza.worktree_liberavel(ctx, wt, "wt")


def test_o_mtime_do_proprio_diretorio_alvo_conta_sem_descer_nele(tmp_path):
    wt = _wt(tmp_path)
    _arq(wt / "surfaces/kds/node_modules/novo.js", idade_h=1)  # npm install recente no alvo
    os.utime(wt / "surfaces/kds/node_modules", (AGORA, AGORA))
    for d in (wt / "surfaces/kds", wt / "surfaces", wt):
        os.utime(d, (AGORA - 100 * 3600,) * 2)
    assert "24 h" in limpeza.worktree_liberavel(_ctx(tmp_path), wt, "wt")
    # arquivo novo DENTRO do alvo, com o diretório-alvo velho, não conta: não se desce nele
    os.utime(wt / "surfaces/kds/node_modules", (AGORA - 100 * 3600,) * 2)
    assert limpeza.worktree_liberavel(_ctx(tmp_path), wt, "wt") is None


def test_cache_atras_de_link_em_componente_acima_do_alvo_fica_com_motivo(tmp_path):
    casa, disco = tmp_path / "casa", tmp_path / "outro_disco"
    velho = _arq(disco / "uv/velho.bin", idade_h=48)
    casa.mkdir()
    (casa / ".cache").symlink_to(disco, target_is_directory=True)
    ctx = _ctx(tmp_path)
    puladas: list[str] = []
    assert limpeza.alvos_caches(ctx, puladas) == []
    assert any(".cache/uv" in p and "link simbólico" in p for p in puladas)
    limpeza.apagar(ctx, limpeza.Alvo(str(casa / ".cache/uv"), "t", 1, "antigos"))
    assert velho.exists()


def test_node_modules_de_worktree_que_e_link_fica_com_motivo_e_apagar_recusa(tmp_path):
    wt = _wt(tmp_path)
    fora = tmp_path / "trabalho"
    _arq(fora / "precioso.txt")
    (wt / "surfaces/kds/node_modules").rename(wt / "surfaces/kds/nm_velho")
    (wt / "surfaces/kds/node_modules").symlink_to(fora, target_is_directory=True)
    _envelhecer(wt)
    ctx = _ctx(tmp_path)
    alvos, puladas = _alvos(ctx)
    assert all("kds/node_modules" not in a.caminho for a in alvos)
    assert any("node_modules" in p and "link simbólico" in p for p in puladas)
    link = wt / "surfaces/kds/node_modules"
    assert limpeza.apagar(ctx, limpeza.Alvo(str(link), "t", 1)) == 0
    assert limpeza.apagar(ctx, limpeza.Alvo(str(link / "precioso.txt"), "t", 1)) == 0  # caminho por link
    assert (fora / "precioso.txt").exists()


def test_cache_atras_de_link_para_a_memoria_nao_apaga_nada(tmp_path):
    casa = tmp_path / "casa"
    memoria = _arq(casa / ".claude/projects/p/memory/uv/MEMORY.md", idade_h=48)  # dentro de $HOME
    (casa / ".cache").symlink_to(casa / ".claude/projects/p/memory", target_is_directory=True)
    ctx = _ctx(tmp_path)
    puladas: list[str] = []
    assert limpeza.alvos_caches(ctx, puladas) == []
    assert any("link simbólico" in p for p in puladas)
    limpeza.apagar(ctx, limpeza.Alvo(str(casa / ".cache/uv"), "t", 1, "antigos"))
    assert memoria.exists()


def test_hardlink_nao_soma_ao_liberado_nem_ao_ensaio(tmp_path):
    wt = _wt(tmp_path)
    loja = _arq(tmp_path / "loja/pkg.js", conteudo="y" * 5000)
    os.link(loja, wt / "surfaces/kds/node_modules/pkg/ligado.js")
    _envelhecer(wt)
    ctx = _ctx(tmp_path)
    alvo = next(a for a in _alvos(ctx)[0] if a.caminho.endswith("node_modules"))
    assert alvo.tamanho == 100  # so o index.js; o ligado continua pela outra copia
    assert limpeza.apagar(ctx, alvo) == 100
    assert loja.exists()


def test_make_limpeza_ensaio_zero_roda_de_verdade_e_outro_valor_e_ensaio():
    raiz = Path(__file__).resolve().parents[2]

    def comando(*a):
        r = subprocess.run(["make", "-n", "limpeza", *a], cwd=raiz, capture_output=True, text=True)
        return r.stdout

    assert "--ensaio" not in comando("ensaio=0") and "limpeza.py" in comando("ensaio=0")
    assert "--ensaio" not in comando()
    for v in ("ensaio=1", "ensaio=sim"):
        assert "--ensaio" in comando(v), v


def test_ferramenta_ausente_e_duvida_sem_traceback_e_o_log_diz_qual(tmp_path, monkeypatch):
    vazio = tmp_path / "bin"
    vazio.mkdir()
    monkeypatch.setenv("PATH", str(vazio))
    limpeza.FALTANTES.clear()
    limpeza._abertos.cache_clear()
    wt = _wt(tmp_path)
    ctx = Contexto(casa=tmp_path / "casa", repo=tmp_path / "repo", agora=AGORA, tmp=tmp_path / "tmp")
    saida: list[str] = []
    assert limpeza.rodar(ctx, ensaio=True, saida=saida.append) == 0
    assert {"git", "lsof"} <= limpeza.FALTANTES
    assert any("Ferramenta ausente: git" in s for s in saida)
    assert (wt / "surfaces/kds/node_modules").exists()
    log = next((ctx.casa / ".shopman-limpeza").glob("*.ensaio.jsonl")).read_text()
    assert '"ferramenta_ausente": "git"' in log
    assert limpeza._gh_estados(tmp_path, "x") is None and "gh" in limpeza.FALTANTES
    limpeza.FALTANTES.clear()
    limpeza._abertos.cache_clear()


def test_hardlink_so_dentro_do_proprio_cache_soma_e_sai(tmp_path):
    cache = tmp_path / "casa/.cache/uv"
    a = _arq(cache / "a.bin", idade_h=48, conteudo="y" * 5000)
    os.link(a, cache / "b.bin")
    ctx = _ctx(tmp_path)
    [alvo] = limpeza.alvos_caches(ctx)
    assert alvo.tamanho == 5000  # os dois nomes estão no cache: apagar libera o inode
    assert limpeza.apagar(ctx, alvo) == 5000
    assert not a.exists() and not (cache / "b.bin").exists()
    c = _arq(cache / "c.bin", idade_h=48, conteudo="z" * 5000)
    loja = tmp_path / "loja/c.bin"
    loja.parent.mkdir()
    os.link(c, loja)
    os.link(c, cache / "d.bin")
    assert limpeza.alvos_caches(ctx) == []  # um nome fora: o inode continua no disco
    assert loja.exists()
    for x in ("c.bin", "d.bin"):
        (cache / x).unlink()
    e = _arq(cache / "e.bin", idade_h=48, conteudo="w" * 5000)
    os.link(e, cache / ".env")
    assert limpeza.alvos_caches(ctx) == []  # o .env fica e segura o inode
    assert limpeza.remover_arvore(cache, ctx.casa, AGORA - limpeza.IDADE_MIN, cache=True) == 0
    assert (cache / ".env").exists()


def test_link_em_tmp_fica_com_motivo_no_ensaio(tmp_path):
    fora = tmp_path / "trabalho"
    _arq(fora / "precioso.txt", idade_h=24 * 8)
    _envelhecer(fora, 24 * 8)
    raiz = tmp_path / "tmp/claude-501"
    raiz.mkdir(parents=True)
    (raiz / "atalho").symlink_to(fora, target_is_directory=True)
    ctx = _ctx(tmp_path, wts=[])
    puladas: list[str] = []
    assert limpeza.alvos_tmp(ctx, puladas) == []
    assert any("atalho" in p and "link simbólico" in p for p in puladas)
    saida: list[str] = []
    limpeza.rodar(ctx, True, saida.append)
    assert any(x.startswith("fica   ") and "atalho" in x for x in saida)
    assert (fora / "precioso.txt").exists()

    outra = tmp_path / "outra"
    _arq(outra / "velha/a.txt", idade_h=24 * 8)
    _envelhecer(outra, 24 * 8)
    (raiz.parent / "claude-502").symlink_to(outra, target_is_directory=True)
    puladas = []
    assert limpeza.alvos_tmp(ctx, puladas) == []
    assert f"{raiz.parent / 'claude-502'}: {limpeza.MOTIVO_LINK}" in puladas

    real = tmp_path / "tmp_real"
    _arq(real / "claude-501/velha/a.txt", idade_h=24 * 8)
    _envelhecer(real, 24 * 8)
    (tmp_path / "tmp_link").symlink_to(real, target_is_directory=True)
    ctx.tmp = tmp_path / "tmp_link"
    puladas = []
    assert limpeza.alvos_tmp(ctx, puladas) == []
    assert puladas == [f"{ctx.tmp / 'claude-501'}: {limpeza.MOTIVO_LINK}"]


def test_log_diario_registra_a_pasta_que_fica_por_link(tmp_path):
    fora = tmp_path / "trabalho"
    _arq(fora / "precioso.txt", idade_h=24 * 8)
    _envelhecer(fora, 24 * 8)
    raiz = tmp_path / "tmp/claude-501"
    raiz.mkdir(parents=True)
    (raiz / "atalho").symlink_to(fora, target_is_directory=True)
    ctx = _ctx(tmp_path, wts=[])
    for ensaio in (True, False):
        saida: list[str] = []
        assert limpeza.rodar(ctx, ensaio, saida.append) == 0
        assert any(x.startswith("fica   ") and "atalho" in x for x in saida)
        logs = [p for p in (ctx.casa / ".shopman-limpeza").glob("*.jsonl")
                if (".ensaio" in p.name) == ensaio]
        assert len(logs) == 1, ensaio
        log = logs[0].read_text()
        assert any(ln.get("pulada", "").endswith(f"atalho: {limpeza.MOTIVO_LINK}")
                   for ln in map(json.loads, log.splitlines())), (ensaio, log)
        assert (fora / "precioso.txt").exists()


def test_hardlink_com_nome_protegido_na_worktree_nao_soma(tmp_path):
    wt = _wt(tmp_path)
    nm = wt / "surfaces/kds/node_modules"
    e = _arq(nm / "e.bin", conteudo="w" * 5000)
    os.link(e, nm / ".env")
    _envelhecer(wt)
    ctx = _ctx(tmp_path)
    alvo = next(a for a in _alvos(ctx)[0] if a.caminho.endswith("node_modules"))
    assert alvo.tamanho == 100  # só o index.js; o .env fica e segura o inode
    assert limpeza.apagar(ctx, alvo) == 100
    assert (nm / ".env").exists()
