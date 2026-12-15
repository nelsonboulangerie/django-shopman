"""Gate da meia-correção — o gate roda como código, estes testes provam.

Um gate que reprova demais é desligado no primeiro dia; um que reprova de
menos não guarda nada. Então os testes vêm em dois blocos simétricos: o que
DEVE reprovar e o que DEVE passar. O segundo bloco é o que mantém a ferramenta
viva.

O script mora fora da árvore do pacote, então o módulo é carregado por caminho.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "check_silent_swallow.py"
_spec = importlib.util.spec_from_file_location("check_silent_swallow", _SCRIPT)
check_silent_swallow = importlib.util.module_from_spec(_spec)
# O registro em `sys.modules` vem ANTES do exec: `@dataclass` resolve as
# anotações olhando `sys.modules[cls.__module__]`, e sem esta linha o módulo
# ainda não está lá quando a classe é construída — a importação estoura com
# um AttributeError que não tem nada a ver com o gate.
sys.modules["check_silent_swallow"] = check_silent_swallow
_spec.loader.exec_module(check_silent_swallow)


def scan_py(source: str):
    return check_silent_swallow.scan_python("shopman/shop/services/exemplo.py", textwrap.dedent(source))


def scan_ts(source: str):
    return check_silent_swallow.scan_surface("surfaces/pos-nuxt/app/exemplo.ts", textwrap.dedent(source))


# ---------------------------------------------------------------------------
# Python — deve REPROVAR
# ---------------------------------------------------------------------------


def test_grita_no_estorno_e_cala_no_authorize():
    """O caso canônico: dinheiro saindo alerta, dinheiro entrando é silêncio."""
    verdict = scan_py(
        """
        def refund(ref):
            try:
                PaymentService.refund(ref)
            except PaymentError:
                record_payment_reconciliation_failure(ref, "refund")

        def authorize(ref):
            try:
                PaymentService.authorize(ref)
            except PaymentError:
                pass
        """
    )
    assert verdict.contradictory
    assert [s.kind for s in verdict.mute] == ["except_pass"]


def test_logger_debug_conta_como_mudez():
    """Com DJANGO_LOG_LEVEL=INFO, logger.debug não emite nada em produção.

    É `pass` com aparência de cuidado — e passa despercebido na revisão
    justamente por parecer tratado.
    """
    verdict = scan_py(
        """
        def notify(order):
            try:
                send(order)
            except Exception:
                logger.error("notify.failed order=%s", order.ref)

        def notify_sibling(order):
            try:
                send(order)
            except Exception:
                logger.debug("notify.failed order=%s", order.ref)
        """
    )
    assert verdict.contradictory
    assert [s.kind for s in verdict.mute] == ["except_debug"]


def test_reticencias_sao_mudez_como_pass():
    verdict = scan_py(
        """
        def emit(order):
            try:
                fiscal.emit(order)
            except FiscalError:
                create_operator_alert("fiscal.failed")

        def emit_sibling(order):
            try:
                fiscal.emit(order)
            except FiscalError:
                ...
        """
    )
    assert verdict.contradictory


def test_raise_de_erro_de_dominio_conta_como_grito():
    verdict = scan_py(
        """
        def charge(ref):
            if not ref:
                raise PaymentError("sem referência")
            try:
                gateway.charge(ref)
            except PaymentError:
                pass
        """
    )
    assert verdict.contradictory
    assert verdict.loud[0].kind == "raise:PaymentError"


# ---------------------------------------------------------------------------
# Python — deve PASSAR
# ---------------------------------------------------------------------------


def test_marcador_na_linha_do_except_isenta():
    verdict = scan_py(
        """
        def charge(ref):
            try:
                gateway.charge(ref)
            except PaymentError:
                record_payment_reconciliation_failure(ref, "charge")
            try:
                cache.warm(ref)
            except CacheError:  # silêncio-deliberado: cache frio não é falha de negócio
                pass
        """
    )
    assert not verdict.contradictory
    assert verdict.mute == []


def test_marcador_no_corpo_do_handler_isenta():
    """A razão costuma não caber depois de dois-pontos sem estourar a linha.

    Aí ela desce para o corpo, que é onde o leitor do `pass` está olhando.
    """
    verdict = scan_py(
        """
        def charge(ref):
            try:
                gateway.charge(ref)
            except PaymentError:
                logger.error("charge.failed ref=%s", ref)
            try:
                lock.release(ref)
            except LockError:
                # silêncio-deliberado: corrida benigna com o worker, que relê no ciclo seguinte
                pass
        """
    )
    assert not verdict.contradictory


def test_marcador_sem_acento_tambem_vale():
    verdict = scan_py(
        """
        def charge(ref):
            try:
                gateway.charge(ref)
            except PaymentError:
                logger.error("charge.failed")
            try:
                lock.release(ref)
            except LockError:  # silencio-deliberado: teclado sem acento é realidade
                pass
        """
    )
    assert not verdict.contradictory


def test_arquivo_que_so_engole_nao_reprova():
    """Sem contradição interna não há meia-correção — há uma escolha uniforme.

    Reprovar isto seria transformar o gate num caçador de `except: pass` em
    geral, que é outra briga (e a que faz a ferramenta ser desligada).
    """
    verdict = scan_py(
        """
        def warm(ref):
            try:
                cache.warm(ref)
            except Exception:
                pass
        """
    )
    assert not verdict.contradictory


def test_arquivo_que_so_grita_nao_reprova():
    verdict = scan_py(
        """
        def charge(ref):
            try:
                gateway.charge(ref)
            except PaymentError:
                create_operator_alert("charge.failed")
                raise
        """
    )
    assert not verdict.contradictory


def test_except_que_trata_de_verdade_nao_e_mudez():
    verdict = scan_py(
        """
        def charge(ref):
            try:
                gateway.charge(ref)
            except PaymentError:
                logger.error("charge.failed")
            try:
                gateway.settle(ref)
            except PaymentError:
                return fallback(ref)
        """
    )
    assert verdict.mute == []


def test_raise_de_builtin_generico_nao_conta_como_grito():
    """`raise ValueError` conferindo argumento defende a função de quem a chamou.

    Não é o mesmo gesto que relatar que o negócio falhou. Contar assim faria
    quase todo arquivo parecer alto — e o gate viraria ruído.
    """
    verdict = scan_py(
        """
        def charge(ref):
            if not ref:
                raise ValueError("ref vazio")
            try:
                gateway.charge(ref)
            except PaymentError:
                pass
        """
    )
    assert not verdict.contradictory


def test_docstring_no_except_nao_impede_deteccao_de_mudez():
    verdict = scan_py(
        '''
        def charge(ref):
            try:
                gateway.charge(ref)
            except PaymentError:
                logger.error("charge.failed")
            try:
                gateway.settle(ref)
            except PaymentError:
                """Nada a fazer."""
                pass
        '''
    )
    assert verdict.contradictory


def test_arquivo_que_nao_parseia_vira_no_op():
    """O gate nunca pode ser o motivo de um PR travar por algo que outro pega."""
    verdict = scan_py("def quebrado(:\n    pass\n")
    assert not verdict.contradictory


# ---------------------------------------------------------------------------
# TS / Vue — deve REPROVAR
# ---------------------------------------------------------------------------


def test_catch_arrow_vazio_com_throw_no_mesmo_arquivo():
    verdict = scan_ts(
        """
        export function useSale() {
          function open(tab) {
            if (tab.taken) throw new Error("Esta comanda já possui pedido.");
          }
          function refresh() {
            return fetchTab().catch(() => {});
          }
          return { open, refresh };
        }
        """
    )
    assert verdict.contradictory
    assert [s.kind for s in verdict.mute] == ["catch_arrow"]


@pytest.mark.parametrize(
    "engolimento",
    [
        ".catch(() => {})",
        ".catch(() => null)",
        ".catch(() => undefined)",
        ".catch((e) => {})",
        ".catch(err => null)",
    ],
)
def test_todas_as_formas_de_catch_mudo(engolimento):
    verdict = scan_ts(
        f"""
        export function useSale() {{
          console.error("falhou");
          return fetchTab(){engolimento};
        }}
        """
    )
    assert verdict.contradictory


def test_catch_block_vazio():
    verdict = scan_ts(
        """
        export async function save() {
          console.error("autosave falhou");
          try {
            await persist();
          } catch {}
        }
        """
    )
    assert verdict.contradictory
    assert [s.kind for s in verdict.mute] == ["catch_block"]


# ---------------------------------------------------------------------------
# TS / Vue — deve PASSAR
# ---------------------------------------------------------------------------


def test_catch_mudo_dentro_de_comentario_nao_conta():
    """A prova de que o regex não lê comentário.

    Em `usePosSale.ts` existe um comentário contando que o erro ERA engolido
    com `.catch(() => {})`. Um gate que lesse comentário reprovaria o arquivo
    justamente pelo relato do conserto.
    """
    verdict = scan_ts(
        """
        export function useSale() {
          console.error("falhou");
          // Antes o erro era engolido (.catch(() => {})) e o operador seguia.
          return fetchTab().catch((e) => reportError(e));
        }
        """
    )
    assert verdict.mute == []


def test_catch_mudo_dentro_de_string_nao_conta():
    verdict = scan_ts(
        """
        export function useSale() {
          console.error("falhou");
          const exemplo = "use .catch(() => {}) nunca";
          return exemplo;
        }
        """
    )
    assert verdict.mute == []


def test_marcador_ts_isenta():
    verdict = scan_ts(
        """
        export function useSale() {
          console.error("autosave falhou");
          // silêncio-deliberado: refresh oportunista, o SSE reconcilia depois
          void refreshCart().catch(() => null);
        }
        """
    )
    assert not verdict.contradictory


def test_catch_que_trata_nao_e_mudez():
    verdict = scan_ts(
        """
        export async function save() {
          console.error("boot");
          try {
            await persist();
          } catch (e) {
            unsaved.value = true;
          }
        }
        """
    )
    assert verdict.mute == []


def test_linha_reportada_e_a_linha_real():
    """Offset preservado na limpeza de comentário: linha errada é pior que nenhuma."""
    verdict = scan_ts(
        """
        // um comentário
        /* e um bloco
           de várias linhas */
        console.error("grito");
        void refresh().catch(() => {});
        """
    )
    assert verdict.mute[0].line == 6


# ---------------------------------------------------------------------------
# Escopo — o gate só olha código de produção
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "shopman/shop/services/payment.py",
        "packages/payman/shopman/payman/services/write.py",
        "config/settings.py",
        "surfaces/pos-nuxt/app/composables/usePosSale.ts",
        "surfaces/pos-nuxt/app/components/PosPaymentWorkspace.vue",
    ],
)
def test_producao_esta_no_escopo(path):
    assert check_silent_swallow.in_scope(path)


@pytest.mark.parametrize(
    "path",
    [
        "shopman/shop/tests/test_payment.py",
        "shopman/shop/migrations/0002_algo.py",
        "surfaces/pos-nuxt/node_modules/foo/index.ts",
        "surfaces/pos-nuxt/app/composables/usePosSale.spec.ts",
        "surfaces/storefront-nuxt/tests/e2e/alpha/helpers.ts",
        "scripts/check_silent_swallow.py",
        "docs/reference/silencio-inventario.md",
    ],
)
def test_fora_do_escopo(path):
    """Teste exercita caminho de erro de propósito; migração roda uma vez.

    E o próprio gate fica de fora: ele fala de `except: pass` o tempo todo.
    """
    assert not check_silent_swallow.in_scope(path)


# ---------------------------------------------------------------------------
# Falhar fechado — o gate não pode passar verde por não ter olhado nada
# ---------------------------------------------------------------------------


class _GitResult:
    """Dublê do retorno de `subprocess.run` usado por `_git`."""

    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def test_base_irresolvivel_reprova_em_vez_de_passar_vazio(monkeypatch, capsys):
    """Sem base, o gate REPROVA — não sai verde tendo analisado zero arquivo.

    Num checkout raso (o default do `actions/checkout`) a base não resolve, e a
    versão anterior devolvia lista vazia: "arquivos analisados: 0 — [OK]" em
    TODO PR. Um gate que passa por não ter olhado é decoração em formato de
    gate — a mesma falha silenciosa que ele existe para caçar.
    """
    monkeypatch.setattr(
        check_silent_swallow,
        "resolve_diff_base",
        lambda *a, **k: (None, "sem base local (origin/main indisponível)"),
    )
    assert check_silent_swallow.main([]) == 1
    saida = capsys.readouterr().out
    assert "FAIL" in saida
    assert "fetch-depth: 0" in saida


def test_git_diff_quebrado_tambem_reprova(monkeypatch, capsys):
    monkeypatch.setattr(
        check_silent_swallow,
        "resolve_diff_base",
        lambda *a, **k: ("abc123", "merge-base com origin/main"),
    )
    monkeypatch.setattr(
        check_silent_swallow,
        "_git",
        lambda *a, **k: _GitResult(returncode=128, stderr="bad object"),
    )
    assert check_silent_swallow.main([]) == 1
    assert "bad object" in capsys.readouterr().out


def test_escopo_explicito_nao_precisa_de_base(capsys):
    """`--paths` e `--all` não dependem de git — não podem herdar o fail-closed."""
    assert check_silent_swallow.main(["--paths"]) == 0


# ---------------------------------------------------------------------------
# Escopo do PR — o gate não pode herdar o arquivo de PR alheio
# ---------------------------------------------------------------------------
#
# `changed_paths` usa a `resolve_diff_base` do ADR-015. Quando ela devolvia a
# PONTA da base, um PR que entrasse no main entre o push e o job aparecia no
# diff — ao contrário — e este gate reprovava por arquivo que o autor nunca
# abriu. Foi medido no PR #554. Um check obrigatório que faz isso ensina o time
# a ignorar o vermelho, que é o mesmo defeito que ele existe para caçar.

CONTRADITORIO = '''\
import logging

logger = logging.getLogger(__name__)


def grita():
    try:
        cobrar()
    except PaymentError:
        logger.error("cobrança falhou")


def cala():
    try:
        cobrar()
    except PaymentError:
        pass
'''


def _git_repo(cwd, *args):
    subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
        env={
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@t",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@t",
            "PATH": "/usr/bin:/bin:/usr/local/bin",
            "HOME": str(cwd),
        },
    )


def _write(root, relative, content):
    destination = root / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(content)
    return relative


@pytest.fixture
def repo_com_base_movida(tmp_path):
    """PR toca um arquivo; o main ganha OUTRO arquivo contraditório depois."""
    origin = tmp_path / "origin"
    origin.mkdir()
    _git_repo(origin, "init", "--quiet", "--bare", "-b", "main")

    work = tmp_path / "work"
    work.mkdir()
    _git_repo(work, "init", "--quiet", "-b", "main")
    _write(work, "shopman/shop/services/base.py", "VALOR = 1\n")
    _git_repo(work, "add", "shopman/shop/services/base.py")
    _git_repo(work, "commit", "--quiet", "-m", "base")
    base_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=work, capture_output=True, text=True, check=True
    ).stdout.strip()

    _git_repo(work, "checkout", "--quiet", "-b", "feature")
    _write(work, "shopman/shop/services/do_pr.py", CONTRADITORIO)
    _git_repo(work, "add", "shopman/shop/services/do_pr.py")
    _git_repo(work, "commit", "--quiet", "-m", "o arquivo DESTE PR")
    head_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=work, capture_output=True, text=True, check=True
    ).stdout.strip()

    _git_repo(work, "checkout", "--quiet", base_sha)
    _git_repo(work, "merge", "--quiet", "--no-ff", "-m", "Merge pull request", head_sha)
    merge_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=work, capture_output=True, text=True, check=True
    ).stdout.strip()
    _git_repo(work, "update-ref", "refs/pull/1/merge", merge_sha)

    _git_repo(work, "checkout", "--quiet", "main")
    _write(work, "shopman/shop/services/do_alheio.py", CONTRADITORIO)
    _git_repo(work, "add", "shopman/shop/services/do_alheio.py")
    _git_repo(work, "commit", "--quiet", "-m", "PR alheio entrou no main")
    _git_repo(work, "push", "--quiet", str(origin), "main", "refs/pull/1/merge:refs/pull/1/merge")

    runner = tmp_path / "runner"
    runner.mkdir()
    _git_repo(runner, "init", "--quiet")
    _git_repo(runner, "remote", "add", "origin", str(origin))
    _git_repo(runner, "fetch", "--quiet", "origin", "refs/pull/1/merge")
    _git_repo(runner, "fetch", "--quiet", "origin", "main")
    _git_repo(runner, "checkout", "--quiet", merge_sha)

    payload = tmp_path / "event.json"
    payload.write_text(
        json.dumps(
            {
                "pull_request": {
                    "base": {"sha": base_sha, "ref": "main"},
                    "head": {"sha": head_sha},
                }
            }
        )
    )
    return runner, payload


def test_o_gate_so_ve_o_arquivo_deste_pr(repo_com_base_movida, monkeypatch):
    runner, payload = repo_com_base_movida
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("GITHUB_BASE_REF", "main")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(payload))

    paths, _description = check_silent_swallow.changed_paths(runner)

    assert paths == ["shopman/shop/services/do_pr.py"]
    assert "shopman/shop/services/do_alheio.py" not in paths

    verdicts = [
        v
        for v in (check_silent_swallow.scan_file(runner, p) for p in paths)
        if v is not None and v.contradictory
    ]
    assert [v.path for v in verdicts] == ["shopman/shop/services/do_pr.py"]


def test_sem_base_o_gate_nao_devolve_lista_vazia(repo_com_base_movida, monkeypatch, tmp_path):
    """Base irresolvível vira exceção, não escopo vazio — fail-closed de ponta a ponta."""
    runner, _payload = repo_com_base_movida
    _git_repo(runner, "remote", "remove", "origin")
    cego = tmp_path / "cego.json"
    cego.write_text(
        json.dumps(
            {"pull_request": {"base": {"sha": "0" * 40, "ref": "main"}, "head": {"sha": "1" * 40}}}
        )
    )
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("GITHUB_BASE_REF", "main")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(cego))

    with pytest.raises(check_silent_swallow.BaseUnresolved):
        check_silent_swallow.changed_paths(runner)


# ---------------------------------------------------------------------------
# K2: debug (ou nada) seguido de retorno padrão também é silêncio (DEV-2026-1209)
# ---------------------------------------------------------------------------


def _kinds(verdict):
    return [signal.kind for signal in verdict.mute]


def test_debug_seguido_de_retorno_padrao_e_silencio():
    """Com INFO em produção, `debug` + padrão some tanto quanto `debug` sozinho."""
    verdict = scan_py(
        """
        def regua():
            try:
                return carregar()
            except Exception:
                logger.debug("regua.indisponivel", exc_info=True)
                return PADRAO
        """
    )
    assert _kinds(verdict) == ["except_fallback"]


def test_nada_seguido_de_padrao_literal_e_silencio():
    verdict = scan_py(
        """
        def ler(itens):
            for item in itens:
                try:
                    converter(item)
                except ValueError:
                    continue
            try:
                return buscar()
            except KeyError:
                return None
        """
    )
    assert _kinds(verdict) == ["except_fallback", "except_fallback"]


def test_retorno_que_sinaliza_nao_e_silencio():
    verdict = scan_py(
        """
        def detalhe(ref):
            try:
                return buscar(ref)
            except NotFound:
                return Response({"detail": "Pedido não encontrado."}, status=404)
        """
    )
    assert verdict.mute == []


def test_resposta_calculada_sem_debug_nao_e_padrao():
    verdict = scan_py(
        """
        def ligado(chave):
            try:
                return ler(chave)
            except KeyError:
                return not habilitado
        """
    )
    assert verdict.mute == []


def test_marcador_cala_o_retorno_padrao():
    verdict = scan_py(
        """
        def regua():
            try:
                return carregar()
            except Exception:  # silêncio-deliberado: sem config, a régua da casa é o padrão documentado
                return PADRAO
        """
    )
    assert verdict.mute == []


def test_retorno_padrao_nao_pesa_na_contradicao():
    """A contradição segue com a régua de antes; o retorno padrão é régua da base."""
    verdict = scan_py(
        """
        def cobrar(ref):
            try:
                gateway.charge(ref)
            except PaymentError:
                logger.error("charge.failed")
            try:
                return gateway.saldo(ref)
            except PaymentError:
                return 0
        """
    )
    assert not verdict.contradictory


_RETORNO_PADRAO = """\
import logging

