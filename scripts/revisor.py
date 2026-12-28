#!/usr/bin/env python3
"""Revisor por máquina do esquema Chefe, Revisor e Executor (DEV-2026-165, passo I4).

Spec: `docs/plans/ESQUEMA-CHEFE-REVISOR-EXECUTOR.md` §3.5 e §8. Princípio 1: quem escreve
não aprova, nem pelo mesmo modelo.

    python3 scripts/revisor.py rodar --pr N [--revisor deepseek|codex|opus] [--spec arq] [--sem-publicar]
                                  [--cego --saida <dir>]   # teste da §8: sem .git, nunca publica
    python3 scripts/revisor.py medir --pr N      # roda o teste dos achados que deixaram o status pendente
    python3 scripts/revisor.py veredito --pr N --arquivo <json>   # também o da revisão interina
    python3 scripts/revisor.py checar --pr N     # a T4, que o `make ready` e a fila leem

`rodar` revisa numa cópia por `git archive` do head (`.revisor/diff.patch`, `spec.md` e `ordem.md`, o corpo
de `.claude/agents/revisor.md`), sem o corpo do PR nem a conversa do executor. Nada sai além do diff, da spec e
do repositório público (§8): ambiente mínimo, e DeepSeek e Codex sob `sandbox-exec`. `veredito` recusa árvore
que não é a do head atual. CLIs conferidos pelo `--help` em 03/12/2026: `dsh` 0.2.2-rc.1,
`codex-cli` 0.171.0-alpha.13.2, Claude Code 2.1.207. Quem revisa e com que modelo vem de `revisor.json`: a
`ordem` é a cadeia de reserva (o que cai passa ao próximo) e `modelos` fixa o modelo de cada CLI.
Códigos de saída: 0 APROVA ou ok, 1 REPROVA, pendente de medição ou T4 recusa, 2 erro de uso ou revisor fora (às cegas, ou frente
que não se determina), 3 resposta inválida duas vezes ou todos da cadeia fora (pedido de revisão interina gravado).
Saída sem veredito diz o motivo e, fora do `--sem-publicar` e do `--cego`, marca o status `revisor` failure com ele (#5262).
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import datetime as dt
import fcntl
import getpass
import hashlib
import io
import json
import os
import posixpath
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))
from check_commitments import (  # noqa: E402
    COMMITMENT_LINE_RE,
    IMPLANTACAO,
    REF_RE,
    TASK_LINE_RE,
    isencao,
    matches_scope,
    tarefa_do_pr,
)
from check_frentes import (  # noqa: E402
    FRENTES_DIR,
    LEDGER_DIR,
    cabecalho,
    caminho_pendente,
    carregar_frentes,
    trilho_rapido_vigente,
)

_ORIGIN_RE = re.compile(r"(?:https://github\.com/|git@github\.com:)([\w.-]+)/([\w.-]+?)(?:\.git)?/?")


def _origin_slug() -> str | None:
    """O `origin` deste checkout, ou ``None`` se ele não existe ou não é GitHub (o `--help` num recorte)."""
    try:
        feito = subprocess.run(["git", "remote", "get-url", "origin"], cwd=ROOT, capture_output=True, text=True, check=False)
    except OSError:
        return None
    achado = _ORIGIN_RE.fullmatch(feito.stdout.strip()) if feito.returncode == 0 else None
    return f"{achado.group(1)}/{achado.group(2)}" if achado else None


_REPO_SLUG: str | None = _origin_slug()  # resolvido uma vez, onde o módulo sobe; o dublê do teste não o alcança


def repo_slug() -> str:
    """owner/name do `origin` deste checkout: nenhum repositório fixo no código."""
    global _REPO_SLUG
    if _REPO_SLUG is None:
        _REPO_SLUG = _origin_slug()
        if _REPO_SLUG is None:
            raise RuntimeError("o origin não é https://github.com/<dono>/<nome> nem git@github.com:<dono>/<nome>")
    return _REPO_SLUG

CONFIG = SCRIPTS / "revisor.json"
SCHEMA = SCRIPTS / "revisor.schema.json"
ORDEM = Path(".claude/agents/revisor.md")
SPEC = Path("docs/plans/ESQUEMA-CHEFE-REVISOR-EXECUTOR.md")
SAIDA = Path.home() / ".shopman-revisor"
CONTEXTO = "revisor"
REVISORES = ("deepseek", "codex", "opus")
DSH = "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh"
CODEX = "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"
SANDBOX = "/usr/bin/sandbox-exec"
SEGREDOS_DE_CASA = (".ssh", ".config/gh", "Library/Keychains", ".aws", ".netrc", ".npmrc", ".pypirc", ".docker",
                    ".gnupg", ".kube", ".zsh_history", ".bash_history")  # relativos a ~, ilegíveis ao revisor
ESTADOS = (".codex", ".dsh", ".claude")  # login e histórico de cada CLI: um revisor não lê o do outro
ESTADO = {"deepseek": ".dsh", "codex": ".codex"}  # os externos, que rodam sob o sandbox
# O que cada CLI grava no estado (medido em 04/12/2026); config e plugins, que rodam depois fora do sandbox, não
GRAVA = {".dsh": r"((sessions|storages|logs|cache)(/|$)|profiles/headless/cordis\.yml$)",  # refeito a cada boot
         ".codex": r"((\.?tmp|cache|shell_snapshots|[a-z-]+-locks)(/|$)|[^/]+\.sqlite(-wal|-shm)?$"
                   r"|(installation_id|auth\.json|\.auth-[A-Za-z0-9]+|[^/]+\.lock|session_index\.jsonl|models_cache[^/]*\.json)$)"}
HISTORICO = {".dsh": r"(\.credentials\.yaml$|sessions(/|$))",  # histórico e credencial que não usa aqui (a chave vem no env)
             ".codex": r"(((archived_)?sessions|memories|attachments)(/|$)|[^/]*history[^/]*$)"}
LIMITE_SEGUNDOS = 1800
LIMITE_TRAVA = 900  # quanto uma chamada ao Codex espera a outra; no prazo, segue pela reserva (#4638)
LIMITE_PENDENTE = 600  # por rodada de pytest do aceite pendente
SISTEMA = ("/bin", "/usr", "/System", "/dev", "/private/etc/apache2", "/private/var/db/timezone")  # medido em 04/12/2026
LINHAS_DO_ERRO = 12  # do fim do stderr: o motivo de um CLI que cai vem depois dos avisos
MARCA_CEGO = " (às cegas)"  # sufixo de `revisor` no JSON do `rodar --cego`; o `veredito` o recusa


class Indisponivel(Exception):
    """O revisor não respondeu: CLI ausente, sem login ou fora do ar."""


class Ocupado(Indisponivel):
    """Outra chamada ao Codex nesta máquina segurou a trava além do prazo: segue a reserva, sem aviso ao dono."""


class TodosFora(Indisponivel):
    """Caiu toda a cadeia da `ordem`: a revisão fica com o Chefe, interina."""


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout.strip()


# ── Validação (o esquema mora em revisor.schema.json; aqui só o subconjunto que ele usa) ──


def _esquema(valor, esq: dict, onde: str = "$") -> list[str]:
    tipos = {"object": dict, "array": list, "string": str, "integer": int}
    tipo = esq.get("type")
    if tipo and (not isinstance(valor, tipos[tipo]) or (tipo == "integer" and isinstance(valor, bool))):
        return [f"{onde}: esperado {tipo}"]
    erros = [f"{onde}: {valor!r} fora de {esq['enum']}"] if "enum" in esq and valor not in esq["enum"] else []
    if tipo == "object":
        props = esq.get("properties", {})
        erros += [f"{onde}: falta '{k}'" for k in esq.get("required", []) if k not in valor]
        if esq.get("additionalProperties") is False:
            erros += [f"{onde}: campo inesperado '{k}'" for k in valor if k not in props]
        for chave, sub in props.items():
            erros += _esquema(valor[chave], sub, f"{onde}.{chave}") if chave in valor else []
    if tipo == "array":
        if len(valor) > esq.get("maxItems", len(valor)):
            erros.append(f"{onde}: {len(valor)} itens, o máximo é {esq['maxItems']}")
        for i, item in enumerate(valor):
            erros += _esquema(item, esq.get("items", {}), f"{onde}[{i}]")
    return erros


def sem_medido(dado: object) -> object:
    """O registro sem `medido` e `rebaixado`: são da máquina, o que o modelo põe neles se descarta."""
    if not (isinstance(dado, dict) and isinstance(dado.get("achados"), list)):
        return dado
    return {**dado, "achados": [{k: v for k, v in a.items() if k not in ("medido", "rebaixado")} if isinstance(a, dict) else a
                                for a in dado["achados"]]}


def validar(dado: object, *, pr: int | None = None, arvore: str | None = None) -> list[str]:
    """Erros do veredito: esquema da §3.5, PR e árvore esperados. O veredito é da máquina (`reprova`), não do modelo."""
    erros = _esquema(sem_medido(dado), json.loads(SCHEMA.read_text(encoding="utf-8")))
    if erros:
        return erros
    if pr is not None and dado["pr"] != pr:
        erros.append(f"'pr' {dado['pr']} diferente do PR #{pr}")
    if arvore is not None and dado["arvore"] != arvore:
        erros.append(f"'arvore' {dado['arvore'][:12]} diferente da árvore do head {arvore[:12]}")
    return erros


def extrair_json(texto: str) -> object:
    """O objeto JSON da resposta: inteira, num bloco ```json ou entre a primeira { e a última }."""
    texto = texto.strip()
    bloco = re.search(r"```(?:json)?\s*(\{.*\})\s*```", texto, re.DOTALL)
    for candidato in (texto, bloco.group(1) if bloco else "", texto[texto.find("{"): texto.rfind("}") + 1]):
        try:
            return json.loads(candidato)
        except ValueError:
            continue
    raise ValueError("a resposta não traz um objeto JSON")


# ── Escolha do revisor (princípio 1 por modelo) ──


def configuracao() -> dict:
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def cadeia(ordem: list[str], primeiro: str | None, executor: str | None) -> tuple[list[str], str | None]:
    """Quem revisa, em ordem: o `--revisor` na frente e o resto da `ordem` de reserva; nunca o modelo que executou."""
    nomes = list(dict.fromkeys([*([primeiro] if primeiro else []), *ordem]))
    if executor not in nomes:
        return nomes, None
    return [n for n in nomes if n != executor], f"a tarefa foi executada por {executor}: {executor} não revisa (princípio 1 por modelo)"


# ── Spec que o revisor recebe ──


def spec_implantacao(texto: str, passo: str) -> str:
    """O trecho da §10 do passo (linha da tabela) e as travas da §5 que ele implanta."""
    linhas = texto.splitlines()
    row = [linha for linha in linhas if linha.startswith(f"| {passo} |")]
    travas = [linha for linha in linhas if re.match(r"\| T\d+ \|", linha) and linha.rstrip().endswith(f"| {passo} |")]
    return (f"# {IMPLANTACAO}, passo {passo} ({SPEC} §10)\n\n" + "\n".join(row)
            + ("\n\n## Travas deste passo (§5)\n\n" + "\n".join(travas) if travas else "") + "\n")


def spec_do_pr(copia: Path, titulo: str, corpo: str, rapidas: frozenset[str] = frozenset()) -> tuple[str, str | None]:
    """(texto da spec, modelo do executor) a partir de `Compromisso:` e `Tarefa:` do corpo."""
    compromisso = COMMITMENT_LINE_RE.search(corpo)
    refs = REF_RE.findall(compromisso.group("value")) if compromisso else []
    if IMPLANTACAO in refs:
        passo = re.search(r"\b(I\d{1,2})\b", titulo) or re.search(r"\bpasso (I\d{1,2})\b", corpo)
        if not passo:
            raise ValueError(f"PR de {IMPLANTACAO} sem o passo (I<n>) no título: passe --spec")
        return spec_implantacao((copia / SPEC).read_text(encoding="utf-8"), passo.group(1)), None
    par = tarefa_do_pr(corpo, carregar_frentes(copia)[0], rapidas)  # a regra da T2: uma só
    if par is None:
        raise ValueError("o corpo do PR não cita frente aberta de docs/frentes/ com a 'Tarefa:': passe --spec")
    frente, tarefa = par
    texto = (copia / FRENTES_DIR / f"{frente.id}.md").read_text(encoding="utf-8")
    return f"# Tarefa {tarefa['n']} da frente {frente.id}\n\n{texto}", tarefa.get("modelo")


def lei_da_spec(spec: str | None, corpo: str, fonte: Path, rapidas: frozenset[str] = frozenset()) -> str:
    """A Constituição que entra na ordem: com `--spec`, a seção `## Constituição` do arquivo até o próximo `## `;
    com a ficha do PR, `brief.constituicao` do campo da ficha da `fonte` (a do `origin/main`, a mesma da spec) e da
    lei de ROOT, o checkout que roda o revisor, nunca os da cópia do PR. ROOT atrás do `main`, sem a ficha, não muda
    nada: o campo vem da `fonte`, e a citação que a lei de ROOT não abre deixa o revisor fora (#4265)."""
    if spec is not None:
        achou = re.search(r"^## Constituição[ \t]*\n(.*?)(?=^## |\Z)", spec, re.MULTILINE | re.DOTALL)
        return f"\n{achou.group(1).strip()}\n" if achou else ""
    import brief  # aqui e não no topo: o `checar` roda no checkout parcial da fila (queue-guard.yml), sem brief.py

    par = tarefa_do_pr(corpo, carregar_frentes(fonte)[0], rapidas)
    if par is None:
        return ""  # sem ficha determinada (PR de implantação): a spec não cita lei
    ficha = fonte / FRENTES_DIR / f"{par[0].id}.md"  # o campo da mesma ficha da spec (#4016)
    try:
        return brief.constituicao(cabecalho(ficha.read_text(encoding="utf-8")).get("constituicao"), ROOT)
    except (OSError, ValueError, brief.BriefError) as exc:  # sem a lei em ROOT, a ordem não segue sem Constituição
        raise Indisponivel(f"Constituição da ficha: {exc}") from exc


def pendentes_do_pr(copia: Path, corpo: str, rapidas: frozenset[str] = frozenset()) -> list[str] | None:
    """Os pendentes que casam o `pode_tocar` da tarefa de aceite do PR; None se o PR não é de aceite."""
    par = tarefa_do_pr(corpo, carregar_frentes(copia)[0], rapidas)
    compromisso = COMMITMENT_LINE_RE.search(corpo)
    citadas = [r for r in REF_RE.findall(compromisso.group("value") if compromisso else "")
               if (copia / FRENTES_DIR / f"{r}.md").exists()]
    if par is None and (citadas or TASK_LINE_RE.search(corpo)):  # cita frente ou tarefa: tem de se determinar
        raise Indisponivel(f"o PR cita {', '.join(citadas) or 'uma Tarefa:'}, mas a frente e a tarefa não se determinam")
    if par is None or par[1].get("papel") != "aceite":
        return None
    frente, tarefa = par
    pendentes = [caminho_pendente(f) for f in frente.aceite if matches_scope(caminho_pendente(f), tarefa["pode_tocar"])]
    if not pendentes:
        raise Indisponivel(f"tarefa de aceite {tarefa['n']} de {frente.id} sem pendente no pode_tocar")
    return pendentes


def ordem_do_revisor(root: Path = ROOT) -> str:
    """O corpo de `.claude/agents/revisor.md`, sem o frontmatter: a mesma ordem do agente."""
    texto = (root / ORDEM).read_text(encoding="utf-8")
    return texto.split("---", 2)[2].strip() + "\n" if texto.startswith("---") else texto


# ── A cópia descartável e a chamada ──


def no_repositorio(root: Path, *shas: str) -> None:
    """Garante os commits localmente (sem `--depth`: raso corta o histórico das worktrees)."""
    for sha in shas:
        if run(["git", "cat-file", "-e", f"{sha}^{{commit}}"], cwd=root).returncode:
            run(["git", "fetch", "-q", "--no-tags", "origin", sha], cwd=root, check=True)


def _fora_de_checkout() -> str:
    """Um diretório temporário sem `.git` acima: o TMPDIR pode morar dentro de um checkout."""
    base = next((d for d in (tempfile.gettempdir(), "/tmp") if run(["git", "-C", d, "rev-parse"]).returncode), None)
    if base is None:
        raise Indisponivel("nenhum diretório temporário fora de um repositório git para a cópia")
    return base


BUSCA_FALHOU = "a busca do main falhou (git fetch origin main): a ficha em vigor não se confere; rode de novo com a rede"


@contextlib.contextmanager
def frentes_do_main(root: Path | None = None):
    """As frentes e o ledger do `origin/main` numa pasta própria, apagada ao sair (DEV-2026-212, #4016): a frente, a
    tarefa e a spec do revisor são as da ficha em vigor, a mesma da árvore de merge da CI, e não as da cópia do head,
    que pode ter nascido antes da ficha ou de uma correção dela. Sem a busca, o `origin/main` que houver pode ser
    velho: o revisor fica fora (saída 2) e diz por quê, em vez de julgar pela ficha de antes (#4265)."""
    root = root or ROOT  # na hora da chamada: o ROOT de quem chama, não o da importação
    busca = run(["git", "fetch", "-q", "--no-tags", "origin", "main"], cwd=root)
    if busca.returncode:
        raise Indisponivel(BUSCA_FALHOU)  # sem o stderr do git: a URL do remoto pode levar credencial
    pasta = Path(tempfile.mkdtemp(prefix="shopman-revisor-main-", dir=_fora_de_checkout()))
    try:
        tar = subprocess.run(["git", "archive", "--format=tar", "origin/main", str(FRENTES_DIR), str(LEDGER_DIR)],
                             cwd=root, capture_output=True)
        if tar.returncode:
            raise Indisponivel(f"as frentes do origin/main não se leem: {tar.stderr.decode(errors='replace').strip()[:160]}")
        with tarfile.open(fileobj=io.BytesIO(tar.stdout)) as arq:
            arq.extractall(pasta, filter="data")
        yield pasta
    finally:
        shutil.rmtree(pasta, ignore_errors=True)


def frentes_do_pr(corpo: str, fichas: dict | None, rapidas: frozenset[str] = frozenset()):
    """De onde vêm as frentes do PR: do `origin/main` quando o corpo cita uma `Tarefa:` (fora da auditoria e do trilho
    rápido, cuja ficha entra no próprio PR e só existe na cópia); senão quem chama usa a cópia, como antes."""
    return frentes_do_main() if not fichas and not rapidas and TASK_LINE_RE.search(corpo) else contextlib.nullcontext()


def na_copia(root: Path, head: str, chamar):
    """Chama `chamar(copia)` numa cópia descartável no `head`, com a pasta `.revisor/` criada; a
    cópia some ao fim, até em erro. Sempre só a árvore do head (`git archive`): sem `.git`,
    histórico, refs, remotes nem caminho de volta ao checkout principal, onde mora o `.env`."""
    pasta = Path(tempfile.mkdtemp(prefix="shopman-revisor-", dir=_fora_de_checkout()))
    copia = pasta / "copia"
    try:
        copia.mkdir()
        tar = subprocess.run(["git", "archive", "--format=tar", head], cwd=root, check=True, capture_output=True).stdout
        with tarfile.open(fileobj=io.BytesIO(tar)) as arq:
            arq.extractall(copia, filter="data")
        (copia / ".revisor").mkdir()
        return chamar(copia)
    finally:
        shutil.rmtree(pasta, ignore_errors=True)


# ── O que o revisor externo vê: ambiente mínimo e leitura restrita (§8: segredo não sai) ──


def ambiente_minimo(tmp: Path, chave: str | None = None, usuario: bool = False) -> dict[str, str]:
    """Todo o ambiente de um revisor (só o `dsh` leva chave, só o Claude leva `USER`: sem ele o login do
    Keychain não se acha): nada de `os.environ`, onde moram os tokens."""
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(Path.home()), "TMPDIR": str(tmp),
            "LANG": os.environ.get("LANG", "en_US.UTF-8"), **({"DEEPSEEK_API_KEY": chave} if chave else {}),
            **({"USER": os.environ.get("USER") or getpass.getuser()} if usuario else {})}


