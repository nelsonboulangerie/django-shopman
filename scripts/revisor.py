#!/usr/bin/env python3
"""Revisor por máquina do esquema Chefe, Revisor e Executor (DEV-2026-165, passo I4).

Spec: `docs/plans/ESQUEMA-CHEFE-REVISOR-EXECUTOR.md` §3.5 e §8. Princípio 1: quem escreve
não aprova, nem pelo mesmo modelo.

    python3 scripts/revisor.py rodar --pr N [--revisor deepseek|codex|opus] [--spec arq] [--sem-publicar]
                                  [--cego --saida <dir>]   # teste da §8: sem .git, nunca publica
    python3 scripts/revisor.py veredito --pr N --arquivo <json>
    python3 scripts/revisor.py checar --pr N     # a T4, que o `make ready` e a fila leem

`rodar` revisa numa cópia descartável do checkout no head (`.revisor/diff.patch`, `spec.md` e
`ordem.md`, o corpo de `.claude/agents/revisor.md`), sem o corpo do PR nem a conversa do
executor; nada sai além do diff, da spec e do repositório público. `veredito` recusa árvore
que não é a do head atual. CLIs conferidos pelo `--help` em 03/12/2026: `dsh` 0.2.2-rc.1,
`codex-cli` 0.171.0-alpha.13.2, Claude Code 2.1.207.
Códigos de saída: 0 APROVA ou ok, 1 REPROVA ou T4 recusa, 2 erro de uso ou revisor fora,
3 resposta inválida duas vezes.
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import os
import re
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
from check_commitments import COMMITMENT_LINE_RE, IMPLANTACAO, REF_RE, TASK_LINE_RE, isencao  # noqa: E402
from check_frentes import aceite_da_ficha, cabecalho, caminho_pendente  # noqa: E402

REPO_SLUG = "nelsonboulangerie/django-shopman"
CONFIG = SCRIPTS / "revisor.json"
SCHEMA = SCRIPTS / "revisor.schema.json"
ORDEM = Path(".claude/agents/revisor.md")
SPEC = Path("docs/plans/ESQUEMA-CHEFE-REVISOR-EXECUTOR.md")
SAIDA = Path.home() / ".shopman-revisor"
CONTEXTO = "revisor"
TROCA = ("codex", "opus")  # quem revisa quando o escolhido é o modelo que executou
DSH = "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh"
CODEX = "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"
LIMITE_SEGUNDOS = 1800
MARCA_CEGO = " (às cegas)"  # sufixo de `revisor` no JSON do `rodar --cego`; o `veredito` o recusa


class Indisponivel(Exception):
    """O revisor não respondeu: CLI ausente, sem login ou fora do ar."""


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


def validar(dado: object, *, pr: int | None = None, arvore: str | None = None) -> list[str]:
    """Erros do veredito: esquema da §3.5, regra do REPROVA, PR e árvore esperados."""
    erros = _esquema(dado, json.loads(SCHEMA.read_text(encoding="utf-8")))
    if erros:
        return erros
    grave = any(a["gravidade"] == "importante" and a["certeza"] == "CONFIRMADO" for a in dado["achados"])
    if grave != (dado["veredito"] == "REPROVA"):  # se e só se
        erros.append("REPROVA se e só se houver achado importante CONFIRMADO")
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


def escolher(revisor: str, executor: str | None) -> tuple[str, str | None]:
    if executor != revisor:
        return revisor, None
    troca = next(r for r in TROCA if r != executor)
    return troca, f"a tarefa foi executada por {executor}: quem revisa é {troca} (princípio 1 por modelo)"


# ── Spec que o revisor recebe ──


def spec_implantacao(texto: str, passo: str) -> str:
    """O trecho da §10 do passo (linha da tabela) e as travas da §5 que ele implanta."""
    linhas = texto.splitlines()
    row = [linha for linha in linhas if linha.startswith(f"| {passo} |")]
    travas = [linha for linha in linhas if re.match(r"\| T\d+ \|", linha) and linha.rstrip().endswith(f"| {passo} |")]
    return (f"# {IMPLANTACAO}, passo {passo} ({SPEC} §10)\n\n" + "\n".join(row)
            + ("\n\n## Travas deste passo (§5)\n\n" + "\n".join(travas) if travas else "") + "\n")


def spec_do_pr(copia: Path, titulo: str, corpo: str) -> tuple[str, str | None]:
    """(texto da spec, modelo do executor) a partir de `Compromisso:` e `Tarefa:` do corpo."""
    compromisso = COMMITMENT_LINE_RE.search(corpo)
    refs = REF_RE.findall(compromisso.group("value")) if compromisso else []
    if IMPLANTACAO in refs:
        passo = re.search(r"\b(I\d{1,2})\b", titulo) or re.search(r"\bpasso (I\d{1,2})\b", corpo)
        if not passo:
            raise ValueError(f"PR de {IMPLANTACAO} sem o passo (I<n>) no título: passe --spec")
        return spec_implantacao((copia / SPEC).read_text(encoding="utf-8"), passo.group(1)), None
    tarefa = TASK_LINE_RE.search(corpo)
    for ref in refs:
        arquivo = copia / "docs" / "frentes" / f"{ref}.md"
        if arquivo.exists():
            texto = arquivo.read_text(encoding="utf-8")
            n = int(tarefa.group("n")) if tarefa else None
            modelo = next((t.get("modelo") for t in cabecalho(texto).get("tarefas", []) if t.get("n") == n), None)
            return f"# Tarefa {n} da frente {ref}\n\n{texto}", modelo
    raise ValueError("o corpo do PR não cita uma frente de docs/frentes/ em 'Compromisso:': passe --spec")


def pendentes_do_pr(copia: Path, corpo: str) -> list[str]:
    """Os aceites pendentes da frente, se o PR é de uma tarefa `papel: aceite`; senão vazio."""
    compromisso, tarefa = COMMITMENT_LINE_RE.search(corpo), TASK_LINE_RE.search(corpo)
    if not (compromisso and tarefa):
        return []
    for ref in REF_RE.findall(compromisso.group("value")):
        arquivo = copia / "docs" / "frentes" / f"{ref}.md"
        if arquivo.exists():
            dado = cabecalho(arquivo.read_text(encoding="utf-8"))
            if any(t.get("n") == int(tarefa.group("n")) and t.get("papel") == "aceite" for t in dado.get("tarefas", [])):
                try:
                    return [caminho_pendente(a) for a in aceite_da_ficha(dado)]
                except ValueError:
                    return []
    return []


def python_do_projeto(copia: Path) -> Path | None:
    """O interpretador do `make test`: a `.venv` da cópia ou, na worktree, a da raiz do repositório."""
    comum = run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=ROOT).stdout.strip()
    for raiz in (copia, ROOT, Path(comum).parent if comum else ROOT):
        if (raiz / ".venv/bin/python").exists():
            return raiz / ".venv/bin/python"
    return None


def achados_do_pendente(copia: Path, pendentes: list[str], rodar=run) -> tuple[list[dict], str]:
    """Roda cada pendente pelo caminho explícito, no ambiente do `make test` (a `.venv` da raiz com
    a cópia e os pacotes no `PYTHONPATH`). Só duas saídas provam que o aceite falha antes: 1 com
    uma linha `FAILED <pendente>::` ou 2 com `ERROR collecting <pendente>`. Qualquer outra (0, 5,
    erro de conftest ou de setup) vira achado `importante`; é o script que mede, não o modelo."""
    python = python_do_projeto(copia)
    caminhos = [str(copia)] + [str(p) for p in sorted((copia / "packages").glob("*")) if p.is_dir()]
    achados, resultados = [], []
    for caminho in pendentes:
        if python is None:
            proc = subprocess.CompletedProcess([], 127, "", "sem .venv/bin/python na cópia nem na raiz")
        else:
            proc = rodar([str(python), "-m", "pytest", caminho, "-q", "-p", "no:cacheprovider"], cwd=copia,
                         env={**os.environ, "PYTHONPATH": ":".join(caminhos)}, timeout=LIMITE_SEGUNDOS)
        saida = proc.stdout + proc.stderr
        resultados.append(f"{caminho}: saída {proc.returncode}")
        prova = {1: rf"^FAILED {re.escape(caminho)}::", 2: rf"ERROR collecting {re.escape(caminho)}"}.get(proc.returncode)
        if not (prova and re.search(prova, saida, re.MULTILINE)):
            achados.append({"arquivo": caminho, "linha": 1, "gravidade": "importante", "certeza": "CONFIRMADO",
                            "cenario": f"não deu para provar que o aceite falha antes (pytest {caminho}, saída "
                                       f"{proc.returncode}; esperado 1 com FAILED {caminho}:: ou 2 com ERROR "
                                       f"collecting {caminho}): {saida.strip()[-600:]}"})
    return achados, "; ".join(resultados)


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


def na_copia(root: Path, head: str, chamar, cego: bool = False):
    """Chama `chamar(copia)` numa worktree descartável no `head`, com a pasta `.revisor/`
    criada; a cópia some ao fim, até em erro. `cego`: só a árvore do head (`git archive`), sem
    `.git`, histórico, refs nem remotes."""
    base = None  # o TMPDIR pode morar dentro de um checkout: o `cego` pede um lugar sem `.git` acima
    if cego:
        base = next((d for d in (tempfile.gettempdir(), "/tmp") if run(["git", "-C", d, "rev-parse"]).returncode), None)
        if base is None:
            raise Indisponivel("cego: nenhum diretório temporário fora de um repositório git")
    pasta = Path(tempfile.mkdtemp(prefix="shopman-revisor-", dir=base))
    copia = pasta / "copia"
    try:
        if cego:
            copia.mkdir()
            tar = subprocess.run(["git", "archive", "--format=tar", head], cwd=root, check=True, capture_output=True).stdout
            with tarfile.open(fileobj=io.BytesIO(tar)) as arq:
                arq.extractall(copia, filter="data")
        else:
            run(["git", "worktree", "add", "-q", "--detach", str(copia), head], cwd=root, check=True)
        (copia / ".revisor").mkdir()
        return chamar(copia)
    finally:
        if not cego:
            run(["git", "worktree", "remove", "--force", str(copia)], cwd=root)
        shutil.rmtree(pasta, ignore_errors=True)
        if not cego:
            run(["git", "worktree", "prune"], cwd=root)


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


def chamar_revisor(revisor: str, copia: Path, pedido: str, medidas: dict | None = None, cego: bool = False) -> str:
    esquema = SCHEMA.read_text(encoding="utf-8")
    saida = copia / ".revisor" / "saida.json"
    comandos = {
        "deepseek": [DSH, "--profile", "headless", "--permission-mode", "workspace-write", "--approval-policy", "never", "-"],
        "codex": [CODEX, "exec", "-s", "workspace-write", "--ephemeral", "-C", str(copia),
                  "--output-schema", str(SCHEMA), "-o", str(saida), "-"],
        "opus": ["claude", "-p", "--model", "opus", "--output-format", "json",
                 "--json-schema", json.dumps(json.loads(esquema)), "--disallowedTools", "Edit", "Write", "NotebookEdit"],
    }
    if cego and revisor == "codex":  # a cópia às cegas não tem `.git` de propósito: sem isso o codex recusa rodar
        comandos["codex"].insert(2, "--skip-git-repo-check")
    # Escrita só dentro da cópia descartável (apagada depois): o tmp dos testes mora nela.
    tmp = copia / ".revisor" / "tmp"
    tmp.mkdir(exist_ok=True)
    # Cinto e suspensório: o teto impede o git de subir da cópia (sem `.git`) até um repositório de fora.
    env = {**os.environ, "TMPDIR": str(tmp), "GIT_CEILING_DIRECTORIES": str(copia.parent)}
    chave = None
    if revisor == "deepseek":  # a chave vai só ao `dsh`: nunca ao codex nem ao opus
        if not (chave := chave_deepseek()):
            raise Indisponivel("deepseek: sem DEEPSEEK_API_KEY no ambiente nem em refs: de ~/.dsh/.credentials.yaml")
        env["DEEPSEEK_API_KEY"] = chave
    else:
        env.pop("DEEPSEEK_API_KEY", None)
    try:
        proc = run(comandos[revisor], cwd=copia, input=pedido, timeout=LIMITE_SEGUNDOS, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Indisponivel(f"{revisor}: {exc}") from exc
    if proc.returncode:
        detalhe = (proc.stderr or proc.stdout).strip()
        detalhe = (detalhe.replace(chave, "***") if chave else detalhe)[:400]  # apaga antes de cortar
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
             "Você está numa cópia descartável do checkout no head do PR. Rode o que precisar (o tmp é "
             "`.revisor/tmp`), mas não corrija nada: nenhum arquivo do repositório muda. A spec "
             "está em `.revisor/spec.md`, o diff contra a base em `.revisor/diff.patch`, esta ordem "
             "em `.revisor/ordem.md`. Responda só o objeto JSON.\n")
    if erro:
        texto += f"\nA sua resposta anterior foi recusada pela validação: {erro}\nResponda de novo, só o JSON corrigido.\n"
    return texto


def revisar(revisor: str, copia: Path, ordem: str, pr: int, arvore: str, medidas: dict | None = None,
            cego: bool = False) -> dict:
    """Chama e valida; uma nova tentativa com o erro anexado. Inválida duas vezes: ValueError."""
    erro = ""
    for _ in range(2):
        if medidas is not None:
            medidas["revisor"] = revisor
        resposta = chamar_revisor(revisor, copia, pedido(ordem, pr, arvore, revisor, erro), medidas, cego)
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


def com_pendente(dado: dict, copia: Path, pendentes: list[str], rodar=run) -> dict:
    """Soma ao veredito o que o script mediu: achados do pendente (primeiro, no teto de 5) e o
    resultado por pendente no `aceite_rodado`; achado importante confirmado reprova."""
    if not pendentes:
        return dado
    achados, resultado = achados_do_pendente(copia, pendentes, rodar)
    todos = (achados + dado["achados"])[:5]
    veredito = "REPROVA" if any(a["gravidade"] == "importante" and a["certeza"] == "CONFIRMADO" for a in todos) else "APROVA"
    aceite = {**dado["aceite_rodado"], "resultado": f"{dado['aceite_rodado']['resultado']}; {resultado}"}
    return {**dado, "achados": todos, "veredito": veredito, "aceite_rodado": aceite}


def cmd_rodar(args) -> int:
    cego, saida = getattr(args, "cego", False), getattr(args, "saida", None)
    if cego and not saida:
        print("✗ --cego pede --saida <dir>: o veredito às cegas nunca é publicado", file=sys.stderr)
        return 2
    info = json.loads(gh("pr", "view", str(args.pr), "-R", REPO_SLUG, "--json", "headRefOid,baseRefOid,title,body"))
    head, base = info["headRefOid"], info["baseRefOid"]
    no_repositorio(ROOT, head, base)
    arvore = run(["git", "rev-parse", f"{head}^{{tree}}"], cwd=ROOT, check=True).stdout.strip()
    diff = run(["git", "diff", f"{base}...{head}"], cwd=ROOT, check=True).stdout
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    ordem = ordem_do_revisor()
    medidas: dict = {"custo": None}
    inicio = time.monotonic()

    def tudo(copia: Path) -> dict:
        try:
            spec, executor = ((args.spec.read_text(encoding="utf-8"), None) if args.spec
                              else spec_do_pr(copia, info["title"], info["body"] or ""))
        except ValueError as exc:
            raise SystemExit(f"✗ {exc}") from exc
        for nome, texto in (("diff.patch", diff), ("spec.md", spec), ("ordem.md", ordem)):
            (copia / ".revisor" / nome).write_text(texto, encoding="utf-8")
        pendentes = pendentes_do_pr(copia, info["body"] or "")
        revisor, aviso = escolher(args.revisor or config["revisor"], executor)
        reserva = escolher(config["reserva"], executor)[0]
        print(f"ℹ️ {aviso}" if aviso else f"ℹ️ revisor: {revisor}", file=sys.stderr)
        try:
            return com_pendente(revisar(revisor, copia, ordem, args.pr, arvore, medidas, cego), copia, pendentes)
        except Indisponivel as exc:
            if cego or reserva == revisor:  # às cegas o candidato é medido sozinho: sem reserva
                raise
            print(f"⚠️ {exc}\nℹ️ {revisor} fora: caio para a reserva, {reserva}", file=sys.stderr)
            return com_pendente(revisar(reserva, copia, ordem, args.pr, arvore, medidas), copia, pendentes)

    try:
        dado = na_copia(ROOT, head, tudo, cego)
    except Indisponivel as exc:
        print(f"✗ revisor indisponível: {exc}", file=sys.stderr)
        if cego:  # só o .meta.json, nunca um JSON de veredito: o teste conta a indisponibilidade
            nome = medidas.get("revisor") or args.revisor or config["revisor"]
            Path(saida).mkdir(parents=True, exist_ok=True)
            meta = {"pr": args.pr, "revisor": nome, "indisponivel": str(exc).splitlines()[0][:200]}
            (Path(saida) / f"{args.pr}-{arvore[:12]}-{nome}.meta.json").write_text(
                json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return 2
    except ValueError as exc:
        print(f"✗ resposta inválida duas vezes, nada publicado: {exc}", file=sys.stderr)
        return 3
    if cego:  # a marca vai no próprio JSON: copiar só o arquivo não libera a publicação
        dado = {**dado, "revisor": f"{dado['revisor']}{MARCA_CEGO}"}
    pasta = Path(saida) if saida else SAIDA
    pasta.mkdir(parents=True, exist_ok=True)
    arquivo = pasta / (f"{args.pr}-{arvore[:12]}-{medidas['revisor']}.json" if saida else f"{args.pr}-{arvore[:12]}.json")
    arquivo.write_text(json.dumps(dado, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if saida:
        meta = {"pr": args.pr, "revisor": medidas["revisor"], "segundos": round(time.monotonic() - inicio, 1),
                "custo": medidas["custo"]}
        arquivo.with_suffix(".meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(f"{dado['veredito']} ({dado['revisor']}, árvore {arvore[:12]}, {len(dado['achados'])} achado(s)): {arquivo}")
    if not (cego or args.sem_publicar) and (falha := cmd_veredito(argparse.Namespace(pr=args.pr, arquivo=arquivo))):
        return falha
    return 0 if dado["veredito"] == "APROVA" else 1


# ── Publicação e T4 ──


def arvore_do_head(pr: int, gh=gh) -> tuple[str, str]:
    head = json.loads(gh("pr", "view", str(pr), "-R", REPO_SLUG, "--json", "headRefOid"))["headRefOid"]
    return head, gh("api", f"repos/{REPO_SLUG}/commits/{head}", "--jq", ".commit.tree.sha")


def cmd_veredito(args, gh=gh) -> int:
    dado = json.loads(Path(args.arquivo).read_text(encoding="utf-8"))
    if str(dado.get("revisor", "")).endswith(MARCA_CEGO):
        print("✗ veredito às cegas (teste da §8) nunca se publica", file=sys.stderr)
        return 1
    head, arvore = arvore_do_head(args.pr, gh)
    erros = validar(dado, pr=args.pr, arvore=arvore)
    if erros:
        print("✗ veredito recusado (commit novo pede veredito novo):\n  - " + "\n  - ".join(erros), file=sys.stderr)
        return 1
    graves = sum(a["gravidade"] == "importante" and a["certeza"] == "CONFIRMADO" for a in dado["achados"])
    corpo = (f"Revisor {dado['revisor']}: **{dado['veredito']}** para a árvore `{arvore[:12]}`, "
             f"{len(dado['achados'])} achado(s), {graves} importante(s) confirmado(s).\n\n```json\n{json.dumps(dado, ensure_ascii=False, indent=2)}\n```\n")
    gh("pr", "comment", str(args.pr), "-R", REPO_SLUG, "--body", corpo)
    estado = "success" if dado["veredito"] == "APROVA" else "failure"
    gh("api", "-X", "POST", f"repos/{REPO_SLUG}/statuses/{head}", "-f", f"state={estado}",
       "-f", f"context={CONTEXTO}", "-f", f"description={dado['revisor']} · árvore {arvore}")
    print(f"✓ veredito publicado no PR #{args.pr} e status '{CONTEXTO}' = {estado} em {head[:9]}")
    return 0


def t4(pr: int, gh=gh) -> str | None:
    """A recusa da T4, ou ``None``: status `revisor` success no head, com a árvore exata dele."""
    try:
        info = json.loads(gh("pr", "view", str(pr), "-R", REPO_SLUG, "--json", "files,author,createdAt"))
        criado = dt.date.fromisoformat(info["createdAt"][:10]) if info.get("createdAt") else None
        motivo = isencao([f["path"] for f in info.get("files") or []], (info.get("author") or {}).get("login", ""), criado)
        if motivo:
            print(f"ℹ️ T4: PR #{pr} isento ({motivo})")
            return None
        head, arvore = arvore_do_head(pr, gh)
        status = json.loads(gh("api", f"repos/{REPO_SLUG}/commits/{head}/status"))
    except (subprocess.CalledProcessError, OSError, ValueError, KeyError) as exc:
        return f"T4: não deu para ler o veredito do revisor do PR #{pr} ({exc})"
    if any(s.get("context") == CONTEXTO and s.get("state") == "success" and arvore in (s.get("description") or "")
           for s in status.get("statuses", [])):
        return None
    return f"sem veredito APROVA do revisor para a árvore {arvore[:12]}: rode `python3 scripts/revisor.py rodar --pr {pr}`"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="comando", required=True)
    subs = {nome: sub.add_parser(nome) for nome in ("rodar", "veredito", "checar")}
    for p in subs.values():
        p.add_argument("--pr", type=int, required=True)
    subs["rodar"].add_argument("--revisor", choices=("deepseek", "codex", "opus"))
    subs["rodar"].add_argument("--spec", type=Path)
    subs["rodar"].add_argument("--sem-publicar", action="store_true")
    subs["rodar"].add_argument("--cego", action="store_true")
    subs["rodar"].add_argument("--saida", type=Path)
    subs["veredito"].add_argument("--arquivo", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.comando == "rodar":
        return cmd_rodar(args)
    if args.comando == "veredito":
        return cmd_veredito(args)
    recusa = t4(args.pr)
    if recusa:
        print(f"✗ {recusa}", file=sys.stderr)
        return 1
    print(f"✓ T4: PR #{args.pr} liberado (isento, ou com veredito APROVA da árvore do head)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