logger = logging.getLogger(__name__)


def regua():
    try:
        return carregar()
    except Exception:
        logger.debug("regua.indisponivel", exc_info=True)
        return 120
"""

_BASE = "scripts/silent_swallow_base.json"
_NOVO = "shopman/backstage/services/novo.py"
_MEXIDA = _RETORNO_PADRAO.replace("    try:\n", "    if ligado:\n        pass\n    try:\n", 1)


def _chaves(texto):
    """As chaves que o gate dá aos silêncios de `texto`, como a base as guarda."""
    return [sinal.key for sinal in check_silent_swallow.scan_python(_NOVO, texto).mute]


def _base(root, *sitios):
    _write(root, _BASE, json.dumps({"shopman/backstage": {_NOVO: list(sitios)}} if sitios else {}))


def _git_main_e_pr(tmp_path, monkeypatch, *, no_pr):
    """Repositório com `main` (o arquivo e a base com um sítio) e um commit de PR em cima."""
    work = tmp_path / "work"
    work.mkdir()
    _git_repo(work, "init", "--quiet", "-b", "main")
    _write(work, _NOVO, _RETORNO_PADRAO)
    _base(work, *_chaves(_RETORNO_PADRAO))
    _git_repo(work, "add", _NOVO, _BASE)
    _git_repo(work, "commit", "--quiet", "-m", "base")
    _git_repo(work, "checkout", "--quiet", "-b", "feature")
    no_pr(work)
    _git_repo(work, "add", "-A")
    _git_repo(work, "commit", "--quiet", "-m", "o PR")
    for variavel in ("GITHUB_EVENT_NAME", "GITHUB_EVENT_PATH", "GITHUB_BASE_REF"):
        monkeypatch.delenv(variavel, raising=False)
    monkeypatch.setattr(check_silent_swallow, "REPO_ROOT", work)


def test_sitio_novo_fora_da_base_reprova(tmp_path, monkeypatch):
    _write(tmp_path, _NOVO, _RETORNO_PADRAO)
    monkeypatch.setattr(check_silent_swallow, "REPO_ROOT", tmp_path)

    assert check_silent_swallow.main(["--paths", _NOVO]) == 1


def test_sitio_da_base_passa_e_o_consertado_tem_de_sair(tmp_path, monkeypatch):
    _write(tmp_path, _NOVO, _RETORNO_PADRAO)
    monkeypatch.setattr(check_silent_swallow, "REPO_ROOT", tmp_path)

    _base(tmp_path, *_chaves(_RETORNO_PADRAO))
    assert check_silent_swallow.main(["--paths", _NOVO]) == 0

    _base(tmp_path, *_chaves(_RETORNO_PADRAO), "outra @ body0.handlers0 | except Exception: | 0")
    assert check_silent_swallow.main(["--paths", _NOVO]) == 1


def test_trocar_um_sitio_da_base_por_outro_reprova(tmp_path, monkeypatch):
    """A base guarda o sítio, não a contagem: consertar um e criar outro não empata."""
    _write(tmp_path, _NOVO, _RETORNO_PADRAO.replace("def regua", "def outra"))
    _base(tmp_path, *_chaves(_RETORNO_PADRAO))
    monkeypatch.setattr(check_silent_swallow, "REPO_ROOT", tmp_path)

    assert check_silent_swallow.main(["--paths", _NOVO]) == 1


def test_trocar_o_sitio_dentro_da_mesma_funcao_reprova(tmp_path, monkeypatch):
    """A chave muda quando a função muda: o sítio velho não cobre o novo."""
    _write(tmp_path, _NOVO, _MEXIDA)
    _base(tmp_path, *_chaves(_RETORNO_PADRAO))
    monkeypatch.setattr(check_silent_swallow, "REPO_ROOT", tmp_path)

    assert check_silent_swallow.main(["--paths", _NOVO]) == 1


def test_mexer_na_funcao_com_divida_e_trocar_a_chave_reprova(tmp_path, monkeypatch):
    """A base nunca ganha chave: mexeu na função, limpa o silêncio dela."""
    def no_pr(work):
        _write(work, _NOVO, _MEXIDA)
        _base(work, *_chaves(_MEXIDA))

    _git_main_e_pr(tmp_path, monkeypatch, no_pr=no_pr)

    assert check_silent_swallow.main([]) == 1


def test_mexer_na_funcao_e_declarar_o_silencio_passa(tmp_path, monkeypatch):
    def no_pr(work):
        _write(work, _NOVO, _MEXIDA.replace(
            "    except Exception:\n", "    except Exception:  # silêncio-deliberado: sem régua, vale o padrão da casa\n"
        ))
        _base(work)

    _git_main_e_pr(tmp_path, monkeypatch, no_pr=no_pr)

    assert check_silent_swallow.main([]) == 0


def test_trocar_o_decorador_da_funcao_tambem_muda_a_chave(tmp_path, monkeypatch):
    _write(tmp_path, _NOVO, _RETORNO_PADRAO.replace("def regua", "@cache\ndef regua"))
    _base(tmp_path, *_chaves(_RETORNO_PADRAO.replace("def regua", "@lru_cache\ndef regua")))
    monkeypatch.setattr(check_silent_swallow, "REPO_ROOT", tmp_path)

    assert check_silent_swallow.main(["--paths", _NOVO]) == 1


def test_a_mensagem_diz_onde_por_que_como_e_o_comando(tmp_path, monkeypatch, capsys):
    """A trava diz, nesta ordem: arquivo e linha; a função mudou; conserto ou marcador; o comando local."""
    _write(tmp_path, _NOVO, _MEXIDA)
    _base(tmp_path, *_chaves(_RETORNO_PADRAO))
    monkeypatch.setattr(check_silent_swallow, "REPO_ROOT", tmp_path)

    assert check_silent_swallow.main(["--paths", _NOVO]) == 1
    saida = capsys.readouterr().out
    partes = (
        f"{_NOVO}:11 (except_fallback): except Exception:",
        "A função `regua` mudou neste PR, e o silêncio dela saiu da base do K2.",
        "Conserte (logger.warning com evento nomeado, ou logger.error), ou ponha o",
        "except Exception:  # silêncio-deliberado:",
        "Confira localmente: make test-silent-swallow",
    )
    assert all(parte in saida for parte in partes), saida
    assert [saida.index(parte) for parte in partes] == sorted(saida.index(parte) for parte in partes)


def test_arquivo_apagado_tem_de_sair_da_base(tmp_path, monkeypatch):
    _git_main_e_pr(tmp_path, monkeypatch, no_pr=lambda work: (work / _NOVO).unlink())

    assert check_silent_swallow.main([]) == 1


def test_a_base_so_encolhe(tmp_path, monkeypatch):
    """O PR que soma um sítio e sobe a base junto reprova: a base do diff manda."""
    outra = _RETORNO_PADRAO.replace("def regua", "def outra").split("\n\n\n", 1)[1]

    def no_pr(work):
        _write(work, _NOVO, _RETORNO_PADRAO + outra)
        _base(work, *_chaves(_RETORNO_PADRAO + outra))

    _git_main_e_pr(tmp_path, monkeypatch, no_pr=no_pr)

    assert check_silent_swallow.main([]) == 1


# ---------------------------------------------------------------------------
# K2: o orquestrador, o storefront e o backstage não engolem em silêncio (#3918)
# ---------------------------------------------------------------------------
# A régua aqui é a do K2 inteiro, mais dura que a da contradição: todo silêncio
# sem marcador conta, com ou sem vizinho que grita, inclusive o retorno padrão.
# O que já existia mora na base (`scripts/silent_swallow_base.json`), por
# arquivo, e só encolhe; fora dela, nenhum sítio. Os contribs do Core moram em
# `packages/` e ficam para outra onda.


def _gate_nas_raizes(*pastas: str) -> int:
    """O gate (contradição e base do K2) em cada arquivo das raízes e em cada arquivo da base delas."""
    raiz = _SCRIPT.parents[1]
    arquivo_base = _SCRIPT.parent / "silent_swallow_base.json"
    base = json.loads(arquivo_base.read_text(encoding="utf-8")) if arquivo_base.is_file() else {}
    caminhos = {caminho for pasta in pastas for caminho in base.get(pasta, {})}
    for pasta in pastas:
        caminhos.update(arquivo.relative_to(raiz).as_posix() for arquivo in (raiz / pasta).rglob("*.py"))
    return check_silent_swallow.main(["--paths", *sorted(caminhos)])


def test_shop_e_storefront_sem_engolimento_mudo_sem_marcador():
    """Toda falha engolida em shop/storefront grita, diz por que se cala ou é dívida da base."""
    assert _gate_nas_raizes("shopman/shop", "shopman/storefront") == 0


def test_backstage_sem_engolimento_mudo_sem_marcador():
    """Toda falha engolida no backstage grita, diz por que se cala ou é dívida da base."""
    assert _gate_nas_raizes("shopman/backstage") == 0


def test_backstage_sem_pass_nem_debug_sem_marcador():
    """No backstage, a dívida da base é só de retorno padrão: `pass` e `debug` mudos zeraram (DEV-2026-1206)."""
    raiz = _SCRIPT.parents[1]
    mudos = []
    for arquivo in sorted((raiz / "shopman/backstage").rglob("*.py")):
        caminho = arquivo.relative_to(raiz).as_posix()
        if not check_silent_swallow.is_production_python(caminho):
            continue
        veredito = check_silent_swallow.scan_file(raiz, caminho)
        if veredito is not None:
            mudos.extend(
                f"{s.path}:{s.line} ({s.kind}) {s.snippet}"
                for s in veredito.mute
                if s.kind in ("except_pass", "except_debug")
            )
    assert mudos == [], "`pass` ou `debug` mudo sem `silêncio-deliberado:`\n" + "\n".join(mudos)


#: O dinheiro do orquestrador (pagamento e caixa) zerou a base do K2 (DEV-2026-1218):
#: aqui nenhum silêncio fica sem marcador, nem o de retorno padrão.
K2_SHOP_DINHEIRO = (
    "shopman/shop/adapters/_payment_link.py",
    "shopman/shop/adapters/payment_efi.py",
    "shopman/shop/adapters/payment_mock.py",
    "shopman/shop/adapters/payment_stripe.py",
    "shopman/shop/handlers/card_authorization.py",
    "shopman/shop/handlers/payment_timeout.py",
    "shopman/shop/services/counter_pix.py",
    "shopman/shop/services/counter_takeover.py",
    "shopman/shop/services/house_account.py",
    "shopman/shop/services/lot_pricing.py",
    "shopman/shop/services/payment.py",
    "shopman/shop/services/pix_confirmation.py",
    "shopman/shop/services/pos.py",
    "shopman/shop/services/pos_intent.py",
    "shopman/shop/services/pos_offline_sale.py",
    "shopman/shop/services/weighed_sale.py",
)


def test_dinheiro_do_shop_sem_silencio_sem_marcador():
    """Pagamento e caixa do shop: toda falha engolida grita ou diz por que se cala (DEV-2026-1218)."""
    raiz = _SCRIPT.parents[1]
    mudos = []
    for caminho in K2_SHOP_DINHEIRO:
        veredito = check_silent_swallow.scan_file(raiz, caminho)
        assert veredito is not None, caminho
        mudos.extend(f"{s.path}:{s.line} ({s.kind}) {s.snippet}" for s in veredito.mute)
    assert mudos == [], "silêncio sem `silêncio-deliberado:` no dinheiro do shop\n" + "\n".join(mudos)


def test_storefront_fora_da_concierge_sem_silencio_sem_marcador():
    """No storefront, fora da Concierge (estacionada), nenhum silêncio sem marcador, nem de retorno padrão (DEV-2026-1216)."""
    raiz = _SCRIPT.parents[1]
    mudos = []
    for arquivo in sorted((raiz / "shopman/storefront").rglob("*.py")):
        caminho = arquivo.relative_to(raiz).as_posix()
        if caminho.startswith("shopman/storefront/concierge") or not check_silent_swallow.is_production_python(caminho):
            continue
        veredito = check_silent_swallow.scan_file(raiz, caminho)
        if veredito is not None:
            mudos.extend(f"{s.path}:{s.line} ({s.kind}) {s.snippet}" for s in veredito.mute)
    assert mudos == [], "silêncio sem `silêncio-deliberado:` no storefront\n" + "\n".join(mudos)


#: Apps Nuxt já zerados na mesma régua. O app entra quando a onda dele zerar;
#: falta `orders-nuxt`, que tem frente própria.
K2_SUPERFICIES_ZERADAS = (
    "surfaces/storefront-nuxt",
    "surfaces/production-nuxt",
    "surfaces/kds-nuxt",
    "surfaces/marketing-nuxt",
    "surfaces/bi-nuxt",
    "surfaces/purchase-nuxt",
    "surfaces/hub-nuxt",
    "surfaces/operator-kit",
    "surfaces/pos-nuxt",
    "surfaces/orders-nuxt",
)

#: Pastas de dependência e de build: varrê-las é lento e não é fonte.
_PASTAS_FORA = frozenset({"node_modules", ".nuxt", ".output", "dist", ".cache", "coverage"})


def _fontes_da_superficie(raiz: Path, pasta: str):
    for atual, subpastas, arquivos in os.walk(raiz / pasta):
        subpastas[:] = sorted(p for p in subpastas if p not in _PASTAS_FORA)
        for nome in sorted(arquivos):
            caminho = (Path(atual) / nome).relative_to(raiz).as_posix()
            if check_silent_swallow.is_production_surface(caminho):
                yield caminho


def test_superficies_sem_engolimento_mudo_sem_marcador():
    """Toda falha engolida nos apps zerados aparece na tela ou diz por que se cala."""
    raiz = _SCRIPT.parents[1]
    mudos = []
    for pasta in K2_SUPERFICIES_ZERADAS:
        for caminho in _fontes_da_superficie(raiz, pasta):
            veredito = check_silent_swallow.scan_file(raiz, caminho)
            if veredito is not None:
                mudos.extend(f"{s.path}:{s.line} ({s.kind}) {s.snippet}" for s in veredito.mute)
    assert mudos == [], "engolimento mudo sem `silêncio-deliberado:`\n" + "\n".join(mudos)


# ---------------------------------------------------------------------------
# K2: nas telas, o `catch` que só devolve um padrão também é silêncio (#3918)
# ---------------------------------------------------------------------------

_PADRAO_SCRIPT = _SCRIPT.with_name("check_surface_default_return.py")


def _regra_do_padrao():
    """O scanner do `catch` que só devolve um padrão (`scripts/check_surface_default_return.py`)."""
    assert _PADRAO_SCRIPT.is_file(), "as superfícies não contam o `catch` que só devolve um padrão"
    spec = importlib.util.spec_from_file_location("check_surface_default_return", _PADRAO_SCRIPT)
    modulo = importlib.util.module_from_spec(spec)
    sys.modules["check_surface_default_return"] = modulo
    spec.loader.exec_module(modulo)
    return modulo


@pytest.mark.parametrize(
    ("fonte", "sitios"),
    [
        ("try { a() } catch { return null }", 1),
        ("try { a() } catch (e) { return false; }", 1),
        ("try {\n  a()\n} catch {\n  return []\n}", 1),
        ("try { a() } catch { return {} }", 1),
        ("try { a() } catch { return '' }", 1),
        ("try { a() } catch { return }", 1),
        ("const x = await f().catch(() => false)", 1),
        ("const x = await f().catch(() => [])", 1),
        ("const x = await f().catch(() => ({}))", 1),
        ("const x = await f().catch(e => 0)", 1),
        ("try { await load() } catch { return 1e3 }", 1),
        ("const v = `${await load().catch(() => false)}`", 1),
        # string e comentário não são código
        ("const s = 'catch { return null }'", 0),
        ("// try { a() } catch { return null }", 0),
        # regex literal é texto: não abre comentário nem string, nem conta como catch
        ("const re = /[/*]/; try { await load() } catch { return null }", 1),
        ("const matcher = () => /[/*]/; try { await load() } catch { return null }", 1),
        ("const matcher = () => /* barras */ /[/*]/; try { await load() } catch { return null }", 1),
        # aspa solta num texto do template não apaga o código das linhas seguintes
        ("<p>Copo d'água</p>\n<script>\ntry { a() } catch { return null }\n</script>", 1),
        ('const re = /"/; try { a() } catch { return null }', 1),
        ("const pattern = /catch { return null }/", 0),
        ("const x = a / b; try { a() } catch { return null }", 1),
        # o que não é só devolver um padrão
        ("try { a() } catch (e) { toast(e); return null }", 0),
        ("try { a() } catch { return fallbackFrom(cache) }", 0),
        ("const x = await f().catch(() => fallback)", 0),
        # o mudo clássico é do gate, não desta regra
        ("const x = await f().catch(() => null)", 0),
        # silêncio declarado
        ("try { a() } catch { return null } // silêncio-deliberado: storage negado, nasce vazio", 0),
        ("// silêncio-deliberado: corpo ilegível\nconst x = await f().catch(() => [])", 0),
    ],
)
def test_catch_que_so_devolve_padrao_conta_como_silencio(fonte, sitios):
    assert len(_regra_do_padrao().scan_source(fonte)) == sitios


def test_padrao_no_vue_so_o_script_e_codigo():
    """No `.vue`, texto e atributo do `<template>` não são JavaScript; o `<script>` é."""
    fonte = (
        '<template>\n<div title="texto\ncatch { return null }\n">Copo d\'água</div>\n</template>\n'
        "<script setup lang=\"ts\">\ntry { a() } catch { return null }\n</script>\n"
    )
    assert [linha for linha, _ in _regra_do_padrao().scan_source(fonte, vue=True)] == [7]
    generico = '<script setup lang="ts" generic="T extends Record<string, any>">try { a() } catch { return null }</script>'
    assert len(_regra_do_padrao().scan_source(generico, vue=True)) == 1
    comentado = "<template><!-- <script>try { a() } catch { return null }</script> --></template>"
    assert _regra_do_padrao().scan_source(comentado, vue=True) == []


def test_base_do_padrao_reprova_sitio_novo_e_sitio_que_sumiu():
    regra = _regra_do_padrao()
    base = {"surfaces/x-nuxt": {"surfaces/x-nuxt/app/a.ts": 2}}
    assert regra.compare({"surfaces/x-nuxt": {"surfaces/x-nuxt/app/a.ts": 2}}, base) == []
    novo = regra.compare({"surfaces/x-nuxt": {"surfaces/x-nuxt/app/a.ts": 2, "surfaces/x-nuxt/app/b.ts": 1}}, base)
    assert [e.split(":")[0] for e in novo] == ["novo"]
    sumiu = regra.compare({"surfaces/x-nuxt": {"surfaces/x-nuxt/app/a.ts": 1}}, base)
    assert [e.split(":")[0] for e in sumiu] == ["encolheu"]


def test_superficies_catch_que_devolve_padrao_so_encolhe():
    """Os apps zerados não ganham `catch` que só devolve padrão; a base deles só encolhe."""
    regra = _regra_do_padrao()
    base = regra.load_baseline()
    assert sorted(base) == sorted(K2_SUPERFICIES_ZERADAS), "a base cobre exatamente os apps zerados"
    assert regra.compare(regra.measure(_SCRIPT.parents[1], list(base)), base) == []


#: Campanha, marketing e sinais da vitrine do shop zeraram a base do K2
#: (DEV-2026-1229): aqui nenhum silêncio fica sem marcador.
K2_SHOP_CAMPANHA_MARKETING = (
    "shopman/shop/adapters/marketing_delivery_google.py",
    "shopman/shop/adapters/marketing_delivery_http.py",
    "shopman/shop/adapters/marketing_delivery_meta.py",
    "shopman/shop/adapters/marketing_delivery_tiktok.py",
    "shopman/shop/adapters/marketing_delivery_whatsapp.py",
    "shopman/shop/handlers/campaign.py",
    "shopman/shop/services/audience.py",
    "shopman/shop/services/campaign.py",
    "shopman/shop/services/campaign_schedule.py",
    "shopman/shop/services/copy_assist.py",
    "shopman/shop/services/experience.py",
    "shopman/shop/services/fomo.py",
    "shopman/shop/services/google_store_review.py",
    "shopman/shop/services/ip_location.py",
    "shopman/shop/services/marketing_delivery_worker.py",
    "shopman/shop/services/marketing_google_post.py",
    "shopman/shop/services/marketing_media_probe.py",
    "shopman/shop/services/marketing_outbox.py",
    "shopman/shop/services/marketing_security.py",
    "shopman/shop/services/marketing_time.py",
    "shopman/shop/services/marketing_transitions.py",
    "shopman/shop/services/marketing_url_policy.py",
    "shopman/shop/services/marketing_wave_selector.py",
    "shopman/shop/services/social_publish_rules.py",
)


def test_campanha_e_marketing_do_shop_sem_silencio_sem_marcador():
    """Campanha, marketing e sinais da vitrine: toda falha engolida grita ou diz por que se cala (DEV-2026-1229)."""
    raiz = _SCRIPT.parents[1]
    mudos = []
    for caminho in K2_SHOP_CAMPANHA_MARKETING:
        veredito = check_silent_swallow.scan_file(raiz, caminho)
        assert veredito is not None, caminho
        mudos.extend(f"{s.path}:{s.line} ({s.kind}) {s.snippet}" for s in veredito.mute)
    assert mudos == [], "silêncio sem `silêncio-deliberado:` em campanha e marketing do shop\n" + "\n".join(mudos)


#: Disponibilidade, calendário, cliente e acesso, catálogo e receita do shop
#: zeraram a base do K2 (DEV-2026-1228): aqui nenhum silêncio fica sem marcador.
K2_SHOP_CATALOGO_CALENDARIO_ACESSO = (
    "shopman/shop/adapters/baskets.py",
    "shopman/shop/adapters/catalog.py",
    "shopman/shop/adapters/cost.py",
    "shopman/shop/adapters/demand.py",
    "shopman/shop/adapters/episodes.py",
    "shopman/shop/handlers/listing_mirror.py",
    "shopman/shop/handlers/staging_autopilot.py",
    "shopman/shop/services/access.py",
    "shopman/shop/services/attributes.py",
    "shopman/shop/services/auth.py",
    "shopman/shop/services/availability.py",
    "shopman/shop/services/availability_copy.py",
    "shopman/shop/services/business_calendar.py",
    "shopman/shop/services/customer.py",
    "shopman/shop/services/customer_sign_in.py",
    "shopman/shop/services/derived_provenance.py",
    "shopman/shop/services/devices.py",
    "shopman/shop/services/dietary_from_recipe.py",
    "shopman/shop/services/display_catalog.py",
    "shopman/shop/services/holiday_calendar.py",
    "shopman/shop/services/kds_alerts.py",
    "shopman/shop/services/lead_time.py",
    "shopman/shop/services/nutrition_from_recipe.py",
    "shopman/shop/services/product_readiness.py",
    "shopman/shop/services/promotions.py",
    "shopman/shop/services/unit_weight_from_recipe.py",
)


def test_catalogo_calendario_e_acesso_do_shop_sem_silencio_sem_marcador():
    """Disponibilidade, calendário, acesso, catálogo e receita: toda falha engolida grita ou diz por que se cala (DEV-2026-1228)."""
    raiz = _SCRIPT.parents[1]
    mudos = []
    for caminho in K2_SHOP_CATALOGO_CALENDARIO_ACESSO:
        veredito = check_silent_swallow.scan_file(raiz, caminho)
        assert veredito is not None, caminho
        mudos.extend(f"{s.path}:{s.line} ({s.kind}) {s.snippet}" for s in veredito.mute)
    assert mudos == [], "silêncio sem `silêncio-deliberado:` em catálogo, calendário e acesso do shop\n" + "\n".join(mudos)


#: Fila de espera, iFood, entrega e notificação do shop zeraram a base do K2
#: (DEV-2026-1225): aqui nenhum silêncio fica sem marcador, nem o de retorno padrão.
K2_SHOP_FILA_IFOOD_ENTREGA_AVISO = (
    "shopman/shop/adapters/_notification_templates.py",
    "shopman/shop/adapters/_sms.py",
    "shopman/shop/adapters/catalog_projection_ifood.py",
    "shopman/shop/adapters/courier_machine.py",
    "shopman/shop/adapters/courier_own_fleet.py",
    "shopman/shop/adapters/notification_email.py",
    "shopman/shop/adapters/notification_whatsapp.py",
    "shopman/shop/handlers/courier_sync.py",
    "shopman/shop/services/courier.py",
    "shopman/shop/services/courier_position.py",
    "shopman/shop/services/customer_notice.py",
    "shopman/shop/services/delivery_distance.py",
    "shopman/shop/services/dispatch_handoff.py",
    "shopman/shop/services/geocoding.py",
    "shopman/shop/services/ifood_accept_sync.py",
    "shopman/shop/services/ifood_events.py",
    "shopman/shop/services/ifood_evidence.py",
    "shopman/shop/services/ifood_handshake.py",
    "shopman/shop/services/ifood_merchant.py",
    "shopman/shop/services/ifood_orders.py",
    "shopman/shop/services/ifood_review.py",
    "shopman/shop/services/ifood_schedule.py",
    "shopman/shop/services/notification.py",
    "shopman/shop/services/own_fleet.py",
    "shopman/shop/services/phone_confirmation.py",
    "shopman/shop/services/push_endpoints.py",
    "shopman/shop/services/ride_plan.py",
    "shopman/shop/services/user_notifications.py",
    "shopman/shop/services/waitlist.py",
)


def test_fila_ifood_entrega_e_aviso_do_shop_sem_silencio_sem_marcador():
    """Fila de espera, iFood, entrega e notificação: toda falha engolida grita ou diz por que se cala (DEV-2026-1225)."""
    raiz = _SCRIPT.parents[1]
    mudos = []
    for caminho in K2_SHOP_FILA_IFOOD_ENTREGA_AVISO:
        veredito = check_silent_swallow.scan_file(raiz, caminho)
        assert veredito is not None, caminho
        mudos.extend(f"{s.path}:{s.line} ({s.kind}) {s.snippet}" for s in veredito.mute)
    assert mudos == [], "silêncio sem `silêncio-deliberado:` em fila, iFood, entrega e aviso do shop\n" + "\n".join(mudos)


#: Pedido e commit, fiscal, estoque e produção do shop zeraram a base do K2
#: (DEV-2026-1220): aqui nenhum silêncio fica sem marcador, nem o de retorno padrão.
K2_SHOP_PEDIDO_FISCAL_ESTOQUE = (
    "shopman/shop/adapters/fiscal_focusnfe.py",
    "shopman/shop/adapters/production.py",
    "shopman/shop/adapters/purchase_invoice_nfe.py",
    "shopman/shop/adapters/stock.py",
    "shopman/shop/handlers/_stock_receivers.py",
    "shopman/shop/handlers/confirmation.py",
    "shopman/shop/handlers/delivery_auto_complete.py",
    "shopman/shop/services/channel_switch.py",
    "shopman/shop/services/checkout_defaults.py",
    "shopman/shop/services/customer_orders.py",
    "shopman/shop/services/kitchen_eta.py",
    "shopman/shop/services/made_to_order.py",
    "shopman/shop/services/no_show.py",
    "shopman/shop/services/operator_orders.py",
    "shopman/shop/services/order_composition.py",
    "shopman/shop/services/order_edit.py",
    "shopman/shop/services/order_helpers.py",
    "shopman/shop/services/order_undo.py",
    "shopman/shop/services/order_view_link.py",
    "shopman/shop/services/package_opening.py",
    "shopman/shop/services/production.py",
    "shopman/shop/services/quality.py",
    "shopman/shop/services/recipe_bom.py",
    "shopman/shop/services/reschedule.py",
    "shopman/shop/services/running_low.py",
    "shopman/shop/services/sessions.py",
    "shopman/shop/services/stock.py",
)


def test_pedido_fiscal_e_estoque_do_shop_sem_silencio_sem_marcador():
    """Pedido, fiscal, estoque e produção do shop: toda falha engolida grita ou diz por que se cala (DEV-2026-1220)."""
    raiz = _SCRIPT.parents[1]
    mudos = []
    for caminho in K2_SHOP_PEDIDO_FISCAL_ESTOQUE:
        veredito = check_silent_swallow.scan_file(raiz, caminho)
        assert veredito is not None, caminho
        mudos.extend(f"{s.path}:{s.line} ({s.kind}) {s.snippet}" for s in veredito.mute)
    assert mudos == [], "silêncio sem `silêncio-deliberado:` em pedido, fiscal e estoque do shop\n" + "\n".join(mudos)



#: Pastas do shop fora de services/handlers/adapters que zeraram a base do K2
#: (DEV-2026-1230): aqui nenhum silêncio fica sem marcador.
K2_SHOP_PASTAS_ZERADAS = (
    "shopman/shop/admin",
    "shopman/shop/models",
    "shopman/shop/policies",
    "shopman/shop/projections",
    "shopman/shop/rules",
    "shopman/shop/templatetags",
    "shopman/shop/views",
    "shopman/shop/webhooks",
)


def test_projecoes_politicas_views_e_admin_do_shop_sem_silencio_sem_marcador():
    """Projeções, políticas, regras, views, webhooks e Admin do shop: toda falha engolida grita ou diz por que se cala (DEV-2026-1230)."""
    raiz = _SCRIPT.parents[1]
    mudos = []
    for pasta in K2_SHOP_PASTAS_ZERADAS:
        for arquivo in sorted((raiz / pasta).rglob("*.py")):
            caminho = arquivo.relative_to(raiz).as_posix()
            if not check_silent_swallow.is_production_python(caminho):
                continue
            veredito = check_silent_swallow.scan_file(raiz, caminho)
            if veredito is not None:
                mudos.extend(f"{s.path}:{s.line} ({s.kind}) {s.snippet}" for s in veredito.mute)
    assert mudos == [], "silêncio sem `silêncio-deliberado:` fora de services/handlers/adapters do shop\n" + "\n".join(mudos)