def cli_do_claude() -> str:
    """O CLI da sessão (`CLAUDE_CODE_EXECPATH`, novo o bastante para o modelo) se é executável; senão o `claude` do PATH."""
    caminho = os.environ.get("CLAUDE_CODE_EXECPATH", "")
    return os.path.abspath(caminho) if caminho and os.path.isfile(caminho) and os.access(caminho, os.X_OK) else "claude"


def _sbpl(caminho: Path | str) -> str:  # aspas e barras escapadas como a SBPL lê
    return json.dumps(str(caminho))


def checkouts(root: Path = ROOT) -> list[Path]:  # o principal primeiro, depois as worktrees
    saida = run(["git", "worktree", "list", "--porcelain"], cwd=root).stdout
    return [Path(linha[9:]).resolve() for linha in saida.splitlines() if linha.startswith("worktree ")] or [root.resolve()]


def perfil_sandbox(copia: Path, estado: str | None, root: Path = ROOT) -> str:
    """Perfil do `sandbox-exec` (§8). Na SBPL vale a última regra que casa: cada liberação vem
    depois da negação que ela fura; o cache do usuário é gravável porque a rede do macOS grava nele.
    Sem `estado`, o do pytest do aceite pendente (código do PR): sem rede e sem ler nada da casa."""
    casa, pastas = Path.home().resolve(), checkouts(root)
    cache = run(["getconf", "DARWIN_USER_CACHE_DIR"]).stdout.strip()
    negar = [f"(subpath {_sbpl(p)})" for p in pastas]
    negar += [f"(subpath {_sbpl(casa / p)})" for p in (*SEGREDOS_DE_CASA, *ESTADOS) if p != estado] if estado else [
        f"(subpath {_sbpl(casa)})"]
    gravar = [f"(subpath {_sbpl(p)})" for p in ("/dev", *([Path(cache).resolve()] if cache and estado else []))]
    prefixo = re.sub(r"([][.(){}*+?|^$])", r"\\\1", f"{casa}/{estado}/")
    gravar += [f'(regex #"^{prefixo}{GRAVA[estado]}")'] if estado else []
    acima = [p for p in pastas[0].parents if p.is_relative_to(casa)] if not estado else []  # o caminho até a .venv
    return "\n".join([
        "(version 1)", "(allow default)", *([] if estado else ["(deny network*)"]),
        "(deny file-read* " + " ".join(negar) + f" (prefix {_sbpl(casa / '.shopman')}))",
        "(deny file-write*)",
        "(allow file-write* " + " ".join(gravar) + ")",
        f"(allow file-read* (subpath {_sbpl(pastas[0] / '.venv')}))",
        *(f"(allow file-read-metadata (literal {_sbpl(p)}))" for p in (pastas[0], *acima)),  # o realpath do python da .venv
        r'(deny file-read* (regex #"/\.env[^/]*(/|$)"))',  # depois da .venv: nem lá um `.env` se lê
        *([f'(deny file-read* file-write* (regex #"^{prefixo}{HISTORICO[estado]}"))'] if estado else []),  # o `dsh` lista e grava só a desta cópia:
        *([f"(allow file-read* (require-all (subpath {_sbpl(casa / '.dsh/sessions')}) (vnode-type DIRECTORY)))", "(allow file-read* file-write* (subpath "
           + _sbpl(casa / ".dsh/sessions" / ("-" + str(copia.resolve()).replace("/", "-") + "--")) + "))"] if estado == ".dsh" else []),
        f"(allow file-read* file-write* (subpath {_sbpl(copia.resolve())}))",
        *([] if estado else [  # o pendente lê dado só na cópia, na .venv e no Python; `file-read-data` vence `file-read*`
            '(deny file-read-data (subpath "/"))', *(f"(allow file-read-data (literal {_sbpl(p)}))" for p in copia.resolve().parents),
            "(allow file-read-data " + " ".join([*(f"(subpath {_sbpl(p)})" for p in (*SISTEMA, pastas[0] / ".venv")),
                                                 *leitura_do_python(pastas[0] / ".venv/bin/python")]) + ")",
            r'(deny file-read-data (regex #"/\.env[^/]*(/|$)"))', f"(allow file-read-data (subpath {_sbpl(copia.resolve())}))"]),
    ]) + "\n"


def leitura_do_python(python: Path) -> list[str]:
    """Fora do sistema, o que o Python lê (filtros SBPL): o prefixo real e só o arquivo de cada biblioteca que ele carrega."""
    base = run([str(python), "-c", "import os, sys; print(os.path.realpath(sys.base_prefix))"], env={}).stdout.strip()
    if not base:
        raise Indisponivel(f"{python} não diz o próprio prefixo")
    binarios = [str(p) for p in (Path(base) / "Python", *Path(base).glob("lib/python*/lib-dynload/*.so")) if p.exists()]
    libs = {linha.split()[0] for linha in run(["otool", "-L", *binarios]).stdout.splitlines() if linha.startswith("\t/")}
    reais = {Path(os.path.realpath(lib)) for lib in libs if not lib.startswith(("/usr/lib/", "/System/")) and Path(lib).exists()}
    return [f"(subpath {_sbpl(base)})", *(f"(literal {_sbpl(lib)})" for lib in sorted(reais) if not lib.is_relative_to(base))]


def chave_deepseek() -> str | None:
    """`DEEPSEEK_API_KEY` do ambiente; senão `refs.DEEPSEEK_API_KEY` de `~/.dsh/.credentials.yaml`
    (o modo sem tela do `dsh` não lê essa referência). YAML de dois níveis, só stdlib."""
    if valor := os.environ.get("DEEPSEEK_API_KEY"):
        return valor
    try:
        linhas = (Path.home() / ".dsh" / ".credentials.yaml").read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    em_refs = False
    for linha in linhas:
        if linha.strip() and not linha.lstrip().startswith("#"):
            if not linha[0].isspace():
                em_refs = linha.split("#")[0].strip() == "refs:"
            elif em_refs and (m := re.match(r"\s+DEEPSEEK_API_KEY:\s*(.*?)\s*$", linha)):
                bruto = m.group(1)
                entre_aspas = re.match(r"(['\"])(.*?)\1", bruto)  # com aspas, o valor é o de dentro
                return (entre_aspas.group(2) if entre_aspas else re.split(r"\s+#", bruto)[0].strip()) or None
    return None


def patch_do_dsh(copia: Path, modelo: str) -> Path:
    """O `dsh` não tem `--model`: o modelo vai num overlay do plugin `agent-default-model` (ele troca a config
    inteira, por isso leva `provider`), fora da cópia, onde o código do PR não o reescreve."""
    patch = copia.parent / "dsh-modelo.yml"
    patch.write_text("- id: agent-default-model\n  config:\n    provider: deepseek-official\n"
                     f"    model: {json.dumps(modelo)}\n", encoding="utf-8")  # string JSON é YAML válido
    return patch


TRAVA_CODEX = SAIDA / "codex.lock"  # uma por máquina: duas renovações do login ao mesmo tempo gastam o token de uso único


