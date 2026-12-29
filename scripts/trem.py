"""O trem: uma pilha de PRs aprovados entra pelo topo, num grupo só da fila.

O corpo do topo traz `Trem: #A #B #C`, de baixo para cima (o próprio topo no fim é opcional). `conferir` devolve a base
do que é só do topo, para as travas T2 e T3 de sempre, e uma recusa por prova que faltou:

1. cada PR listado tem o parecer APROVA na árvore exata da ponta (`revisor.t4`) e os checks obrigatórios verdes nela;
2. as pontas se contêm na ordem da linha, e entre elas só há commit do próprio PR e junção do main ou de quem está abaixo;
3. o que cada PR acrescenta sobre o de baixo passa na T2 e na T3 dele (ficha, `pode_tocar` e teto), pelo corpo dele;
4. o topo tem o preflight completo verde na nuvem, na árvore exata (`local_ci.cloud_evidence`).
"""
from __future__ import annotations

import datetime as dt
import json
import re
import subprocess
from pathlib import Path

import check_commitments as cc
import revisor
from esteira import quando


def sem_verde(rollup: list[dict], root: Path) -> list[str]:
    """Os checks obrigatórios (`.github/required-status-checks.json`) cuja rodada mais nova não está verde na ponta."""
    estado = {c.get("name") or c.get("context"): c.get("conclusion") or c.get("state") for c in sorted(rollup, key=quando)}
    exigidos = json.loads((root / ".github/required-status-checks.json").read_text(encoding="utf-8"))["contexts"]
    return [nome for nome in exigidos if estado.get(nome) not in ("SUCCESS", "SKIPPED", "NEUTRAL")]


def conferir(root: Path, base: str, corpo: str, topo: int | None) -> tuple[tuple[str, str], list[str]]:
    linhas = cc.linhas_do_trem(corpo)
    if topo is None or len(linhas) != 1 or not re.fullmatch(r"#\d+(?:[ \t]+#\d+)*", linhas[0]):
        raise ValueError("Trem: a linha é uma só, no formato 'Trem: #A #B #C', e o PR_NUMBER diz qual é o topo")
    import local_ci  # só com a linha `Trem:`: é grande

    def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *args], cwd=root, check=check, capture_output=True, text=True)

    def contem(velho: str, novo: str) -> bool:
        return git("merge-base", "--is-ancestor", velho, novo, check=False).returncode == 0

    lista = [int(n) for n in re.findall(r"\d+", linhas[0])]
    ordem = lista if lista[-1] == topo else [*lista, topo]
    prs = {n: json.loads(revisor.gh("pr", "view", str(n), "-R", revisor.repo_slug(), "--json",
                                    "body,createdAt,headRefOid,commits,statusCheckRollup")) for n in ordem}
    pontas = [prs[n]["headRefOid"] for n in ordem]
    principal = cc._esquerda(root, base)  # na CI, o main do merge do PR
    if git("rev-parse", "--is-shallow-repository").stdout.strip() == "true":  # o checkout da CI não traz o histórico
        git("fetch", "--no-tags", "--unshallow", "origin", principal, *pontas)
    for ponta in pontas:
        cc._garante_commit(root, ponta)
    erros: list[str] = []
    frentes, _ = cc.carregar_frentes(root)
    feitos = frozenset(e.id for e in cc.load_entry_files(root)[0] if e.estado == "FEITO")
    for i, (n, ponta) in enumerate(zip(ordem, pontas, strict=True)):
        pr, abaixo, direita = prs[n], pontas[:i], "HEAD" if n == topo else ponta
        # 1. parecer e CI de cada um (a CI do topo é esta)
        if n in lista and (recusa := revisor.t4(n, revisor.gh)):
            erros.append(f"Trem: #{n}: {recusa}")
        if n != topo and (faltam := sem_verde(pr["statusCheckRollup"], root)):
            erros.append(f"Trem: #{n}: check obrigatório sem verde na ponta {ponta[:12]}: {', '.join(faltam)}")
        # 2. ordem e commits
        if not contem(ponta, "HEAD") or (abaixo and not contem(abaixo[-1], ponta)):
            raise ValueError(f"Trem: a ponta {ponta[:12]} do #{n} não está contida no topo, na ordem da linha")
        dele = {c["oid"] for c in pr["commits"]}
        for faixa in git("rev-list", "--parents", ponta, "--not", principal, *abaixo).stdout.splitlines():
            commit, *pais = faixa.split()
            de_fora = [p for p in pais if not any(contem(p, dono) for dono in (principal, *abaixo))]
            if commit not in dele or len(de_fora) > 1:
                erros.append(f"Trem: commit intruso {commit[:12]} no #{n}: não é dele nem junção do main ou de PR abaixo")
        # 3. só o que é dele: a base é o de baixo junto com o main que ele já tem
        esquerda = git("merge-base", principal, direita).stdout.strip()
        if abaixo:
            junta = git("merge-tree", "--write-tree", abaixo[-1], esquerda, check=False)
            if junta.returncode:
                raise ValueError(f"Trem: #{n}: o PR de baixo conflita com o main, e não dá para separar o que é de cada um")
            esquerda = junta.stdout.split()[0]
        par = (esquerda, direita)
        if n != topo:  # o topo passa pelas mesmas travas em `check_commitments.main`
            refs = sorted(cc.refs_citadas(pr["body"]))
            erros += [f"Trem: #{n}: {e}" for e in cc.check_task(
                pr["body"], refs, created=dt.date.fromisoformat(pr["createdAt"][:10]),
                files=cc.pr_files(root, par), frentes=frentes, added=cc.pr_added(root, par), feitos=feitos,
                entrega=cc.pr_entrega(root, par, [f for f in frentes if f.id in refs]), status=cc.pr_status(root, par),
                citados=cc.citados_no_manifesto(root, esquerda), vigente=cc.trilho_rapido_vigente(root))]
    # 4. preflight do topo
    arvore = git("rev-parse", f"{pontas[-1]}^{{tree}}").stdout.strip()
    if not local_ci.promotable(local_ci.cloud_evidence(pontas[-1], arvore)):
        erros.append(f"Trem: sem preflight completo verde da árvore {arvore[:12]} do topo #{topo}: rode-o na nuvem e repita este check")
    return par, erros