@contextlib.contextmanager
def trava_do_codex():
    """Uma chamada ao Codex por vez na máquina (#4638). O `flock` solta ao fechar, também se o processo morrer."""
    try:
        TRAVA_CODEX.parent.mkdir(parents=True, exist_ok=True)  # num HOME novo a SAIDA ainda não existe
        arquivo = open(TRAVA_CODEX, "a")  # noqa: SIM115 - fecha no `with` abaixo
    except OSError as exc:
        raise Indisponivel(f"codex: a trava {TRAVA_CODEX} não abriu: {exc}") from exc
    with arquivo:
        prazo, avisou = time.monotonic() + LIMITE_TRAVA, False
        while True:
            try:
                fcntl.flock(arquivo, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if not avisou:
                    print(f"ℹ️ codex: outra chamada ao Codex nesta máquina está em curso; espero a vez até {LIMITE_TRAVA} s",
                          file=sys.stderr)
                    avisou = True
                if time.monotonic() >= prazo:
                    raise Ocupado(f"codex: outra chamada ao Codex nesta máquina segurou a trava por mais de {LIMITE_TRAVA} s") from None
                time.sleep(1)
        yield


def chamar_revisor(revisor: str, copia: Path, pedido: str, medidas: dict | None = None) -> str:
    esquema = SCHEMA.read_text(encoding="utf-8")
    saida = copia / ".revisor" / "saida.json"
    esquema_na_copia = copia / ".revisor" / "esquema.json"  # o checkout é ilegível sob o sandbox
    estrito = json.loads(esquema)  # o modo estrito do codex exige toda propriedade em `required`: sem `modelo`
    estrito["properties"].pop("modelo", None)
    esquema_na_copia.write_text(json.dumps(estrito, ensure_ascii=False, indent=2) + "\n" if revisor == "codex" else esquema,
                                encoding="utf-8")
    modelo = configuracao().get("modelos", {}).get(revisor)  # o modelo medido no teste da §8, nunca o padrão do CLI
    if medidas is not None:
        medidas["modelo"] = modelo  # o que vai ao CLI é o que o veredito grava: uma fonte só
    fixar = {"deepseek": "--patch", "codex": "-m", "opus": "--model"}[revisor]
    fixado = [fixar, str(patch_do_dsh(copia, modelo)) if revisor == "deepseek" else modelo] if modelo else []
    # O macOS não aninha Seatbelt (`sandbox_apply: Operation not permitted`): quem confina é o nosso perfil.
    comandos = {
        "deepseek": [DSH, "--profile", "headless", *fixado, "--permission-mode", "danger-full-access",
                     "--approval-policy", "never", "-"],
        "codex": [CODEX, "exec", *fixado, "--dangerously-bypass-approvals-and-sandbox", "--skip-git-repo-check", "--ephemeral",
                  "-C", str(copia), "--output-schema", str(esquema_na_copia), "-o", str(saida), "-"],
        "opus": [cli_do_claude(), "-p", *fixado, "--output-format", "json",
                 "--json-schema", json.dumps(json.loads(esquema)), "--disallowedTools", "Edit", "Write", "NotebookEdit"],
    }
    tmp = copia / ".revisor" / "tmp"
    tmp.mkdir(exist_ok=True)
    chave = None
    if revisor == "deepseek":  # a chave vai só ao `dsh`: nunca ao codex nem ao opus
        if not (chave := chave_deepseek()):
            raise Indisponivel("deepseek: sem DEEPSEEK_API_KEY no ambiente nem em refs: de ~/.dsh/.credentials.yaml")
    comando = comandos[revisor]
    if revisor in ESTADO:
        if not Path(SANDBOX).exists():
            raise Indisponivel(f"{revisor}: sem {SANDBOX}, o revisor externo não roda sem leitura restrita")
        perfil = copia / ".revisor" / "perfil.sb"
        perfil.write_text(perfil_sandbox(copia, ESTADO[revisor]), encoding="utf-8")
        comando = [SANDBOX, "-f", str(perfil), *comando]
    with trava_do_codex() if revisor == "codex" else contextlib.nullcontext():
        try:
            proc = run(comando, cwd=copia, input=pedido, timeout=LIMITE_SEGUNDOS,
                       env={**ambiente_minimo(tmp, chave, usuario=revisor == "opus"), **npm_da_copia(tmp)})
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise Indisponivel(f"{revisor}: {exc}") from exc
    if proc.returncode:
        detalhe = (proc.stderr or proc.stdout).strip()
        if revisor == "opus":  # o erro do Claude vem no envelope do stdout; o stderr traz só o aviso de pasta
            with contextlib.suppress(ValueError, AttributeError):
                resultado = json.loads(proc.stdout).get("result")
                detalhe = resultado.strip() if isinstance(resultado, str) and resultado.strip() else detalhe
        detalhe = (detalhe.replace(chave, "***") if chave else detalhe).splitlines()  # apaga antes de cortar
        detalhe = "\n".join(detalhe[-LINHAS_DO_ERRO:])[-2000:]
        raise Indisponivel(f"{revisor} saiu com {proc.returncode}: {detalhe}")
    if revisor == "codex":
        return saida.read_text(encoding="utf-8") if saida.exists() else proc.stdout
    if revisor == "opus":
        envelope = json.loads(proc.stdout)
        if envelope.get("is_error"):
            raise Indisponivel(f"opus: {envelope.get('result')}")
        if medidas is not None:
            medidas["custo"] = envelope.get("total_cost_usd")
        estruturado = envelope.get("structured_output")
        return json.dumps(estruturado) if estruturado is not None else str(envelope.get("result", ""))
    return proc.stdout.replace(chave, "***") if chave else proc.stdout


def pedido(ordem: str, pr: int, arvore: str, revisor: str, erro: str = "") -> str:
    texto = (f"{ordem}\n## Este PR\n\n- `pr`: {pr}\n- `arvore`: {arvore}\n- `revisor`: {revisor}\n\n"
             "Você está numa cópia descartável da árvore do head do PR, sem `.git`. Rode o que precisar "
             f"(o tmp é `.revisor/tmp`; Python com as dependências: `PYTHONPATH=. {checkouts()[0] / '.venv/bin/python'}`), "
             "mas não corrija nada: nenhum arquivo do repositório muda. A spec "
             "está em `.revisor/spec.md`, o diff contra a base em `.revisor/diff.patch`, esta ordem "
             "em `.revisor/ordem.md`. Responda só o objeto JSON.\n")
    if erro:
        texto += f"\nA sua resposta anterior foi recusada pela validação: {erro}\nResponda de novo, só o JSON corrigido.\n"
    return texto


def revisar(revisor: str, copia: Path, ordem: str, pr: int, arvore: str, medidas: dict | None = None) -> dict:
    """Chama e valida; uma nova tentativa com o erro anexado. Inválida duas vezes: ValueError."""
    erro = ""
    for _ in range(2):
        if medidas is not None:
            medidas["revisor"] = revisor
        resposta = chamar_revisor(revisor, copia, pedido(ordem, pr, arvore, revisor, erro), medidas)
        try:
            dado = extrair_json(resposta)
            problemas = validar(dado, pr=pr, arvore=arvore)
        except ValueError as exc:
            problemas = [str(exc)]
        if not problemas:
            return dado
        erro = "; ".join(problemas)
        print(f"⚠️ resposta de {revisor} inválida: {erro}", file=sys.stderr)
    raise ValueError(erro)


# ── Revisor que cai avisa o dono (DEV-2026-168): o canal das vigias, uma issue fixa que fecha sozinha ──

ALERTA = "Revisor parado: {}"  # título da issue, uma por revisor
PENDENTE = "Comentário da causa nova: pendente"  # some do corpo quando o comentário que notifica o dono sai
SEGREDO = r"(sk-|eyJ|Bearer\s+)\S+|[A-Za-z0-9_-]{32,}"  # formatos de credencial: o repositório é público
CAUSAS = (  # a primeira que casa o motivo vence; nenhuma: `fora`
    ("saldo", r"insufficient.balance|quota|\b402\b|billing|usage limit"),
    ("chave", r"unauthori[sz]ed|invalid.{0,20}(api.?key|token)|authenticat|not logged in|/login|refresh token was already used|token.expired|sem DEEPSEEK_API_KEY"),
    ("ausente", r"no such file or directory|command not found|não roda sem leitura restrita|or newer is required"),
    ("modelo", r"model is not supported|issue with the selected model|supported API model names are"),  # Codex, Claude, DeepSeek (28/12/2026)
)
ACOES = {
    **{(r, "ausente"): "reinstalar ou atualizar o app do revisor (o caminho está no motivo)" for r in REVISORES},
    **{(r, "modelo"): "nenhum gesto seu: o fornecedor não aceita mais o modelo; o Chefe mede outro (§8 do esquema) e troca em scripts/revisor.json" for r in REVISORES},
    **{(r, "fora"): "nenhum gesto seu: o fornecedor caiu ou demorou mais que o limite; a issue fecha sozinha quando o revisor voltar a responder" for r in REVISORES},
    ("deepseek", "saldo"): "recarregar o saldo do DeepSeek em https://platform.deepseek.com/top_up",
    ("deepseek", "chave"): "gerar uma chave em https://platform.deepseek.com/api_keys e gravá-la em refs.DEEPSEEK_API_KEY de ~/.dsh/.credentials.yaml",
    ("codex", "saldo"): "nenhum gesto resolve antes de o limite de uso do Codex na conta do ChatGPT renovar; até lá a revisão segue pela reserva",
    ("codex", "chave"): "entrar de novo no Codex: codex login (o CLI do app ChatGPT)",
    ("opus", "saldo"): "nenhum gesto resolve antes de o limite de uso do Claude renovar; até lá a revisão segue pela reserva",
    ("opus", "chave"): "entrar de novo no Claude Code: claude, depois /login",
    ("opus", "ausente"): "atualizar o Claude Code: claude update, ou o app do Claude (o caminho está no motivo)",
}


HTTP_CHAVE = (r"(?<![\w/\\-])(?:http|status)[\s:=]{1,3}40[13](?![\w/\\-])"  # `HTTP 401`, `status=403`, `status: 403`
              r"|(?<![\w/\\-])40[13]\s+(?:unauthori[sz]ed|forbidden)(?![\w/\\-])")  # `401 Unauthorized`, `403 Forbidden`


def sem_caminho(motivo: str) -> str:
    """O motivo sem os tokens de caminho (têm `/` ou `\\`); `HTTP/1.1` não é caminho e vira `HTTP`."""
    motivo = re.sub(r"\bHTTP/\d(?:\.\d)?", "HTTP", motivo, flags=re.IGNORECASE)
    return " ".join(t for t in motivo.split() if "/" not in t and "\\" not in t)


def causa_do_motivo(motivo: str) -> str:
    """Só o código HTTP vira `chave`: número dentro de caminho (`pytest-403`, `/tmp/http 401/x`) não é credencial caída."""
    return next((causa for causa, regex in CAUSAS if re.search(regex, motivo, re.IGNORECASE)
                 or (causa == "chave" and re.search(HTTP_CHAVE, sem_caminho(motivo), re.IGNORECASE))), "fora")


def sem_segredo(texto: str) -> str:
    """O que o Codex ou o Claude leem do próprio login e ecoam no stderr não vai à issue."""
    return re.sub(SEGREDO, "***", texto)


def avisar_dono(nome: str, motivo: str | None, pr: int, arvore: str) -> None:
    """`motivo` (caiu): abre a issue, ou a atualiza se a causa mudou. `None` (respondeu): fecha as abertas. Nunca levanta."""
    titulo = ALERTA.format(nome)
    def tentar(*args: str, ler=str):  # cada chamada ao GitHub vale por si: a que falha não impede as outras
        try:
            return ler(gh(*args))
        except Exception as exc:  # o aviso nunca levanta: qualquer falha só se diz no stderr
            print(f"⚠️ aviso ao dono não saiu ({nome}): {exc}", file=sys.stderr)
            return None
    if (lista := tentar("issue", "list", "-R", repo_slug(), "--state", "open", "--search", f'"{titulo}" in:title', "--json", "number,title,body", ler=lambda s: json.loads(s or "[]"))) is None:
        return
    abertas = [i for i in (lista if isinstance(lista, list) else []) if isinstance(i, dict) and i.get("title") == titulo]  # busca aproximada
    causa = causa_do_motivo(motivo) if motivo is not None else None
    acao = ACOES.get((nome, causa))
    corpo = (f"Causa: {causa}\nAção: {acao}\nPR: #{pr}\nÁrvore: {arvore[:12]}\n\n```text\n{sem_segredo(motivo or '')}\n```\n\n"
             f"Esta issue fecha sozinha quando o {nome} voltar a responder. DEV-2026-168.\n")
    for aberta in abertas:  # duas, se dois `rodar` em paralelo abriram
        n, linhas = str(aberta["number"]), str(aberta.get("body") or "").splitlines()
        if motivo is None:
            tentar("issue", "comment", n, "-R", repo_slug(), "--body", f"O {nome} voltou a responder na revisão do PR #{pr}, árvore {arvore[:12]}. Fechando.")
            tentar("issue", "close", n, "-R", repo_slug())
        elif f"Causa: {causa}" not in linhas or PENDENTE in linhas:  # causa nova, ou o comentário dela ainda não saiu
            tentar("issue", "edit", n, "-R", repo_slug(), "--body", f"{corpo}{PENDENTE}\n")
            if tentar("issue", "comment", n, "-R", repo_slug(), "--body", f"A causa mudou para {causa}. Ação: {acao}") is not None:
                tentar("issue", "edit", n, "-R", repo_slug(), "--body", corpo)
    if motivo is None or abertas:
        return
    criar = ("issue", "create", "-R", repo_slug(), "--title", titulo, "--body", corpo)
    with contextlib.suppress(Exception):  # sem a variável ou dono recusado: o aviso sai sem dono
        if dono := gh("variable", "get", "CI_ALERT_ASSIGNEE", "-R", repo_slug()):
            gh(*criar, "--assignee", dono)
            return
    tentar(*criar)


# ── O aceite pendente, medido pelo script antes do modelo (§3.4.1): só a falha prova ──

COLETA = re.compile(r"^_+ ERROR collecting .*?$(.*?)(?=^(?:_{3,}|={3,}) |\Z)", re.MULTILINE | re.DOTALL)
RESUMO = re.compile(r"^=+ short test summary info =+$", re.MULTILINE)
MOTIVOS = ("failed", "error_de_coleta", "saida_0", "saida_5", "sem_resumo", "conftest", "nada_coletado", "timeout",
           "outra")  # o que publica
QUADRO = re.compile(r'^(\S+\.py):\d+: in |File "([^"]+)", line \d+', re.MULTILINE)  # frame do traceback


def pythonpath_da_copia(copia: Path, perfil: Path, env: dict) -> str:
    """`make pythonpath` do head, na cópia e sob o perfil do pendente (o Makefile é código do PR), com o make real."""
    try:
        make = run(["xcrun", "--find", "make"]).stdout.strip() or "make"
        saida = run([SANDBOX, "-f", str(perfil), make, "-s", "--no-print-directory", "pythonpath"],
                    cwd=copia, env=env, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Indisponivel(f"`make pythonpath` não rodou: {exc}") from exc
    if saida.returncode or not saida.stdout.strip():
        raise Indisponivel(f"`make pythonpath` saiu com {saida.returncode}: {saida.stderr.strip()[-300:]}")
    return saida.stdout.strip()


def irmao_no_main(pendente: str, base: str, root: Path = ROOT, ate: str = "") -> str:
    """O controle: o primeiro teste do mesmo tipo no main (`test_*.py`; em TS, `*.test.ts` ou `*.spec.ts` sem
    `pendente_`) na pasta do pendente ou no ancestral mais próximo com um, sem subir acima de `ate`."""
    tipo = next((s for s in RUNNER_TS if pendente.endswith(s)), None)
    padrao = rf"(?!pendente_)[^/]*{re.escape(tipo)}" if tipo else r"test_[^/]*\.py"
    partes, piso = pendente.split("/")[:-1], len(ate.split("/")) if ate else 0
    for i in range(len(partes), piso - 1, -1):
        pasta = "/".join(partes[:i])
        nomes = run(["git", "ls-tree", "--name-only", base, f"{pasta}/" if pasta else "."], cwd=root).stdout.splitlines()
        if irmaos := sorted(n for n in nomes if re.fullmatch(padrao, n.rpartition("/")[2])):
            return irmaos[0]
    raise Indisponivel(f"sem teste do mesmo tipo no main de {pendente} até {ate or 'a raiz'} para a rodada de controle")


def prova_do_pendente(pendente: str, proc: subprocess.CompletedProcess) -> tuple[bool, str]:
    """(prova, motivo de `MOTIVOS`). Só contam as linhas FAILED/ERROR logo depois do último resumo do
    `-rfE` no stdout; o que o teste imprime fora dele não prova nada."""
    saida, nome, partes = proc.stdout + proc.stderr, re.escape(pendente), RESUMO.split(proc.stdout)
    resumo = re.match(r"(?:(?:FAILED|ERROR) .*\n?)*", partes[-1].lstrip("\n")).group() if len(partes) > 1 else ""
    if proc.returncode == 1 and re.search(rf"^FAILED {nome}::", resumo, re.MULTILINE):
        return True, "failed"
    if proc.returncode == 2 and re.search(rf"^ERROR {nome}(?: |$)", resumo, re.MULTILINE):
        frames = [a or b for secao in COLETA.findall(saida) for a, b in QUADRO.findall(secao)]
        ate = next((i for i, f in enumerate(frames) if f == pendente or f"/{f}".endswith(f"/{pendente}")
                    or pendente.endswith(f"/{f}")), None)  # o cabeçalho e os frames são relativos ao rootdir
        ruins = [f for f in frames if Path(f).name == "conftest.py" or "site-packages" in f] + (
            ["nenhum frame do pendente"] if ate is None else [f for f in frames[:ate] if "/importlib/" not in f])
        return (False, "conftest") if ruins else (True, "error_de_coleta")
    return False, {0: "saida_0", 5: "saida_5", 1: "sem_resumo", 2: "sem_resumo"}.get(proc.returncode, "outra")


def classe_da_falha(proc: subprocess.CompletedProcess) -> str:
    """`AssertionError` se toda falha termina nela; senão `outra`. Contagens, nomes e mensagens ficam no `.meta.json`."""
    falhas = re.findall(r"^_{3,} \S+ _{3,}$(.*?)(?=^_{3,} |^={3,} |\Z)", proc.stdout, re.MULTILINE | re.DOTALL)
    nomes = {n for corpo in falhas for n in re.findall(r"^\S+:\d+: ([A-Za-z_][\w.]*)$", corpo, re.MULTILINE)[-1:]}
    return "AssertionError" if nomes == {"AssertionError"} else "outra"


CI = ("GITHUB_REF", "PR_BASE_SHA", "PR_BODY", "PR_TITLE", "PR_NUMBER")  # o ambiente da CI, falso (DEV-2026-189)
LIMITE_TESTE = 300  # por `teste` do modelo e por prova de ficha


def achado_da_maquina(arquivo: str, cenario: str) -> dict:
    """O achado que o `revisor.py` mede: `defeito` `importante` `maquina`, já no formato do esquema (`teste` vazio)."""
    return {"arquivo": arquivo, "linha": 1, "gravidade": "importante", "certeza": "CONFIRMADO", "classe": "defeito",
            "teste": "", "medido": "maquina", "cenario": f"medido pelo revisor.py: {cenario}"}


def achado_medido(pendente: str, motivo: str, sob_ci: bool = False) -> dict:
    cenario = (f"o aceite pendente muda de resultado sob o ambiente da CI ({', '.join(CI)}): {motivo}" if sob_ci else
               f"o aceite pendente não prova que falha antes da implementação (motivo {motivo})")
    return achado_da_maquina(pendente, cenario)


def ambiente_da_medicao(copia: Path) -> tuple[Path, Path, dict]:
    """(Python da raiz, perfil, env) da medição sob o sandbox do pendente: ambiente quebrado é revisor fora."""
    python = checkouts()[0] / ".venv" / "bin" / "python"
    if not python.exists() or not Path(SANDBOX).exists():
        raise Indisponivel(f"sem {python} ou sem {SANDBOX}: a medição (aceite pendente, teste, prova) não se mede")
    perfil = copia.parent / "pendente.sb"  # fora da cópia: o código do PR não o reescreve entre rodadas
    perfil.write_text(perfil_sandbox(copia, None), encoding="utf-8")
    (pasta := copia / ".revisor" / "medicao").mkdir(parents=True, exist_ok=True)  # o HOME e o TMPDIR descartáveis
    env = {**ambiente_minimo(pasta), "HOME": str(pasta)}
    return python, perfil, {**env, "PYTHONPATH": pythonpath_da_copia(copia, perfil, env)}


# ── O pendente em TS (§3.4.1): Vitest e Playwright pelo caminho explícito, com SHOPMAN_PENDENTE=1 ──

RUNNER_TS = {".test.ts": "vitest", ".spec.ts": "playwright"}  # sufixo do pendente: o runner que o mede
CLI_TS = {"vitest": "node_modules/vitest/vitest.mjs", "playwright": "node_modules/@playwright/test/cli.js"}
NPM_CI = ["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund", "--prefer-offline"]  # fora do sandbox, sem script
TESTDIR = re.compile(r"""\btestDir:\s*["']([^"']+)["']""")


def node_da_maquina() -> str:
    """O `node` do PATH, em caminho absoluto: sem ele, o pendente em TS não se mede (revisor fora)."""
    if not (node := shutil.which("node")):
        raise Indisponivel("sem `node` no PATH: o aceite pendente em TS não se mede")
    return os.path.abspath(node)


def leitura_do_node(node: str) -> list[str]:
    """Fora do sistema, o que o `node` lê (filtros SBPL): o prefixo real e a pasta de cada biblioteca que ele carrega."""
    prefixo = Path(os.path.realpath(node)).parent.parent
    vistos, fila, pastas = set(), [Path(os.path.realpath(node)), *prefixo.glob("lib/*.dylib")], set()
    while fila:
        if (binario := fila.pop()) in vistos:
            continue
        vistos.add(binario)
        for linha in run(["otool", "-L", str(binario)]).stdout.splitlines()[1:]:
            lib = linha.split()[0] if linha.strip() else ""
            if lib.startswith(("@rpath/", "@loader_path/")):  # relativo à biblioteca que a carrega
                nome = lib.split("/", 1)[1]
                lib = next((str(c) for c in (binario.parent / nome, binario.parent.parent / "lib" / nome) if c.exists()), "")
            if lib.startswith("/") and not lib.startswith(("/usr/lib/", "/System/")) and Path(lib).exists():
                fila.append(real := Path(os.path.realpath(lib)))
                pastas.update([] if real.is_relative_to(prefixo) else [real.parent.parent])
    return [f"(subpath {_sbpl(prefixo)})", *(f"(subpath {_sbpl(p)})" for p in sorted(pastas))]


def navegador_do_playwright(superficie: Path) -> Path:
    """A pasta do Chromium da versão do Playwright da cópia; sem ela, revisor fora (o teste não abriria o navegador)."""
    try:
        dado = json.loads((superficie / "node_modules/playwright-core/browsers.json").read_text(encoding="utf-8"))
        revisao = next(b["revision"] for b in dado["browsers"] if b["name"] == "chromium-headless-shell")
    except (OSError, ValueError, KeyError, StopIteration) as exc:
        raise Indisponivel(f"a versão do navegador do Playwright não se lê: {exc}") from exc
    base = os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or str(Path.home() / "Library/Caches/ms-playwright")
    if not (pasta := Path(base) / f"chromium_headless_shell-{revisao}").is_dir():
        raise Indisponivel(f"sem {pasta}: rode `npx playwright install chromium` numa superfície")
    return pasta


def postinstall(pacote: Path) -> str:
    """O `scripts.postinstall` do `package.json` (o `nuxt prepare` das superfícies), ou vazio."""
    try:
        return str(json.loads((pacote / "package.json").read_text(encoding="utf-8")).get("scripts", {}).get("postinstall", ""))
    except (OSError, ValueError, AttributeError):
        return ""


def superficie_do_pendente(copia: Path, pendente: str) -> str | None:
    """A pasta ancestral mais próxima do pendente com `package.json`, na cópia."""
    partes = pendente.split("/")[:-1]
    return next(("/".join(partes[:i]) for i in range(len(partes), 0, -1)
                 if (copia / "/".join(partes[:i]) / "package.json").is_file()), None)


def config_do_playwright(superficie: Path, rel: str) -> tuple[str, str] | None:
    """(config, testDir), relativas à superfície, entre as `playwright*.config.ts` dela em qualquer pasta fora de
    `node_modules`: a de `testDir` literal (relativa à pasta da config) mais funda que contém o pendente (`rel`)."""
    achadas = []
    for cfg in sorted(superficie.rglob("playwright*.config.ts")):
        if "node_modules" in (onde := cfg.relative_to(superficie)).parts:
            continue
        for d in TESTDIR.findall(sem_comentario(cfg)):
            dir_ = posixpath.normpath(posixpath.join(onde.parent.as_posix(), d))
            if dir_ == "." or rel.startswith(f"{dir_}/"):
                achadas.append((0 if dir_ == "." else len(dir_.split("/")), onde.as_posix(), dir_))
    return max(achadas, key=lambda a: a[0])[1:] if achadas else None


def sem_comentario(arquivo: Path) -> str:
    """O texto do arquivo sem as linhas de comentário (`//`, `/*`, `*`)."""
    return "\n".join(linha for linha in arquivo.read_text(encoding="utf-8").splitlines()
                     if not linha.lstrip().startswith(("//", "*", "/*")))


def sobe_servidor(config: Path) -> bool:
    """A config cita `webServer` fora de linha de comentário: o pendente em Playwright roda sem servidor."""
    return "webServer" in sem_comentario(config)


def kit_que_estende(copia: Path, sup: str) -> list[str]:
    """`["surfaces/operator-kit"]` se o `nuxt.config.ts` de `sup` estende a layer (ela resolve módulos da própria pasta)."""
    nuxt = copia / sup / "nuxt.config.ts"
    estende = nuxt.is_file() and re.search(r"extends:\s*\[[^\]]*operator-kit", sem_comentario(nuxt))
    return ["surfaces/operator-kit"] if estende and sup != "surfaces/operator-kit" else []


# ── Os `node_modules` da cópia de revisão (#4532): o modelo e as provas rodam o aceite em vitest ──
# A cópia vem do `git archive`, sem `node_modules`, e sob o sandbox o `npx` não grava no `~/.npm`. O `npm ci` roda fora
# do sandbox, sem script, uma vez por conteúdo de lockfile, com cache próprio numa pasta do revisor; a cópia recebe um
# clone dela (no APFS, `cp -c`: cópia na escrita), então o código do PR nunca grava na pasta do revisor e o perfil não
# ganha leitura nova. Falha de preparação é dita no veredito (`nao_medido`), nunca calada.

NODE_VELHO = 3 * 86400  # árvore de lockfile sem uso há mais que isso sai da pasta do revisor
NAO_RODOU = "aceite de frontend não rodou"


def pasta_do_node() -> Path:
    """A pasta do revisor para os `node_modules`: ao lado do checkout principal, fora de todo checkout."""
    return checkouts()[0].parent / ".shopman-revisor-node"


def npm_da_copia(pasta: Path) -> dict[str, str]:
    """O npm sob o sandbox: cache na cópia (o `~/.npm` é ilegível ou não gravável ali), sem baixar nada nem avisar versão."""
    return {"npm_config_cache": str(pasta / "npm"), "npm_config_offline": "true", "npm_config_yes": "false",
            "npm_config_update_notifier": "false"}


def superficies_node(copia: Path, caminhos) -> list[str]:
    """As superfícies (a pasta com `package-lock.json` mais próxima, nunca a raiz) dos `caminhos`, na cópia, cada uma
    depois da operator-kit quando a estende."""
    achadas: list[str] = []
    for caminho in caminhos:
        partes = caminho.strip("/").split("/")
        sup = next(("/".join(partes[:i]) for i in range(len(partes), 0, -1)
                    if (copia / "/".join(partes[:i]) / "package-lock.json").is_file()), None)
        achadas += [a for a in ([*kit_que_estende(copia, sup), sup] if sup else []) if a not in achadas]
    return achadas


def node_modules_do_lockfile(pacote: Path) -> Path:
    """Os `node_modules` do `package.json` e do `package-lock.json` de `pacote`, na pasta do revisor: `npm ci` sem script,
    fora do sandbox e com cache próprio, só na primeira vez que esse conteúdo aparece."""
    try:
        chave = hashlib.sha256((pacote / "package.json").read_bytes() + b"\0" + (pacote / "package-lock.json").read_bytes())
    except OSError as exc:
        raise Indisponivel(f"package.json ou package-lock.json de {pacote.name} não se lê: {exc}") from exc
    base = pasta_do_node()
    pronto = base / f"{pacote.name}-{chave.hexdigest()[:16]}"
    if not (pronto / "node_modules").is_dir():
        base.mkdir(parents=True, exist_ok=True)
        obra = Path(tempfile.mkdtemp(prefix=f".{pronto.name}-", dir=base))
        try:
            for nome in ("package.json", "package-lock.json"):
                shutil.copyfile(pacote / nome, obra / nome)
            try:
                proc = run([*NPM_CI, "--cache", str(base / "npm")], cwd=obra, env=ambiente_minimo(obra), timeout=LIMITE_PENDENTE)
            except subprocess.TimeoutExpired as exc:
                raise Indisponivel(f"o `npm ci` de {pacote.name} passou de {LIMITE_PENDENTE}s") from exc
            except OSError as exc:
                raise Indisponivel(f"o `npm ci` de {pacote.name} não rodou: {exc}") from exc
            if proc.returncode:
                raise Indisponivel(f"o `npm ci` de {pacote.name} saiu com {proc.returncode}: {proc.stderr.strip()[-300:]}")
            with contextlib.suppress(OSError):  # outra rodada chegou antes com o mesmo lockfile: vale a dela
                obra.rename(pronto)
        finally:
            shutil.rmtree(obra, ignore_errors=True)
        agora = time.time()
        for velha in (p for p in base.iterdir() if p.is_dir() and p.name != "npm" and p != pronto):
            with contextlib.suppress(OSError):
                if agora - velha.stat().st_mtime > NODE_VELHO:
                    shutil.rmtree(velha, ignore_errors=True)
    if not (pronto / "node_modules").is_dir():
        raise Indisponivel(f"o `npm ci` de {pacote.name} não deixou node_modules")
    os.utime(pronto)  # em uso: a varredura não a leva
    return pronto / "node_modules"


def perfil_do_node(copia: Path) -> Path:
    """O perfil do pendente (sem rede, sem a casa) com a leitura do `node` da máquina, fora da cópia."""
    perfil = copia.parent / "node.sb"
    if not perfil.exists():
        npm = [Path(os.path.realpath(npx)).parent.parent for npx in [shutil.which("npx")] if npx]  # o pacote do npm/npx
        leituras = [*leitura_do_node(node_da_maquina()), *(f"(subpath {_sbpl(p)})" for p in npm)]
        perfil.write_text(perfil_sandbox(copia, None) + "(allow file-read-data " + " ".join(leituras) + ")\n", encoding="utf-8")
    return perfil


def ambiente_do_node(copia: Path, sup: str = "") -> dict[str, str]:
    """O ambiente de quem roda Node sob o perfil: HOME e TMPDIR descartáveis na cópia, o `node` no PATH, o npm da cópia."""
    (pasta := copia / ".revisor" / "medicao").mkdir(parents=True, exist_ok=True)
    env = {**ambiente_minimo(pasta), "HOME": str(pasta), **npm_da_copia(pasta), "OPENSSL_CONF": "/dev/null"}  # o do Homebrew é ilegível
    bins = [str(copia / sup / "node_modules/.bin")] if sup else []
    return {**env, "PATH": ":".join([*bins, str(Path(node_da_maquina()).parent), env["PATH"]])}


def preparar_node(copia: Path, sup: str) -> None:
    """`sup` recebe na cópia o clone dos `node_modules` do seu lockfile e roda o `postinstall` (o `nuxt prepare`) sob
    o perfil do Node; `Indisponivel` com o motivo se algo falha."""
    if (destino := copia / sup / "node_modules").exists():
        return
    origem = node_modules_do_lockfile(copia / sup)
    clone = ["/bin/cp", "-cR"] if sys.platform == "darwin" else ["cp", "-R", "--reflink=auto"]
    try:
        try:
            proc = run([*clone, str(origem), str(destino)], timeout=LIMITE_PENDENTE)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise Indisponivel(f"o clone dos node_modules de {sup} falhou: {exc}") from exc
        if proc.returncode:
            raise Indisponivel(f"o clone dos node_modules de {sup} saiu com {proc.returncode}: {proc.stderr.strip()[-300:]}")
        if depois := postinstall(copia / sup):
            try:
                proc = run([SANDBOX, "-f", str(perfil_do_node(copia)), "/bin/sh", "-c", depois], cwd=copia / sup,
                             env=ambiente_do_node(copia, sup), timeout=LIMITE_PENDENTE)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise Indisponivel(f"o postinstall de {sup} não rodou: {exc}") from exc
            if proc.returncode:
                raise Indisponivel(f"o postinstall de {sup} saiu com {proc.returncode}: {(proc.stdout + proc.stderr).strip()[-300:]}")
    except Indisponivel:
        shutil.rmtree(destino, ignore_errors=True)  # meio pronto não conta como pronto na próxima prova
        raise


def superficies_da_prova(copia: Path, comando: str) -> list[str]:
    """As superfícies da cópia (`surfaces/*/package-lock.json`) cujo nome aparece como palavra na prova (`surfaces/pos-nuxt`,
    `../pos-nuxt`, `cd pos-nuxt`), cada uma depois da operator-kit quando a estende: a lista vem do disco, sem adivinhar
    pelo texto do comando se ele roda Node. Preparar a mais custa só o clone do cache."""
    achadas: list[str] = []
    for lock in sorted(copia.glob("surfaces/*/package-lock.json")):
        if re.search(rf"(?<![\w-]){re.escape(lock.parent.name)}(?![\w-])", comando):
            sup = f"surfaces/{lock.parent.name}"
            achadas += [a for a in (*kit_que_estende(copia, sup), sup) if a not in achadas]
    return achadas


def preparar_superficies(copia: Path, sups: list[str]) -> dict[str, str]:
    """Prepara cada superfície; devolve o motivo de cada uma que não ficou pronta."""
    caidas = {}
    for sup in sups:
        try:
            preparar_node(copia, sup)
        except Indisponivel as exc:
            caidas[sup] = f"{NAO_RODOU}: {exc}"
    return caidas


def achados_sem_node(caidas: dict[str, str]) -> list[dict]:
    """Um achado `nao_medido` por superfície que não ficou pronta: diz o motivo e nunca reprova."""
    return [{**achado_da_maquina(f"{sup}/package-lock.json", motivo), "certeza": "SUSPEITA", "medido": "nao_medido",
             "rebaixado": motivo} for sup, motivo in caidas.items()]


def node_na_copia(copia: Path, caminhos) -> list[dict]:
    """Prepara o Node das superfícies dos `caminhos` (os arquivos do diff); a que não fica pronta vira `nao_medido`."""
    return achados_sem_node(preparar_superficies(copia, superficies_node(copia, caminhos)))


def node_no_pedido(copia: Path, caminhos, sem_node: list[dict]) -> str:
    """O que a ordem diz ao modelo sobre o Node da cópia: as superfícies prontas e as que não ficaram, com o motivo."""
    caidas = {a["arquivo"].removesuffix("/package-lock.json"): a["rebaixado"] for a in sem_node}
    prontas = [s for s in superficies_node(copia, caminhos) if s not in caidas]
    linhas = ([f"Os `node_modules` de {', '.join(f'`{s}`' for s in prontas)} já estão na cópia, do lockfile do head: rode o "
               "aceite em vitest de dentro da superfície (`cd <superfície> && npx vitest run <arquivo>`); o npm não baixa nada."]
              if prontas else []) + [f"`{s}`: {motivo}. Diga isso no `resultado` do `aceite_rodado`." for s, motivo in caidas.items()]
    return f"\n## Node\n{chr(10).join(linhas)}\n" if linhas else ""


def prova_ts(runner: str, alvo: str, codigo: int, relatorio: Path) -> tuple[bool, str, str]:
    """(prova, motivo, classe) do relatório JSON: só um teste do pendente que falha prova, com saída 1. `alvo` é o
    pendente (Vitest, pelo fim do `name`) ou o caminho absoluto dele (Playwright: `config.rootDir` + `file` da spec)."""
    if codigo == 0:
        return False, "saida_0", "outra"
    try:
        dado = json.loads(relatorio.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False, "outra", "outra"
    if runner == "vitest":
        testes = [(a.get("status"), [str(m) for m in a.get("failureMessages") or []]) for e in dado.get("testResults", [])
                  if str(e.get("name", "")).endswith(f"/{alvo}") for a in e.get("assertionResults", [])]

        def assercao(msgs: list[str]) -> bool:  # a mensagem começa com `AssertionError`, não só a cita
            return bool(msgs) and all(m.lstrip().startswith("AssertionError") for m in msgs)
    else:
        raiz_json = str((dado.get("config") or {}).get("rootDir") or "")

        def specs(suite: dict):
            yield from suite.get("specs", [])
            for filha in suite.get("suites", []):
                yield from specs(filha)
        testes = [(t.get("status"), [str(e.get("message", "")) for r in t.get("results", []) for e in r.get("errors", [])])
                  for suite in dado.get("suites", []) for spec in specs(suite)
                  if os.path.realpath(os.path.join(raiz_json, str(spec.get("file", "")))) == os.path.realpath(alvo)
                  for t in spec.get("tests", [])]
        if any("browserType.launch" in m for _, msgs in testes for m in msgs):
            raise Indisponivel("o navegador do Playwright não abriu sob o sandbox: o pendente não rodou")
        def assercao(msgs: list[str]) -> bool:  # a mensagem cita `expect(`
            return any("expect(" in m for m in msgs)
    falhas = [msgs for status, msgs in testes if status in ("failed", "unexpected")]
    classe = "AssertionError" if falhas and all(assercao(msgs) for msgs in falhas) else "outra"
    if runner == "playwright" and any(rede in m for msgs in falhas for m in msgs for rede in ("net::ERR_", "ECONNREFUSED")):
        return False, "outra", classe  # sem rede, caiu na rede: não rodou o que afirma
    if codigo == 1 and falhas:
        return True, "failed", classe
    return False, "nada_coletado" if codigo == 1 and not testes else "outra", classe


def medir_pendentes(copia: Path, pendentes: list[str], base: str, rodar=run) -> tuple[list[dict], str, dict]:
    """Cada pendente sob o sandbox, depois do controle; e de novo sob o ambiente da CI. `.py` pelo pytest, com o Python
    da raiz; `.test.ts` pelo Vitest e `.spec.ts` pelo Playwright, com o `node` da máquina (§3.4.1)."""
    py: dict = {}  # o ambiente do Python, só se houver pendente .py
    ts: dict = {"instaladas": set(), "leituras": [], "n": 0}
    (pasta := copia / ".revisor" / "medicao").mkdir(parents=True, exist_ok=True)
    falso_ci = {"GITHUB_REF": "refs/pull/1/merge", "PR_BASE_SHA": base, "PR_BODY": "Compromisso: DEV-2099-999\n",
                "PR_TITLE": "chore: x", "PR_NUMBER": "1"}

    def pytest(*args: str, ci: bool = False) -> subprocess.CompletedProcess:
        if not py:
            py["python"], py["perfil"], py["env"] = ambiente_da_medicao(copia)
        try:
            return rodar([SANDBOX, "-f", str(py["perfil"]), str(py["python"]), "-m", "pytest", "-p", "no:cacheprovider", *args],
                         cwd=copia, env={**py["env"], **(falso_ci if ci else {})}, timeout=LIMITE_PENDENTE)
        except OSError as exc:
            raise Indisponivel(f"pytest sob o sandbox não rodou: {exc}") from exc

    def sob_perfil(raiz: Path, cmd: list[str], env: dict, node: bool = True) -> subprocess.CompletedProcess:
        """Uma rodada sob o perfil do pendente, com a leitura do `node` (e do navegador, se houver); `node` na frente."""
        if "node" not in ts:
            ts["node"] = node_da_maquina()
            ts["leituras"].append("(allow file-read-data " + " ".join(leitura_do_node(ts["node"])) + ")")
        perfil = copia.parent / "pendente-ts.sb"  # fora da cópia, como o do pytest
        perfil.write_text(perfil_sandbox(copia, None) + "".join(f"{x}\n" for x in ts["leituras"]), encoding="utf-8")
        try:
            return rodar([SANDBOX, "-f", str(perfil), *([ts["node"]] if node else []), *cmd], cwd=raiz, env=env,
                         timeout=LIMITE_PENDENTE)
        except OSError as exc:
            raise Indisponivel(f"{cmd[0]} sob o sandbox não rodou: {exc}") from exc

    def instalar(sup: str, env: dict) -> None:
        """`npm ci` sem script, fora do sandbox; depois o `postinstall` do pacote (o `nuxt prepare`), já sob o perfil."""
        for alvo in (a for a in (*kit_que_estende(copia, sup), sup) if a not in ts["instaladas"]):
            try:
                proc = rodar(NPM_CI, cwd=copia / alvo, env=ambiente_minimo(pasta), timeout=LIMITE_PENDENTE)
                if not proc.returncode and (depois := postinstall(copia / alvo)):
                    caminho = f"{copia / alvo / 'node_modules/.bin'}:{Path(node_da_maquina()).parent}:{env['PATH']}"
                    proc = sob_perfil(copia / alvo, ["/bin/sh", "-c", depois], {**env, "PATH": caminho}, node=False)
            except subprocess.TimeoutExpired as exc:
                raise Indisponivel(f"a instalação de {alvo} passou de {LIMITE_PENDENTE}s") from exc
            except OSError as exc:
                raise Indisponivel(f"`npm ci` em {alvo} não rodou: {exc}") from exc
            if proc.returncode:
                raise Indisponivel(f"a instalação de {alvo} saiu com {proc.returncode}: {proc.stderr.strip()[-300:]}")
            ts["instaladas"].add(alvo)

    achados, resultados, controlados, crua = [], [], set(), {}

    def medido(pendente: str, prova: bool, motivo: str, classe: str = "outra", saida: str = "") -> None:
        resultados.append(f"{pendente}: prova {'sim' if prova else 'não'}, motivo {motivo}, falha {classe}")
        crua[pendente] = saida  # só no .meta.json local
        achados.extend([] if prova else [achado_medido(pendente, motivo)])

    def medir_ts(pendente: str, runner: str) -> tuple[tuple[bool, str], tuple[bool, str]] | None:
        """(local, sob a CI) do pendente em TS; None quando nem chegou a rodar (o achado já saiu)."""
        if (sup := superficie_do_pendente(copia, pendente)) is None:
            return medido(pendente, False, "outra", saida="sem package.json acima do pendente")
        raiz, rel = copia / sup, pendente[len(sup) + 1:]
        env = {**ambiente_minimo(pasta), "HOME": str(pasta), "SHOPMAN_PENDENTE": "1", "OPENSSL_CONF": "/dev/null"}
        cfg = alvo = None
        if runner == "playwright":
            if (achada := config_do_playwright(raiz, rel)) is None:
                return medido(pendente, False, "outra", saida="nenhuma playwright*.config.ts com o pendente na testDir")
            cfg, alvo = achada[0], str(raiz / rel)
            if sobe_servidor(raiz / cfg):
                return medido(pendente, False, "outra", saida=f"{cfg} sobe servidor (webServer): o pendente roda sem ele")
        instalar(sup, env)
        if runner == "playwright":
            nav = navegador_do_playwright(raiz)
            env["PLAYWRIGHT_BROWSERS_PATH"] = str(nav.parent)
            if (leitura := f"(allow file-read* file-read-data (subpath {_sbpl(nav)}))") not in ts["leituras"]:
                ts["leituras"] += [leitura] + [f"(allow file-read-metadata (literal {_sbpl(p)}))"
                                               for p in nav.parents if p.is_relative_to(Path.home())]
        irmao = irmao_no_main(pendente, base, ate=sup)[len(sup) + 1:]
        if (sup, runner, cfg) not in controlados:
            lista = ["list", "--filesOnly", irmao] if runner == "vitest" else ["test", "--list", f"--config={cfg}", irmao]
            try:
                controle = sob_perfil(raiz, [CLI_TS[runner], *lista], env)
            except subprocess.TimeoutExpired as exc:
                raise Indisponivel(f"rodada de controle ({irmao}) passou de {LIMITE_PENDENTE}s") from exc
            if controle.returncode or (runner == "vitest" and irmao not in controle.stdout):
                raise Indisponivel(f"rodada de controle ({runner} {' '.join(lista)}) saiu com {controle.returncode}: "
                                   f"{(controle.stdout + controle.stderr).strip()[-600:]}")
            controlados.add((sup, runner, cfg))

        def rodada(ci: bool) -> tuple[tuple[bool, str, str], str]:
            ts["n"] += 1
            while (relatorio := pasta / f"pendente-{ts['n']}-{runner}.json").exists():  # arquivo novo a cada rodada
                ts["n"] += 1
            args = ([CLI_TS[runner], "run", rel, "--reporter=json", f"--outputFile={relatorio}"] if runner == "vitest"
                    else [CLI_TS[runner], "test", f"--config={cfg}", rel, "--reporter=json"])
            extra = {} if runner == "vitest" else {"PLAYWRIGHT_JSON_OUTPUT_NAME": str(relatorio)}
            try:
                proc = sob_perfil(raiz, args, {**env, **extra, **(falso_ci if ci else {})})
            except subprocess.TimeoutExpired:
                return (False, "timeout", "outra"), f"timeout de {LIMITE_PENDENTE}s"
            return prova_ts(runner, alvo or pendente, proc.returncode, relatorio), proc.stdout + proc.stderr

        (prova, motivo, classe), saida = rodada(False)
        medido(pendente, prova, motivo, classe, saida)
        return (prova, motivo), rodada(True)[0][:2]

    for pendente in pendentes:
        pasta_p, _, nome = pendente.rpartition("/")
        if not (copia / pendente).is_file():
            if (copia / pasta_p / nome.removeprefix("pendente_")).is_file():  # promovido por tarefa anterior: já é o teste final
                resultados.append(f"{pendente}: já entregue como teste final")
                continue
            medido(pendente, False, "outra", saida="o arquivo não existe no head")
            continue
        if (runner := next((r for s, r in RUNNER_TS.items() if pendente.endswith(s)), None)) is not None:
            if (vistos := medir_ts(pendente, runner)) and vistos[1] != vistos[0]:  # o que passa local e quebra na CI
                achados.append(achado_medido(pendente, f"{vistos[0][1]} local, {vistos[1][1]} na CI", sob_ci=True))
            continue
        if not pendente.endswith(".py"):
            medido(pendente, False, "outra", saida="sufixo sem runner: .py, .test.ts ou .spec.ts")
            continue
        if (irmao := irmao_no_main(pendente, base)) not in controlados:
            try:
                controle = pytest("--collect-only", "-q", irmao)
            except subprocess.TimeoutExpired as exc:
                raise Indisponivel(f"rodada de controle ({irmao}) passou de {LIMITE_PENDENTE}s") from exc
            if controle.returncode:
                raise Indisponivel(f"rodada de controle (pytest --collect-only {irmao}) saiu com {controle.returncode}: "
                                   f"{(controle.stdout + controle.stderr).strip()[-600:]}")
            controlados.add(irmao)
        try:
            proc = pytest("-rfE", "-q", pendente)
        except subprocess.TimeoutExpired:
            medido(pendente, False, "timeout", saida=f"timeout de {LIMITE_PENDENTE}s")
            continue
        visto = prova_do_pendente(pendente, proc)
        medido(pendente, *visto, classe_da_falha(proc), proc.stdout + proc.stderr)
        try:
            em_ci_visto = prova_do_pendente(pendente, pytest("-rfE", "-q", pendente, ci=True))
        except subprocess.TimeoutExpired:
            em_ci_visto = (False, "timeout")
        if em_ci_visto != visto:  # o que passa local e quebra na CI (caso do aceite da t3 no #4100)
            achados.append(achado_medido(pendente, f"{visto[1]} local, {em_ci_visto[1]} na CI", sob_ci=True))
    return achados, "; ".join(resultados), crua


def medir_pr(fonte: Path, corpo: str, head: str, base: str, fichas: dict | None = None,
             rapidas: frozenset[str] = frozenset()) -> tuple[list[dict], str, dict] | None:
    """A medição do PR (None se não há o que medir), numa cópia própria, longe da que o modelo revisa: as provas das
    fichas auditadas, ou o aceite pendente do PR de aceite (as frentes vêm de `fonte`, `frentes_do_pr`)."""
    if fichas:
        return na_copia(ROOT, head, lambda nova: medir_provas(nova, fichas))
    pendentes = pendentes_do_pr(fonte, corpo, rapidas)
    return None if pendentes is None else na_copia(ROOT, head, lambda nova: medir_pendentes(nova, pendentes, base))


def guardar_crua(arquivo: Path, medicao: tuple[list[dict], str, dict]) -> None:
    """A saída crua do pytest do pendente fica só no `.meta.json` local, ao lado do veredito, que nunca a leva."""
    meta = arquivo.with_suffix(".meta.json")
    dado = json.loads(meta.read_text(encoding="utf-8")) if meta.exists() else {}
    meta.write_text(json.dumps({**dado, "saida_dos_pendentes": medicao[2]}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ── Achado com teste (§3.5) e modo auditoria (§3.7): a máquina mede, o modelo não decide o veredito ──


def sem_comentarios(texto: str) -> str:
    """O shell sem comentários, também dentro do argumento de `bash -c` e `sh -c` (recursivo); ValueError se não se lê."""
    tokens = shlex.split(texto, comments=True)
    return " ".join(sem_comentarios(t) if i and tokens[i - 1] == "-c" and i > 1 and Path(tokens[i - 2]).name in ("bash", "sh", "zsh")
                    else t for i, t in enumerate(tokens))


def citado(teste: str, copia: Path, raizes: list[Path], largo: bool = False) -> tuple[list[Path], list[Path]]:
    """(caminhos, módulos) que o `teste` cita e existem: caminho na cópia e módulo (import) de uma das `raizes` do
    PYTHONPATH, este pelo arquivo ou pasta mais fundo que o nome pontuado alcança (na raiz em que chega mais fundo). Comentário não conta: no shell sai
    pelo `shlex` (`false # scripts/x.py` não exercita nada); no pytest vale só o que o AST lê como código, o import
    absoluto e o literal de texto dentro de uma chamada, nunca comentário, docstring ou literal solto (#4108). Texto
    que não se lê não cita. `largo` (o do controle, que tira mais para rebaixar menos) lê no shell todo `import` e
    `from ... import ...`, também no meio da linha (`python -c '...'`), com o nome pontuado inteiro."""
    try:
        if "def test_" in teste:
            arvore = ast.parse(teste)
            textos = [n.value for c in ast.walk(arvore) if isinstance(c, ast.Call)
                      for n in ast.walk(c) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
            nomes = [a.name for n in ast.walk(arvore) if isinstance(n, ast.Import) for a in n.names]
            nomes += [f"{n.module}.{a.name}" for n in ast.walk(arvore)
                      if isinstance(n, ast.ImportFrom) and n.level == 0 and n.module for a in n.names]
        else:
            textos = [sem_comentarios(teste)]
            nomes = re.findall(r"^\s*(?:from|import)\s+([\w]+)", textos[0], re.MULTILINE)
            if largo:
                nomes += [f"{de}.{nome}" if de else so for de, nome, so in
                          re.findall(r"\bfrom\s+([\w.]+)\s+import\s+(\w+)|\bimport\s+([\w.]+)", textos[0])]
    except (SyntaxError, ValueError):
        return [], []
    caminhos = []
    for token in (t for texto in textos for t in re.findall(r"[\w.\-/]+", texto)):
        alvo = (copia / token).resolve()
        if "/" in token and not token.startswith("/") and alvo.is_relative_to(copia.resolve()) and alvo.exists():
            caminhos.append(alvo)
    modulos = []
    for partes in (n.strip(".").split(".") for n in nomes if n.strip(".")):
        fundos = [(i, p.resolve()) for r in raizes if (r / partes[0]).is_dir() or (r / f"{partes[0]}.py").is_file()
                  for i, p in [next((i, p) for i in range(len(partes), 0, -1)
                                    for p in (r.joinpath(*partes[:i]).with_suffix(".py"), r.joinpath(*partes[:i])) if p.is_file() or p.is_dir())]]
        modulos += [p for i, p in fundos if i == max(f[0] for f in fundos)]  # pacote repartido entre raízes: só onde o nome chega mais fundo
    return caminhos, modulos


def cita_o_repositorio(teste: str, copia: Path, raizes: list[Path]) -> bool:
    """O `teste` cita caminho existente na cópia ou módulo de uma das `raizes` (`citado`): é o filtro de entrada da
    medição, não a prova de que o teste exercita o que cita (essa é do `falha_sozinho`)."""
    return any(citado(teste, copia, raizes))


FALHA_SOZINHO = "o teste falha igual sem o que cita do repositório"


def falha_sozinho(teste: str, copia: Path, raizes: list[Path], visto: tuple, rodar) -> bool:
    """O controle do teste que falhou (#4426): `rodar()` de novo, na mesma cópia, sem o que o teste cita, devolve a
    mesma falha já vista (`visto`). Módulo citado vira módulo vazio (o import sem uso segue passando, o
    uso cai); caminho citado sai do lugar (quem lê cai, quem só o nomeia não). Só se mexe dentro da cópia, e tudo
    volta ao fim. Sem nada para tirar, ou com o controle que não roda, não se afirma nada: o teste segue medido (como o
    pytest que sai 1 sem linha `E `, que `medir_testes` nem traz aqui)."""
    if (copia / ".git").exists():  # checkout de verdade não se mexe: o controle é só da cópia descartável do `na_copia`
        return False
    caminhos, modulos = citado(teste, copia, raizes, largo=True)
    raiz = copia.resolve()
    guarda, movidos, vazios = Path(tempfile.mkdtemp(prefix="controle-", dir=copia.parent)), [], set()
    try:
        for alvo in dict.fromkeys([*modulos, *caminhos]):  # módulos antes: o caminho que é o módulo citado fica vazio
            if alvo in vazios or alvo == raiz or not alvo.is_relative_to(raiz) or raiz.joinpath(".revisor").is_relative_to(alvo) \
                    or not alvo.exists():
                continue
            pasta = alvo.is_dir()
            shutil.move(alvo, guarda / str(len(movidos)))
            movidos.append(alvo)
            if alvo in modulos:
                (alvo / "__init__.py" if pasta else alvo).parent.mkdir(parents=True, exist_ok=True)
                (alvo / "__init__.py" if pasta else alvo).write_text("", encoding="utf-8")
                vazios.add(alvo)
        if not movidos:
            return False
        try:
            return rodar() == visto
        except (subprocess.TimeoutExpired, OSError):
            return False
    finally:
        for i, alvo in reversed(list(enumerate(movidos))):
            if alvo in vazios:
                shutil.rmtree(alvo) if alvo.is_dir() else alvo.unlink()
            shutil.move(guarda / str(i), alvo)
        shutil.rmtree(guarda, ignore_errors=True)


def medir_testes(copia: Path, achados: list[dict], saidas: dict[int, tuple[int, str]] | None = None) -> list[dict]:
    """Cada achado do modelo com `medido`: só o `importante` `defeito` com `teste` se roda, no sandbox do pendente e com
    teto de `LIMITE_TESTE` (pytest se o texto tem `def test_`, senão `bash -c`). `rebaixado` diz por que não se mediu.
    Sem sandbox ou sem intérprete nenhum teste se mede: `Indisponivel` sobe e a rodada sai sem veredito, nunca APROVA."""
    saida = [{**{k: v for k, v in a.items() if k not in ("medido", "rebaixado")}, "medido": "nao_medido"} for a in achados]
    alvos = [(i, a) for i, a in enumerate(saida) if a["gravidade"] == "importante" and a["classe"] == "defeito" and a["teste"].strip()]
    if not alvos:
        return saida
    python, perfil, env = ambiente_da_medicao(copia)
    raizes = [copia, *(Path(r) for r in env["PYTHONPATH"].split(":") if r)]
    visto_saida: dict[int, str] = {}
    for i, a in alvos:
        if not cita_o_repositorio(a["teste"], copia, raizes):
            a["rebaixado"] = "o teste não cita caminho nem módulo do repositório"
            continue
        arquivo = copia / ".revisor" / "achados" / f"test_achado_{i}.py"
        perfil_do_achado, env_do_achado, caidas = ambiente_do_comando(copia, a["teste"], perfil, env)
        if caidas:  # sem o Node, a falha não seria do PR: não se roda, e o motivo vai escrito
            a["rebaixado"] = "; ".join(caidas.values())
            continue
        pytest_ = "def test_" in a["teste"]
        if pytest_:
            arquivo.parent.mkdir(parents=True, exist_ok=True)
            arquivo.write_text(a["teste"], encoding="utf-8")
        comando = [str(python), "-m", "pytest", "-p", "no:cacheprovider", "-q", str(arquivo.relative_to(copia))] if pytest_ \
            else ["bash", "-c", a["teste"]]

        def falha(comando=comando, pytest_=pytest_, perfil=perfil_do_achado, env=env_do_achado, i=i) -> tuple[int, list[str]]:  # o que duas rodadas têm de igual: a saída e, no pytest, as linhas do erro
            proc = run([SANDBOX, "-f", str(perfil), *comando], cwd=copia, env=env, timeout=LIMITE_TESTE)
            linhas = (proc.stdout + proc.stderr).splitlines()
            visto_saida.setdefault(i, "\n".join(linhas[-5:]))
            if saidas is not None:  # a primeira rodada é a do teste; a segunda é o controle
                saidas.setdefault(i, (proc.returncode, "\n".join(linhas[-40:])))
            return proc.returncode, [x for x in linhas if x.startswith("E ")] if pytest_ else linhas

        try:
            visto = falha()
            codigo = visto[0]
        except subprocess.TimeoutExpired:
            a["rebaixado"] = "estouro"
        except OSError:
            a["rebaixado"] = "ambiente"
        else:
            if codigo not in (0, 1):  # lista do que vale: só 0 e 1 medem; coleta do pytest (2, 5) é do teste, o resto é ambiente
                a["rebaixado"] = "coleta" if pytest_ and codigo in (2, 5) else "ambiente"
            elif codigo and (visto[1] or not pytest_) and falha_sozinho(a["teste"], copia, raizes, visto, falha):  # pytest sem linha `E `: não rodou
                a["rebaixado"] = FALHA_SOZINHO
            elif pytest_ and not codigo and not re.search(r"\b\d+ passed\b", visto_saida.get(i, "")):
                a["rebaixado"] = "o pytest não executou teste nenhum"  # só `skip`: sair 0 não é não mostrar o defeito
            else:
                a["medido"] = "nao_reproduz" if codigo == 0 else "reproduz"
    return saida


def fichas_mudadas(base: str, head: str, root: Path = ROOT) -> dict[str, str | None]:
    """As fichas que o PR audita (§3.7): `docs/frentes/DEV-*.md` que muda de conteúdo (ignorando só o valor de `estado`)
    ou chega a `PRONTA`. Valor: o texto no head, `None` se a ficha foi apagada."""
    def git(*args: str) -> str:
        return run(["git", *args], cwd=root, check=True).stdout

    def ler(ref: str, caminho: str) -> str | None:
        proc = run(["git", "show", f"{ref}:{caminho}"], cwd=root)
        return proc.stdout if proc.returncode == 0 else None

    def estado(texto: str | None) -> str | None:
        achou = re.search(r'"estado"\s*:\s*"([^"]*)"', texto or "")
        return achou.group(1) if achou else None

    def sem_estado(texto: str | None) -> str | None:
        return None if texto is None else re.sub(r'("estado"\s*:\s*)"[^"]*"', r'\1""', texto, count=1)

    achadas, origem = {}, git("merge-base", base, head).strip()
    for caminho in git("diff", "--name-only", "--no-renames", f"{base}...{head}", "--", FRENTES_DIR.as_posix()).split():
        if re.fullmatch(r"docs/frentes/DEV-[^/]+\.md", caminho):
            antes, depois = ler(origem, caminho), ler(head, caminho)
            if sem_estado(antes) != sem_estado(depois) or (estado(depois) == "PRONTA" and estado(antes) != "PRONTA"):
                achadas[caminho] = depois
    return achadas


def separar_rapidas(fichas: dict[str, str | None], vigente: bool) -> tuple[frozenset[str], dict[str, str | None]]:
    """(ids das fichas de trilho rápido, fichas que ainda são auditoria). A ficha do trilho rápido entra no PR do código
    (DEV-2026-308): é a spec da revisão de código, não um PR de auditoria. Com a tag go-live-v1, tudo é auditoria."""
    rapidas = set()
    for caminho, texto in fichas.items():
        try:
            if vigente and texto is not None and cabecalho(texto).get("trilho") == "rapido":
                rapidas.add(Path(caminho).stem)
        except ValueError:
            continue
    return frozenset(rapidas), {c: t for c, t in fichas.items() if Path(c).stem not in rapidas}


def fichas_auditadas(base: str, head: str, root: Path = ROOT) -> tuple[frozenset[str], dict[str, str | None]]:
    """`separar_rapidas` das `fichas_mudadas` do PR, com a vigência do trilho lida do checkout."""
    return separar_rapidas(fichas_mudadas(base, head, root), trilho_rapido_vigente(root))


def ambiente_do_comando(copia: Path, comando: str, perfil: Path, env: dict) -> tuple[Path, dict, dict[str, str]]:
    """(perfil, env, superfícies que não ficaram prontas) para rodar `comando` (prova ou teste de achado): o que cita
    superfície ganha o Node dela (#4532); o que não cita roda como está."""
    sups = superficies_da_prova(copia, comando)
    if not sups:
        return perfil, env, {}
    caidas = preparar_superficies(copia, sups)
    try:
        node, perfil = ambiente_do_node(copia), perfil_do_node(copia)
    except Indisponivel as exc:
        return perfil, env, dict.fromkeys(sups, f"{NAO_RODOU}: {exc}")
    bins = [str(copia / s / "node_modules/.bin") for s in sups if s not in caidas]
    return perfil, {**env, **{k: node[k] for k in node if k not in env}, "PATH": ":".join([*bins, node["PATH"]])}, caidas


def confere_provas(copia: Path, caminho: str, provas: list[dict]) -> list[dict]:
    """Roda cada prova da ficha no sandbox, na cópia; prova com saída diferente da declarada vira achado da máquina."""
    if not provas:
        return []
    python, perfil, env = ambiente_da_medicao(copia)
    env = {**env, "SHOPMAN_PROVA_OFFLINE": "1"}  # a prova roda sem rede (§8); a ficha pode usar o retrato real declarado
    achados = []
    for prova in provas:
        perfil_da_prova, env_da_prova, caidas = ambiente_do_comando(copia, prova["comando"], perfil, env)
        try:
            codigo = run([SANDBOX, "-f", str(perfil_da_prova), "bash", "-c", prova["comando"]], cwd=copia, env=env_da_prova,
                         timeout=LIMITE_TESTE).returncode
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise Indisponivel(f"a prova `{prova['comando']}` não rodou: {exc}") from exc
        if codigo != prova["saida"]:  # com a preparação caída, a falha não é do PR: diz que o aceite não rodou e por quê
            achados += achados_sem_node(caidas) if caidas else [
                achado_da_maquina(caminho, f"a prova `{prova['comando']}` saiu {codigo}, a ficha declara {prova['saida']}")]
    return achados


def medir_provas(copia: Path, fichas: dict[str, str | None]) -> tuple[list[dict], str, dict]:
    """As provas de cada ficha mudada que existe no head; a apagada não tem o que rodar (só o modelo a audita)."""
    achados, rodadas = [], []
    for caminho, texto in fichas.items():
        try:
            provas = (cabecalho(texto).get("provas") or []) if texto else []
        except ValueError:
            provas = []  # ficha ilegível é da `check_frentes`, não das provas
        achados += confere_provas(copia, caminho, provas)
        rodadas.append(f"{caminho}: {len(provas)} prova(s)")
    return achados, "; ".join(rodadas), {}


def reprova(a: dict, auditoria: bool) -> bool:
    """REPROVA: `defeito` importante visto (`reproduz` ou `maquina`); na auditoria, também a `lacuna` importante (a ficha é o produto)."""
    visto = a.get("classe") == "defeito" and a.get("medido") in ("reproduz", "maquina")
    return a["gravidade"] == "importante" and (visto or (auditoria and a.get("classe") == "lacuna"))


def falta_medir(dado: dict) -> list[dict]:
    """Os defeitos importantes do modelo que a máquina não mediu: não reprovam (§3.7) e também não aprovam. A nota da
    própria máquina (superfície que não ficou pronta) não tem teste que se rode e não entra."""
    return [a for a in dado["achados"] if a["gravidade"] == "importante" and a.get("classe") == "defeito"
            and a.get("medido") == "nao_medido" and not a["cenario"].startswith("medido pelo revisor.py:")]


def status_do_veredito(pr: int, head: str, arvore: str, revisor_: str, estado: str, tipo: str, gh) -> None:
    descricao = f"{revisor_} · árvore {arvore} · PR #{pr} · {tipo}"  # o fim é o que `rodadas_publicadas` lê
    frase = "medir: revisor.py medir · "
    if estado == "pending" and len(frase + descricao) <= 140:  # o limite do GitHub
        descricao = frase + descricao
    gh("api", "-X", "POST", f"repos/{repo_slug()}/statuses/{head}", "-f", f"state={estado}",
       "-f", f"context={CONTEXTO}", "-f", f"description={descricao}")


def com_medicao(dado: dict, medicao: tuple[list[dict], str, dict] | None, auditoria: bool = False) -> dict:
    """O veredito, numa função só: os achados da máquina na frente, no teto do esquema; REPROVA se e só se `reprova`.
    O achado que a máquina não mediu (ambiente, estouro) vai publicado `nao_medido` com o `rebaixado`, sem reprovar
    (§3.7); nunca some com o veredito (#5262)."""
    achados, resultado, _ = medicao or ([], "", {})
    teto = json.loads(SCHEMA.read_text(encoding="utf-8"))["properties"]["achados"]["maxItems"]
    todos = (achados + dado["achados"])[:teto]
    aceite = {**dado["aceite_rodado"], "resultado": f"{dado['aceite_rodado']['resultado']}; pendentes: {resultado}"} if medicao else dado["aceite_rodado"]
    return {**dado, "achados": todos, "veredito": "REPROVA" if any(reprova(a, auditoria) for a in todos) else "APROVA", "aceite_rodado": aceite}


def decidir(dado: dict, head: str, medicao: tuple[list[dict], str, dict] | None, auditoria: bool = False) -> dict:
    """Mede o `teste` de cada achado do modelo (numa cópia própria do head) e decide o veredito."""
    achados = [{k: v for k, v in a.items() if k not in ("medido", "rebaixado")} for a in dado["achados"]]
    mede = any(a["gravidade"] == "importante" and a["classe"] == "defeito" and a["teste"].strip() for a in achados)
    achados = na_copia(ROOT, head, lambda copia: medir_testes(copia, achados)) if mede else [{**a, "medido": "nao_medido"} for a in achados]
    return com_medicao({**dado, "achados": achados}, medicao, auditoria)


TETO_LACUNA_AUDITORIA = 2  # §3.7: a lacuna importante reprova nas duas primeiras rodadas do PR; depois fica só no veredito publicado


FORCE_PUSHES = ("query($owner:String!,$name:String!,$number:Int!,$endCursor:String){repository(owner:$owner,name:$name){"
                "pullRequest(number:$number){timelineItems(itemTypes:[HEAD_REF_FORCE_PUSHED_EVENT],first:100,after:$endCursor){"
                "pageInfo{hasNextPage endCursor} nodes{... on HeadRefForcePushedEvent{beforeCommit{oid}}}}}}}")


def commits_que_o_pr_teve(pr: int, gh=gh) -> list[str]:
    """Os commits do PR hoje e os que um force-push ou squash tirou dele (o GitHub os guarda; DEV-2026-246)."""
    info = json.loads(gh("pr", "view", str(pr), "-R", repo_slug(), "--json", "commits,baseRefOid"))
    commits = [c["oid"] for c in info.get("commits", [])]
    dono, nome = repo_slug().split("/")
    paginas = json.loads(gh("api", "graphql", "--paginate", "--slurp", "-f", f"query={FORCE_PUSHES}",
                            "-F", f"owner={dono}", "-F", f"name={nome}", "-F", f"number={pr}"))
    for pagina in paginas:
        for evento in pagina["data"]["repository"]["pullRequest"]["timelineItems"]["nodes"]:
            if antes := (evento.get("beforeCommit") or {}).get("oid"):  # entra mesmo se a base já o contém (compare vazio)
                historico = json.loads(gh("api", "--paginate", "--slurp", f"repos/{repo_slug()}/compare/{info['baseRefOid']}...{antes}?per_page=100"))
                commits += [antes, *(c["sha"] for parte in historico for c in parte.get("commits", []))]
    return list(dict.fromkeys(commits))


def rodadas_publicadas(pr: int, gh=gh) -> int:
    """Árvores distintas com status `revisor` success ou failure de auditoria deste PR, em todo commit que ele teve (a
    rodada; comentário não conta, qualquer um o escreve). Status sem marca é anterior à DEV-2026-246 e conta como antes."""
    arvores: set[str] = set()
    for oid in commits_que_o_pr_teve(pr, gh):
        paginas = json.loads(gh("api", "--paginate", "--slurp", f"repos/{repo_slug()}/commits/{oid}/statuses?per_page=100"))
        for st in (s for pagina in paginas for s in pagina):  # todos: o `/status` combinado guarda só o mais novo por contexto
            m = re.search(r"árvore ([0-9a-f]{40})(?: · PR #(\d+) · (\w+))?$", st.get("description") or "")
            if st.get("context") == CONTEXTO and st.get("state") in ("success", "failure") and m and (
                    m[2] is None or (int(m[2]) == pr and m[3] == "auditoria")):
                arvores.add(m[1])
    return len(arvores)


def lacunas_registradas(issue: dict) -> list:
    """Os itens das listas JSON do corpo e dos comentários da issue; texto que não é lista JSON não conta."""
    itens = []
    for texto in [issue.get("body") or "", *((c.get("body") or "") for c in issue.get("comments") or [])]:
        try:
            dado = json.loads(texto)
        except ValueError:
            continue
        itens += dado if isinstance(dado, list) else []
    return itens


def teto_atingido(dado: dict, fichas: dict, pr: int, gh=gh) -> bool:
    """Auditoria no teto de rodadas. Só consulta o GitHub quando há lacuna importante a pesar: sem ela, o teto não
    muda o veredito nem abre issue."""
    lacuna = any(a["gravidade"] == "importante" and a.get("classe") == "lacuna" for a in dado["achados"])
    return bool(fichas) and lacuna and rodadas_publicadas(pr, gh) >= TETO_LACUNA_AUDITORIA


TITULO_DAS_LACUNAS = "Lacunas da auditoria"
NOTA_DE_LACUNAS = ("Lacunas importantes sem teste que a máquina visse falhar: este PR fecha uma lista de lacunas da auditoria, "
                   "então elas ficam só no veredito, sem issue nova (#4991).\n")


def fecha_lista_de_lacunas(corpo: str, gh=gh) -> bool:
    """O corpo do PR traz `Closes #N` (ou Fixes/Resolves) de uma issue cujo título abre com "Lacunas da auditoria"."""
    for numero in dict.fromkeys(re.findall(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s*:?\s+#(\d+)", corpo or "", re.IGNORECASE)):
        try:
            titulo = json.loads(gh("issue", "view", numero, "-R", repo_slug(), "--json", "title")).get("title") or ""
        except (subprocess.CalledProcessError, ValueError, AttributeError):
            continue
        if titulo.startswith(TITULO_DAS_LACUNAS):
            return True
    return False


def regra_das_lacunas(dado: dict, fichas: dict, pr: int, corpo: str, gh=gh) -> tuple[bool, list[dict], str]:
    """(rebaixada, lacunas para a issue, nota do veredito). PR que fecha lista de lacunas: a lacuna importante não reprova
    nem abre issue (DEV-2026-188: aceite não se reprova por falta de cobertura); o `defeito` com teste visto falhar não muda."""
    if bool(fichas) and any(a["gravidade"] == "importante" and a.get("classe") == "lacuna" for a in dado["achados"]) \
            and fecha_lista_de_lacunas(corpo, gh):
        return True, [], NOTA_DE_LACUNAS
    rebaixada = teto_atingido(dado, fichas, pr, gh)
    return rebaixada, lacunas_rebaixadas(dado, rebaixada), ""


def lacunas_rebaixadas(dado: dict, rebaixada: bool) -> list[dict]:
    """As lacunas importantes que o teto de rodadas deixou de fazer reprovar (K2: viram issue, não somem)."""
    return [a for a in dado["achados"] if rebaixada and a["gravidade"] == "importante" and a.get("classe") == "lacuna"]


# ── Revisor convergente (DEV-2026-308): da segunda rodada em diante, o escopo só encolhe ──

MODO_CONVERGENTE = (
    "\n## Modo desta revisão: rodada convergente\n"
    "Este PR já tem veredito publicado (árvore {arvore}). `.revisor/anteriores.json` traz os achados dele e "
    "`.revisor/interdiff.patch` o que mudou desde aquela árvore. Faça só duas coisas: (a) para cada achado anterior, "
    "confira se ainda vale; se vale, repita-o com o arquivo e a linha de hoje e comece o `cenario` com `[anterior N]` "
    "(N é a posição dele na lista, a partir de 1); se foi resolvido, não o repita; "
    "(b) procure defeito só nas linhas que o interdiff muda. Achado novo fora do interdiff que não é um anterior "
    "não bloqueia: a máquina o rebaixa a `menor`, e ele vira comentário no PR, nunca issue.\n")
JANELA_ANTERIOR = 20  # linhas: um achado anterior que continua pode ter andado com o que o interdiff mudou acima dele
FORA_DO_ESCOPO = "[fora do escopo da rodada convergente: nem achado anterior nem linha do interdiff] "
MARCA_ANTERIOR = re.compile(r"^\[anterior (\d+)\]")
VEREDITO_NO_COMENTARIO = re.compile(r"^Revisor .*?```json\n(.*?)\n```", re.DOTALL)
QUEM_PUBLICA = ("OWNER", "MEMBER", "COLLABORATOR")  # o `veredito` publica com o login do dono; comentário de fora não conta


def vereditos_publicados(pr: int, gh=gh) -> list[dict]:
    """Os vereditos que o `veredito` publicou como comentário no PR, do mais velho ao mais novo."""
    paginas = json.loads(gh("api", "--paginate", "--slurp", f"repos/{repo_slug()}/issues/{pr}/comments?per_page=100"))
    achados = []
    for comentario in (c for pagina in paginas for c in pagina):
        casou = VEREDITO_NO_COMENTARIO.match(comentario.get("body") or "")
        if not casou or comentario.get("author_association") not in QUEM_PUBLICA:
            continue
        try:
            dado = json.loads(casou.group(1))
        except ValueError:
            continue
        if isinstance(dado, dict) and dado.get("pr") == pr and not validar(dado, pr=pr):
            achados.append(dado)
    return achados


def blocos(interdiff: str) -> dict[str, list[tuple[int, int, int, int]]]:
    """Por arquivo do head, os blocos do interdiff (`-U0`): (início antes, linhas antes, início depois, linhas depois)."""
    achados: dict[str, list[tuple[int, int, int, int]]] = {}
    arquivo = None
    for linha in interdiff.splitlines():
        if linha.startswith("+++ "):
            arquivo = linha[6:] if linha.startswith("+++ b/") else None
        elif (hunk := re.match(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", linha)) and arquivo:
            velho, nv, novo, nn = (int(g) if g is not None else 1 for g in hunk.groups())
            achados.setdefault(arquivo, []).append((velho, nv, novo, nn))
    return achados


def linhas_mudadas(interdiff: str) -> dict[str, set[int]]:
    """Por arquivo do head, as linhas que o interdiff (`-U0`) acrescenta ou onde apaga."""
    return {arq: {n for _, _, novo, nn in bs for n in range(novo, novo + max(nn, 1))} for arq, bs in blocos(interdiff).items()}


def linha_de_hoje(linha: int, blocos_do_arquivo: list[tuple[int, int, int, int]]) -> int:
    """Onde a `linha` da árvore anterior está no head: soma o que cada bloco acima dela acrescentou ou tirou."""
    return linha + sum(nn - nv for velho, nv, _, nn in blocos_do_arquivo if linha >= velho + (nv or 1))


def rodada_convergente(pr: int, head: str, base: str, gh=gh, root: Path = ROOT) -> dict | None:
    """O escopo da rodada 2 em diante: os achados do último veredito publicado e o interdiff desde a árvore dele; None
    na primeira rodada, ou se a árvore anterior não se acha mais em commit nenhum do PR (aí a revisão é inteira)."""
    try:
        vereditos = vereditos_publicados(pr, gh)
    except (subprocess.CalledProcessError, ValueError):  # sem ler os vereditos de antes: revisão inteira, nunca menor
        return None
    if not vereditos:
        return None
    anterior = vereditos[-1]
    try:
        commits = commits_que_o_pr_teve(pr, gh)
        no_repositorio(root, *commits)
    except (subprocess.CalledProcessError, ValueError, KeyError):
        return None
    commit = next((c for c in commits if run(["git", "rev-parse", f"{c}^{{tree}}"], cwd=root).stdout.strip() == anterior["arvore"]), None)
    if commit is None:
        return None
    arquivos = run(["git", "diff", "--name-only", f"{base}...{head}"], cwd=root, check=True).stdout.split()
    interdiff = run(["git", "diff", "-U0", commit, head, "--", *arquivos], cwd=root, check=True).stdout if arquivos else ""
    return {"arvore": anterior["arvore"], "anteriores": anterior["achados"], "interdiff": interdiff,
            "mudadas": linhas_mudadas(interdiff), "blocos": blocos(interdiff)}


def convergir(dado: dict, conv: dict) -> dict:
    """Rebaixa a `menor` o achado importante que não é um anterior nem cai numa linha do interdiff: a rodada só verifica
    o que já achou e olha o que mudou, e por isso converge. O anterior é o que o revisor marca `[anterior N]` no
    `cenario`, apontando um achado importante da rodada de antes, no mesmo arquivo e até `JANELA_ANTERIOR` linhas da
    linha dele levada ao head pelos blocos do interdiff (sem os blocos, basta o arquivo). Achado novo perto de um
    anterior, sem a marca, não é continuação."""
    todos_blocos = conv.get("blocos")

    def continua(a: dict) -> bool:
        marca = MARCA_ANTERIOR.match(a["cenario"])
        n = int(marca.group(1)) if marca else 0
        if not 1 <= n <= len(conv["anteriores"]):
            return False
        p = conv["anteriores"][n - 1]
        if p.get("gravidade") != "importante" or p["arquivo"] != a["arquivo"]:
            return False
        return todos_blocos is None or abs(
            linha_de_hoje(p["linha"], todos_blocos.get(a["arquivo"], [])) - a["linha"]) <= JANELA_ANTERIOR

    def no_escopo(a: dict) -> bool:
        return a["linha"] in conv["mudadas"].get(a["arquivo"], ()) or continua(a)

    return {**dado, "achados": [a if a["gravidade"] != "importante" or no_escopo(a) else
                                {**a, "gravidade": "menor", "cenario": FORA_DO_ESCOPO + a["cenario"]} for a in dado["achados"]]}


def cmd_rodar(args) -> int:
    cego, saida = getattr(args, "cego", False), getattr(args, "saida", None)
    if cego and not saida:
        print("✗ --cego pede --saida <dir>: o veredito às cegas nunca é publicado", file=sys.stderr)
        return 2
    info = json.loads(gh("pr", "view", str(args.pr), "-R", repo_slug(), "--json", "headRefOid,baseRefOid,title,body"))
    head, base = info["headRefOid"], info["baseRefOid"]
    no_repositorio(ROOT, head, base)
    arvore = run(["git", "rev-parse", f"{head}^{{tree}}"], cwd=ROOT, check=True).stdout.strip()
    _VISTO.update(head=head, arvore=arvore)
    publica = not (cego or args.sem_publicar)  # o executor (`--sem-publicar`) e o teste às cegas nunca publicam, nem o erro
    if publica and (vale := publicado(head, arvore, gh, args.pr)):
        print(f"✗ {vale}", file=sys.stderr)
        return 3
    diff = run(["git", "diff", f"{base}...{head}"], cwd=ROOT, check=True).stdout
    tocados = run(["git", "diff", "--name-only", "--no-renames", f"{base}...{head}"], cwd=ROOT, check=True).stdout.split()
    config = configuracao()
    rapidas, fichas = fichas_auditadas(base, head)  # fichas não vazio: modo auditoria (§3.7), o diff é a ficha
    conv = None if (fichas or cego) else rodada_convergente(args.pr, head, base)  # rodada 2 em diante
    ordem = ordem_do_revisor()
    medidas: dict = {"custo": None}
    caidos: list[str] = []
    inicio = time.monotonic()

    def tudo(copia: Path, main: Path | None) -> dict:
        frentes = main or copia  # as frentes do origin/main quando o PR cita uma tarefa (#4016)
        try:
            spec, executor = ((args.spec.read_text(encoding="utf-8"), None) if args.spec
                              else ("# Fichas auditadas\n\n" + "\n\n".join(f"## {c}\n\n{t or '(apagada neste PR)'}" for c, t in fichas.items()), None) if fichas
                              else spec_do_pr(frentes, info["title"], info["body"] or "", rapidas))
        except ValueError as exc:
            raise Indisponivel(str(exc)) from exc  # frente ou tarefa que não se determina: revisor fora (saída 2)
        medidas["spec"] = spec
        lei = "" if fichas and not args.spec else lei_da_spec(args.spec.read_text(encoding="utf-8") if args.spec else None,
                                                               info["body"] or "", frentes, rapidas)
        ordem_pedida = ordem + (f"\n## Constituição\n{lei}" if lei.strip() else "") + (
            "\n## Modo desta revisão\nAuditoria de ficha: siga a ordem do modo auditoria; o `diff.patch` é a ficha.\n" if fichas else "") + (
            MODO_CONVERGENTE.format(arvore=conv["arvore"][:12]) if conv else "")
        if not fichas:  # na auditoria, só depois de haver auditor: sem ele não se mede nada (saída 3, haja sandbox ou não)
            medidas["medicao"] = medir_pr(frentes, info["body"] or "", head, base, None, rapidas)  # antes do modelo
        extras = (("anteriores.json", json.dumps(conv["anteriores"], ensure_ascii=False, indent=2)),
                  ("interdiff.patch", conv["interdiff"])) if conv else ()
        if not fichas:  # o aceite de frontend roda na cópia do modelo (#4532); o que não fica pronto vai ao veredito
            medidas["sem_node"] = node_na_copia(copia, tocados)
            ordem_pedida += node_no_pedido(copia, tocados, medidas["sem_node"])
        for nome, texto in (("diff.patch", diff), ("spec.md", spec), ("ordem.md", ordem_pedida), *extras):
            (copia / ".revisor" / nome).write_text(texto, encoding="utf-8")
        auditor = config.get("auditor", [])  # nunca Claude: quem escreve ficha é o Chefe
        nomes, aviso = cadeia(auditor if fichas else config["ordem"], args.revisor if not fichas or args.revisor in auditor else None, executor)
        nomes = nomes[:1] if cego else nomes  # às cegas o candidato é medido sozinho: sem reserva
        print(*([f"ℹ️ {aviso}"] if aviso else []), f"ℹ️ revisor: {' → '.join(nomes)}", sep="\n", file=sys.stderr)
        for nome in nomes:
            try:
                resposta = revisar(nome, copia, ordem_pedida, args.pr, arvore, medidas)
            except Indisponivel as exc:
                if not isinstance(exc, Ocupado):  # esperar a vez não é revisor parado: nem abre nem muda a issue
                    avisar_dono(nome, str(exc), args.pr, arvore)  # às cegas também: mesmo CLI, mesmo saldo
                if cego:
                    raise
                caidos.append(nome)
                print(f"⚠️ {nome} fora: {exc}", file=sys.stderr)
            else:
                avisar_dono(nome, None, args.pr, arvore)
                if fichas:  # a falta de ambiente da medição é revisor fora (saída 2), não o auditor que caiu
                    medidas["medicao"] = medir_pr(copia, info["body"] or "", head, base, fichas)
                return resposta
        raise Indisponivel("nenhum revisor na ordem") if cego else TodosFora(", ".join(caidos))

    pasta = Path(saida) if saida else SAIDA
    lacunas: list[dict] = []
    nota = ""
    try:
        with frentes_do_pr(info["body"] or "", fichas, rapidas) as main:
            dado = na_copia(ROOT, head, lambda copia: tudo(copia, main))
        if conv:  # antes da medição: o que ficou fora do escopo da rodada não vai à máquina como bloqueio
            dado = convergir(dado, conv)
        if not cego:  # às cegas a medição vai só ao .meta.json: o candidato se mede sozinho
            rebaixada, lacunas, nota = regra_das_lacunas(dado, fichas, args.pr, info["body"] or "", gh)  # dos achados do modelo, antes do corte da medição no teto
            dado = decidir(dado, head, medidas.get("medicao"), bool(fichas) and not rebaixada)
        if sem_node := medidas.get("sem_node"):  # depois da decisão: `nao_medido` não reprova, e não some no teto
            teto = json.loads(SCHEMA.read_text(encoding="utf-8"))["properties"]["achados"]["maxItems"]
            dado = {**dado, "achados": (sem_node + dado["achados"])[:teto]}
    except TodosFora:
        if fichas:
            return sem_veredito(args.pr, head, arvore, f"auditor fora ({', '.join(caidos)}): rode de novo (a auditoria nunca cai para Claude)",
                                3, publica, gh)
        return sem_veredito(args.pr, head, arvore, f"todos os revisores fora ({', '.join(caidos) or 'nenhum na ordem'}): revisão interina pelo Chefe",
                            interino(pasta, args.pr, arvore, caidos, medidas["spec"], diff), publica, gh)
    except Indisponivel as exc:
        if not cego:
            return sem_veredito(args.pr, head, arvore, f"revisor indisponível: {exc}", 2, publica, gh)
        print(f"✗ revisor indisponível: {exc}", file=sys.stderr)
        nome = medidas.get("revisor") or args.revisor or config["ordem"][0]  # às cegas, só o .meta.json, nunca um JSON de veredito
        Path(saida).mkdir(parents=True, exist_ok=True)
        meta = {"pr": args.pr, "revisor": nome, "indisponivel": str(exc)}
        (Path(saida) / f"{args.pr}-{arvore[:12]}-{nome}.meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return 2
    except ValueError as exc:
        return sem_veredito(args.pr, head, arvore, f"resposta inválida duas vezes, rode de novo: {exc}", 3, publica, gh)
    medicao = medidas.get("medicao")
    # quem de fato revisou e quem caiu antes, no próprio JSON (o esquema não tem campo para isso)
    dado = {k: v for k, v in dado.items() if k != "modelo"}  # o modelo que escreveu não vale: só o da configuração
    if medidas["revisor"] == "deepseek" and medidas.get("modelo"):
        dado["modelo"] = medidas["modelo"]  # depois da validação, só para quem respondeu pelo `dsh`
    dado = {**dado, "revisor": medidas["revisor"] + (f" (caídos: {', '.join(caidos)})" if caidos else "")}
    if cego:  # a marca vai no próprio JSON: copiar só o arquivo não libera a publicação
        dado = {**dado, "revisor": f"{dado['revisor']}{MARCA_CEGO}"}
    pasta.mkdir(parents=True, exist_ok=True)
    arquivo = pasta / f"{args.pr}-{arvore[:12]}-{medidas['revisor']}.json"  # dois revisores em paralelo não se sobrescrevem
    arquivo.write_text(json.dumps(dado, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    meta = {"pr": args.pr, "revisor": medidas["revisor"], "caidos": caidos, "segundos": round(time.monotonic() - inicio, 1),
            "custo": medidas["custo"], **({"medicao": {"achados": medicao[0], "resultado": medicao[1]}} if medicao else {})}
    arquivo.with_suffix(".meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if medicao:
        guardar_crua(arquivo, medicao)
    print(f"{dado['veredito']} ({dado['revisor']}, árvore {arvore[:12]}, {len(dado['achados'])} achado(s)): {arquivo}")
    if not (cego or args.sem_publicar) and (falha := cmd_veredito(argparse.Namespace(pr=args.pr, arquivo=arquivo), gh=gh, medir=False, lacunas=lacunas,
                                                                 auditoria=bool(fichas), nota=nota)):
        return falha
    if dado["veredito"] == "APROVA" and falta_medir(dado):
        print(f"ℹ️ há defeito importante sem medida: publicado fica pendente até `revisor.py medir --pr {args.pr}`")
        return 0 if (cego or args.sem_publicar) else 1
    return 0 if dado["veredito"] == "APROVA" else 1


def interino(pasta: Path, pr: int, arvore: str, caidos: list[str], spec: str, diff: str) -> int:
    """Toda a cadeia caiu: grava o pedido de revisão interina (a cópia some; spec e diff ficam ao lado) e sai 3."""
    pasta.mkdir(parents=True, exist_ok=True)
    prefixo = pasta / f"{pr}-{arvore[:12]}"
    spec_path, diff_path = Path(f"{prefixo}-spec.md"), Path(f"{prefixo}-diff.patch")
    spec_path.write_text(spec, encoding="utf-8")
    diff_path.write_text(diff, encoding="utf-8")
    pedido_ = {"pr": pr, "arvore": arvore, "caidos": caidos, "spec_path": str(spec_path), "diff_path": str(diff_path)}
    Path(f"{prefixo}-interino.json").write_text(json.dumps(pedido_, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"✗ todos os revisores fora ({', '.join(caidos) or 'nenhum na ordem'}): revisão interina pelo Chefe. Ele roda "
          "o agente revisor (.claude/agents/revisor.md) na sessão e publica com: python3 scripts/revisor.py veredito "
          f"--pr {pr} --arquivo {prefixo}-interino-claude.json (pedido em {prefixo}-interino.json; "
          f"\"revisor\": \"interino-claude\", \"arvore\": \"{arvore}\")", file=sys.stderr)
    return 3


# ── Publicação e T4 ──


_VISTO: dict[str, str] = {}  # head e árvore da primeira leitura do comando em curso


def arvore_do_head(pr: int, gh=gh) -> tuple[str, str]:
    head = json.loads(gh("pr", "view", str(pr), "-R", repo_slug(), "--json", "headRefOid"))["headRefOid"]
    arvore = gh("api", f"repos/{repo_slug()}/commits/{head}", "--jq", ".commit.tree.sha")
    _VISTO.setdefault("head", head), _VISTO.setdefault("arvore", arvore)  # a primeira leitura vale para a saída por exceção
    return head, arvore


def veredito_da_arvore(head: str, arvore: str, gh=gh, pr: int | None = None) -> dict | None:
    """O status `revisor` success, failure ou pending da ÁRVORE em qualquer commit do PR (commit vazio muda o SHA e mantém
    a árvore); o decidido vence o pendente, e status de commit com outra árvore não conta. Uma busca só, para `publicado`
    e para a `t4`."""
    commits = [head]
    if pr is not None:
        commits = [c["oid"] for c in json.loads(gh("pr", "view", str(pr), "-R", repo_slug(), "--json", "commits")).get("commits", [])] or commits
    pendente = None
    for oid in dict.fromkeys([*commits, head]):
        status = json.loads(gh("api", f"repos/{repo_slug()}/commits/{oid}/status")).get("statuses", [])
        for achou in (s for s in status if s.get("context") == CONTEXTO and arvore in (s.get("description") or "")):
            if achou.get("state") in ("success", "failure"):
                return achou
            if achou.get("state") == "pending":
                pendente = achou
    return pendente


def publicado(head: str, arvore: str, gh=gh, pr: int | None = None) -> str | None:
    """Quando a árvore já tem veredito publicado: o que vale."""
    achou = veredito_da_arvore(head, arvore, gh, pr)
    return achou and f"a árvore {arvore[:12]} já tem veredito publicado ({achou['state']}, {achou['description']}): esse vale"


def sem_veredito(pr: int, head: str, arvore: str, motivo: str, codigo: int, publicar: bool = True, gh=gh) -> int:
    """Saída sem veredito possível (#5262): diz o motivo e, se publica, marca o status `revisor` failure com ele no head.
    A descrição leva só o prefixo da árvore: não é veredito (a T4 segue recusando) e a mesma árvore roda de novo. A
    árvore que já tem veredito fica como está: o status do erro não passa por cima do que vale."""
    print(f"✗ {motivo}", file=sys.stderr)
    if publicar:
        try:
            vale = None
            with contextlib.suppress(Exception):  # leitura auxiliar, só tentativa: o essencial é o head e a árvore; o erro só falha
                vale = publicado(head, arvore, gh, pr)
            if not vale:
                gh("api", "-X", "POST", f"repos/{repo_slug()}/statuses/{head}", "-f", "state=failure", "-f", f"context={CONTEXTO}",
                   "-f", f"description={f'sem veredito, árvore {arvore[:12]}: {sem_caminho(sem_segredo(motivo))}'[:140]}")
        except (subprocess.CalledProcessError, OSError, ValueError) as exc:
            print(f"✗ o status do erro também não saiu: {exc}", file=sys.stderr)
    return codigo


def cmd_veredito(args, gh=gh, medir: bool = True, lacunas: list[dict] = (), auditoria: bool = False, nota: str = "") -> int:
    try:  # o arquivo é do executor: ilegível ou sem objeto, só recusa, antes de ler o PR e sem tocar o status
        dado = json.loads(Path(args.arquivo).read_text(encoding="utf-8"))
        problema = "" if isinstance(dado, dict) else f"o conteúdo é {type(dado).__name__}, não um objeto JSON"
    except Exception as exc:  # noqa: BLE001  uma só leitura defensiva: qualquer falha ao ler ou decodificar recusa
        problema = f"{type(exc).__name__}: {exc}"
    if problema:
        print(f"✗ arquivo de veredito recusado ({problema}): corrija o --arquivo e rode de novo; o PR não foi tocado", file=sys.stderr)
        return 1
    if str(dado.get("revisor", "")).endswith(MARCA_CEGO):
        print("✗ veredito às cegas (teste da §8) nunca se publica", file=sys.stderr)
        return 1
    head, arvore = arvore_do_head(args.pr, gh)
    erros = validar(dado, pr=args.pr, arvore=arvore)
    if erros:
        print("✗ veredito recusado (commit novo pede veredito novo):\n  - " + "\n  - ".join(erros), file=sys.stderr)
        return 1
    if vale := publicado(head, arvore, gh, args.pr):
        print(f"✗ {vale}", file=sys.stderr)
        return 3
    if medir:  # JSON escrito à mão: a máquina refaz a medição (do arquivo só vêm os achados do modelo) e o veredito
        info = json.loads(gh("pr", "view", str(args.pr), "-R", repo_slug(), "--json", "baseRefOid,body"))
        try:
            no_repositorio(ROOT, head, info["baseRefOid"])
            rapidas, fichas = fichas_auditadas(info["baseRefOid"], head)
            auditoria = bool(fichas)
            if fichas and dado["revisor"].split(" ")[0] not in configuracao().get("auditor", []):
                print(f"✗ auditoria: o revisor {dado['revisor']} está fora da cadeia auditor, nada publicado", file=sys.stderr)
                return 3
            with frentes_do_pr(info.get("body") or "", fichas, rapidas) as main:
                medicao = na_copia(ROOT, head, lambda copia: medir_pr(main or copia, info.get("body") or "", head,
                                                                      info["baseRefOid"], fichas, rapidas))
            if medicao:
                guardar_crua(Path(args.arquivo), medicao)
            rebaixada, lacunas, nota = regra_das_lacunas(dado, fichas, args.pr, info.get("body") or "", gh)  # dos achados do modelo, antes do corte da medição no teto
            dado = decidir(dado, head, medicao, bool(fichas) and not rebaixada)
        except Indisponivel as exc:
            return sem_veredito(args.pr, head, arvore, f"revisor indisponível, rode de novo: {exc}", 2, gh=gh)
    graves = sum(a["gravidade"] == "importante" and a["certeza"] == "CONFIRMADO" for a in dado["achados"])
    sem_medida = sum(a["gravidade"] == "importante" and a.get("medido") == "nao_medido" for a in dado["achados"])
    aviso = nota
    if lacunas:  # antes de publicar: sem a issue, nada sai (saída 3)
        titulo = f"Lacunas da auditoria do PR #{args.pr}"  # uma issue por PR: a árvore muda a cada commit, e a rodada nova acrescenta
        try:
            abertas = json.loads(gh("issue", "list", "-R", repo_slug(), "--label", "ficou-de-fora", "--search", f"{titulo} in:title",
                                    "--limit", "1000", "--json", "number,title,url,body,comments") or "[]")
            do_pr = sorted((i for i in abertas if i["title"] == titulo or i["title"].startswith(f"{titulo}, árvore ")),
                           key=lambda i: i["number"])  # o título antigo leva a árvore; com várias, a mais velha
            if aberta := next(iter(do_pr), None):
                url = aberta["url"]  # a repetição que acha lacuna nova a acrescenta por comentário (K2); nada se edita
                if faltam := [a for a in lacunas if a not in lacunas_registradas(aberta)]:
                    gh("issue", "comment", str(aberta["number"]), "-R", repo_slug(), "--body", json.dumps(faltam, ensure_ascii=False, indent=2))
            else:
                url = gh("issue", "create", "-R", repo_slug(), "--label", "ficou-de-fora", "--title", titulo,
                         "--body", json.dumps(lacunas, ensure_ascii=False, indent=2))
        except subprocess.CalledProcessError as exc:
            return sem_veredito(args.pr, head, arvore, f"a issue das lacunas não abriu, rode de novo: {exc}", 3, gh=gh)
        aviso += f"Lacunas importantes que o teto de rodadas não deixou reprovar: {url}\n"
    pendentes = falta_medir(dado) if dado["veredito"] == "APROVA" else []
    rotulo = "PENDENTE" if pendentes else dado["veredito"]
    if pendentes:
        aviso += (f"**Falta medir {len(pendentes)} defeito(s) importante(s):** rode `python3 scripts/revisor.py medir --pr {args.pr}`. "
                  "Ele roda o teste do achado nesta árvore e publica comando, saída e resultado.\n")
    corpo = (f"Revisor {dado['revisor']}: **{rotulo}** para a árvore `{arvore[:12]}`, "
             f"{len(dado['achados'])} achado(s), {graves} importante(s) confirmado(s)"
             f"{f', {sem_medida} importante(s) que a máquina não mediu (`nao_medido`, o motivo em `rebaixado`)' if sem_medida else ''}.\n{aviso}\n```json\n{json.dumps(dado, ensure_ascii=False, indent=2)}\n```\n")
    gh("pr", "comment", str(args.pr), "-R", repo_slug(), "--body", corpo)
    estado = "pending" if pendentes else "success" if dado["veredito"] == "APROVA" else "failure"
    status_do_veredito(args.pr, head, arvore, dado["revisor"], estado, "auditoria" if auditoria else "código", gh)
    print(f"✓ veredito publicado no PR #{args.pr} e status '{CONTEXTO}' = {estado} em {head[:9]}")
    return 0


def t4(pr: int, gh=gh) -> str | None:
    """A recusa da T4, ou ``None``: status `revisor` success no head, com a árvore exata dele."""
    try:
        info = json.loads(gh("pr", "view", str(pr), "-R", repo_slug(), "--json", "files,author,createdAt,headRefOid,baseRefOid"))
        criado = dt.date.fromisoformat(info["createdAt"][:10]) if info.get("createdAt") else None
        arquivos = [f["path"] for f in info.get("files") or []]
        auditoria = any(re.fullmatch(r"docs/frentes/DEV-[^/]+\.md", f) for f in arquivos)
        if auditoria:  # ficha que muda de conteúdo ou chega a PRONTA não é "PR sem código" (§3.7)
            no_repositorio(ROOT, info["headRefOid"], info["baseRefOid"])
            auditoria = bool(fichas_auditadas(info["baseRefOid"], info["headRefOid"])[1])
        motivo = isencao(None if auditoria else arquivos, (info.get("author") or {}).get("login", ""), criado)
        if motivo:
            print(f"ℹ️ T4: PR #{pr} isento ({motivo})")
            return None
        head, arvore = arvore_do_head(pr, gh)
        vale = veredito_da_arvore(head, arvore, gh, pr)
    except (subprocess.CalledProcessError, OSError, ValueError, KeyError) as exc:
        return f"T4: não deu para ler o veredito do revisor do PR #{pr} ({exc})"
    if vale and vale["state"] == "success":
        return None
    if vale and vale["state"] == "pending":
        return (f"o veredito da árvore {arvore[:12]} está pendente, há defeito importante sem medida: rode "
                f"`python3 scripts/revisor.py medir --pr {pr}`")
    return f"sem veredito APROVA do revisor para a árvore {arvore[:12]}: rode `python3 scripts/revisor.py rodar --pr {pr}`"


def chamar_o_chefe(pr: int, motivo: str, gh) -> None:
    """A medição não decidiu: o status segue pendente, e o PR diz por quê a quem pode tirar dele."""
    texto = (f"Medição do revisor no PR #{pr}: **continua pendente**. Chefe: {motivo} Saídas: conserte o ambiente e rode "
             "`medir` de novo, ou mude a árvore (conserto ou teste de regressão no PR), que ganha veredito novo.")
    print(f"✗ {texto}", file=sys.stderr)
    gh("pr", "comment", str(pr), "-R", repo_slug(), "--body", texto)


def cmd_medir(args, gh=gh) -> int:
    """Tira o pendente por medição, nunca por palavra: roda o teste de cada defeito sem medida do veredito publicado
    da árvore do head, pelo mesmo `medir_testes`. Reproduz: failure. Todos sem reproduzir: success. Senão, pendente."""
    head, arvore = arvore_do_head(args.pr, gh)
    vale = veredito_da_arvore(head, arvore, gh, args.pr)
    dado = next((v for v in reversed(vereditos_publicados(args.pr, gh)) if v.get("arvore") == arvore), None)
    if not (vale and vale["state"] == "pending" and dado):
        print(f"✗ a árvore {arvore[:12]} não tem veredito pendente de medição: nada a medir", file=sys.stderr)
        return 1
    base = json.loads(gh("pr", "view", str(args.pr), "-R", repo_slug(), "--json", "baseRefOid"))["baseRefOid"]
    achados = [{k: v for k, v in a.items() if k not in ("medido", "rebaixado")} for a in falta_medir(dado)]
    if not achados:  # `all([])` aprovaria sem rodar nada
        chamar_o_chefe(args.pr, "o veredito pendente não traz defeito sem medida que se possa rodar.", gh)
        return 1
    saidas: dict[int, tuple[int, str]] = {}
    try:
        no_repositorio(ROOT, head, base)
        medidos = na_copia(ROOT, head, lambda copia: medir_testes(copia, achados, saidas))
    except (Indisponivel, subprocess.CalledProcessError, OSError) as exc:
        chamar_o_chefe(args.pr, f"o teste não rodou: {sem_caminho(sem_segredo(str(exc)))}.", gh)
        return 2
    partes = []
    for i, a in enumerate(medidos):
        codigo, saida = saidas.get(i, (None, ""))
        partes.append(f"### {a['arquivo']}:{a['linha']}: {a['medido']}{' (' + a['rebaixado'] + ')' if a.get('rebaixado') else ''}\n"
                      f"Comando:\n```\n{a['teste'].strip() or '(o achado não trouxe teste)'}\n```\n"
                      f"Saída (código {codigo}):\n```\n{sem_segredo(saida)[-3000:]}\n```")
    estado = "failure" if any(a["medido"] == "reproduz" for a in medidos) else \
        "success" if all(a["medido"] == "nao_reproduz" for a in medidos) else "pending"
    resultado = {"failure": "o teste mostra o defeito", "success": "o teste não mostra o defeito", "pending": "nem tudo rodou"}[estado]
    gh("pr", "comment", str(args.pr), "-R", repo_slug(), "--body",
       (f"Medição do revisor, árvore `{arvore[:12]}`: **{estado}**, {resultado}.\n\n" + "\n\n".join(partes))[:60000])
    if estado == "pending":
        motivo = "; ".join(sorted({a.get("rebaixado") or "achado sem teste" for a in medidos if a["medido"] == "nao_medido"}))
        chamar_o_chefe(args.pr, f"não mediu: {motivo}.", gh)
        return 1
    tipo = "auditoria" if (vale.get("description") or "").endswith("auditoria") else "código"
    status_do_veredito(args.pr, head, arvore, dado["revisor"], estado, tipo, gh)
    print(f"✓ status '{CONTEXTO}' = {estado} em {head[:9]}: {resultado}")
    return 0 if estado == "success" else 1


def cmd_provar(args) -> int:
    """As provas da ficha do checkout (com o que está por commitar), no sandbox, sem modelo; 0 só se todas baterem."""
    ficha = ROOT / FRENTES_DIR / f"{args.frente}.md"
    try:
        provas = cabecalho(ficha.read_text(encoding="utf-8")).get("provas") or []
        with tempfile.TemporaryDirectory() as tmp:  # índice próprio: leva o não rastreado, respeita o .gitignore, não toca o real
            env = {**os.environ, "GIT_INDEX_FILE": f"{tmp}/indice"}
            run(["git", "add", "-A"], cwd=ROOT, env=env)
            head = run(["git", "write-tree"], cwd=ROOT, env=env).stdout.strip()
        achados = na_copia(ROOT, head, lambda copia: confere_provas(copia, f"{FRENTES_DIR}/{args.frente}.md", provas))
    except (OSError, ValueError, Indisponivel, subprocess.CalledProcessError) as exc:
        print(f"✗ provar {args.frente}: {exc}", file=sys.stderr)
        return 2
    print(*(f"✗ {a['cenario']}" for a in achados), f"{len(provas) - len(achados)}/{len(provas)} prova(s) batem", sep="\n")
    return 1 if achados else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="comando", required=True)
    subs = {nome: sub.add_parser(nome) for nome in ("rodar", "veredito", "checar", "medir")}
    for p in subs.values():
        p.add_argument("--pr", type=int, required=True)
    sub.add_parser("provar").add_argument("--frente", required=True)
    subs["rodar"].add_argument("--revisor", choices=REVISORES)
    subs["rodar"].add_argument("--spec", type=Path)
    subs["rodar"].add_argument("--sem-publicar", action="store_true")
    subs["rodar"].add_argument("--cego", action="store_true")
    subs["rodar"].add_argument("--saida", type=Path)
    subs["veredito"].add_argument("--arquivo", type=Path, required=True)
    args = parser.parse_args(argv)
    _VISTO.clear()
    try:
        return despachar(args)
    except Exception as exc:  # o ponto único (#5690): nenhuma exceção termina em traceback, o PR diz o porquê
        motivo = f"erro não previsto, rode de novo: {type(exc).__name__}: {exc}"
        publica = "arvore" in _VISTO and (args.comando == "veredito" or (args.comando == "rodar" and not (args.cego or args.sem_publicar)))
        motivo += "" if "arvore" in _VISTO else " (árvore ainda desconhecida: nada publicado)"
        try:  # a última rede, e não há outra: se nem o status do erro sai, os dois motivos vão ao stderr
            return sem_veredito(getattr(args, "pr", 0), _VISTO.get("head", ""), _VISTO.get("arvore", ""), motivo, 3, publica, gh)
        except Exception as falha:  # noqa: BLE001
            print(f"✗ {motivo}; o status do erro também não saiu: {type(falha).__name__}: {falha}", file=sys.stderr)
            return 3


def despachar(args) -> int:
    if args.comando != "checar":  # o `checar` (guarda da fila) não cria cópia e roda num checkout parcial
        import tmp_orfaos

        with contextlib.suppress(Indisponivel):
            tmp_orfaos.varrer(("shopman-revisor-",), _fora_de_checkout())  # cópias de quem morreu sem o `finally`
    if args.comando == "provar":
        return cmd_provar(args)
    if args.comando == "medir":
        return cmd_medir(args, gh)
    if args.comando == "rodar":
        return cmd_rodar(args)
    if args.comando == "veredito":
        return cmd_veredito(args, gh)  # o `gh` do módulo, na hora da chamada
    recusa = t4(args.pr)
    if recusa:
        print(f"✗ {recusa}", file=sys.stderr)
        return 1
    print(f"✓ T4: PR #{args.pr} liberado (isento, ou com veredito APROVA da árvore do head)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
