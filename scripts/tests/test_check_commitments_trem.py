"""DEV-2026-2080: a pilha de PRs aprovados entra pelo topo com a linha `Trem: #A #B`, e só com as quatro provas.

Git de verdade num repositório de teste, no formato da CI (HEAD é o merge do topo no main); só o `gh` é falso.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
import yaml

from scripts import check_commitments as guard

EXERCISES = (".github/workflows/ficou-de-fora.yml",)
CORPO = "Compromisso: DEV-2026-90{n}\nTarefa: 1\nOrigem do defeito: externo\n"


class Pilha:
    """#1 embaixo, #2 sobre ele com um merge limpo do main, #3 no topo. `defeito` estraga uma prova só."""

    def __init__(self, raiz: Path, defeito: str = ""):
        self.raiz, self.defeito, self.pontas = raiz, defeito, {}
        self.git("init", "-q", "-b", "main")
        self.grava({".github/required-status-checks.json": '{"contexts": ["Quality"]}', "main.py": "0\n"})
        self.git("branch", "alheio")
        for n in (1, 2, 3):
            self.git("checkout", "-q", "-b", f"pr{n}")
            for ramo in ["main", "alheio"][:(n == 2) * (2 if defeito == "intruso" else 1)]:  # alheio: ramo de ninguém
                self.git("checkout", "-q", ramo)
                self.grava({"main.py" if ramo == "main" else "b2.py": "9\n"})  # o #2 pode tocar o b2.py
                self.git("checkout", "-q", "pr2")
                self.git("merge", "-q", "--no-ff", "--no-edit", ramo)
            self.grava(self.arquivos(n))
            self.pontas[n] = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--no-ff", "--no-edit", "pr3")

    def arquivos(self, n: int) -> dict[str, str]:
        ident, teste = f"DEV-2026-90{n}", f"scripts/tests/test_{n}.py"
        ficha, ledger = f"docs/frentes/{ident}.md", f"docs/coordination/commitments/{ident}.json"
        tarefa = {"n": 1, "papel": "execucao", "modelo": "opus", "teto_linhas": 80, "pode_tocar": [ficha, ledger, f"b{n}.py", teste]}
        dado = {"id": ident, "tipo": "reparo", "estado": "FECHADA", "trilho": "rapido", "risco": False, "aceite": [teste],
                "constituicao": ["principios-omotenashi-kaizen.md#k2-nada-se-perde"], "tarefas": [tarefa]}
        entrada = {"id": ident, "tipo": "solicitacao", "origem": "dono", "compromisso": "a pilha entra pelo topo",
                   "dono": "Engenharia", "criado": "2026-12-29", "revisar_em": "2026-12-30", "gatilho": "x", "estado": "FEITO", "prova": teste}
        alheia = {"docs/frentes/DEV-2026-909.md": "de outro PR\n"} if (n, self.defeito) == (2, "ficha") else {}
        return {ficha: f"---\n{json.dumps(dado)}\n---\n", ledger: json.dumps(entrada), teste: "1\n", **alheia,
                f"b{n}.py": "1\n" * (200 if (n, self.defeito) == (1, "teto") else 1)}

    def git(self, *args: str) -> str:
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=self.raiz, check=True, capture_output=True, text=True).stdout.strip()

    def grava(self, arquivos: dict[str, str]) -> None:
        for caminho, texto in arquivos.items():
            (self.raiz / caminho).parent.mkdir(parents=True, exist_ok=True)
            (self.raiz / caminho).write_text(texto)
        self.git("add", "-A")
        self.git("commit", "-qm", "c")

    def arvore(self, ponta: str, velha: bool = False) -> str:
        return self.git("rev-parse", f"{ponta}{'~1' if velha else ''}^{{tree}}")

    def gh(self, *args: str) -> str:
        topo, alvo = self.pontas[3], args[1].split("/")
        if args[:2] == ("pr", "view"):
            n = int(args[2])
            return json.dumps({
                "body": CORPO.format(n=n), "createdAt": "2026-12-29T10:00:00Z", "headRefOid": self.pontas[n], "baseRefOid": "",
                "commits": [{"oid": c} for c in self.git("rev-list", self.pontas[n]).split()], "files": [{"path": f"b{n}.py"}],
                "statusCheckRollup": [{"name": "Quality", "conclusion": "FAILURE" if (n, self.defeito) == (1, "ci") else "SUCCESS"}]})
        if args[0] == "api" and alvo[-1] == "status":
            arvore = self.arvore(alvo[-2], self.defeito == "parecer" and alvo[-2] == self.pontas[2])
            return json.dumps({"statuses": [{"context": "revisor", "state": "success", "description": f"codex {arvore}"}]})
        if args[0] == "api":
            return self.arvore(alvo[-1])
        if args[1] == "list":
            return json.dumps([{"databaseId": 7, "headSha": topo, "conclusion": "success", "createdAt": "2026-12-29"}])
        arvore = self.arvore(topo, self.defeito == "preflight")
        (Path(args[-1]) / f"{arvore}.json").write_text(json.dumps({"tree": arvore, "level": "preflight", "status": "pass"}))
        return ""


@pytest.mark.parametrize("defeito, linha, diz", [
    ("", "Trem: #1 #2\n", None),
    ("", "Trem: #1 #2 #3\n", None),
    ("", "", "T2: frente se abre e muda em PR só de docs"),  # sem a linha, tudo como antes
    ("", "Trem: #1, #2\n", "no formato 'Trem: #A #B #C'"),
    ("", "Trem: #2 #1\n", "não está contida no topo, na ordem da linha"),
    ("", "Trem: #2\n", "Trem: #2: T2: frente se abre"),  # o #1 veio junto e não está na linha
    ("parecer", "Trem: #1 #2\n", "Trem: #2: sem veredito APROVA"),
    ("ci", "Trem: #1 #2\n", "Trem: #1: check obrigatório sem verde"),
    ("intruso", "Trem: #1 #2\n", "Trem: commit intruso"),
    ("ficha", "Trem: #1 #2\n", "Trem: #2: T2: frente se abre"),
    ("teto", "Trem: #1 #2\n", "Trem: #1: T3:"),
    ("preflight", "Trem: #1 #2\n", "Trem: sem preflight completo verde"),
])
def test_o_trem_passa_inteiro_e_a_recusa_diz_a_prova_que_faltou(tmp_path, monkeypatch, capsys, defeito, linha, diz):
    pilha = Pilha(tmp_path, defeito)
    monkeypatch.setattr("revisor.gh", pilha.gh)
    monkeypatch.setattr("local_ci.gh", pilha.gh)
    monkeypatch.delenv("GITHUB_EVENT_NAME", raising=False)
    for chave, valor in {"GITHUB_REF": "refs/pull/3/merge", "PR_NUMBER": "3", "PR_BODY": CORPO.format(n=3) + linha}.items():
        monkeypatch.setenv(chave, valor)
    rc = guard.main(["--root", str(tmp_path), "--pr-body-env", "--no-fail-overdue", "--pr-created", "2026-12-29",
                     "--pr-base", pilha.git("rev-parse", "HEAD^1")])
    falhas = [x for x in capsys.readouterr().out.splitlines() if "[FAIL]" in x]
    assert rc == (1 if diz else 0) and any((diz or "") in x for x in falhas or [""]), falhas
    assert not defeito or len(falhas) == 1, falhas  # só a prova estragada reprova


def test_a_troca_de_base_roda_a_trava_num_check_obrigatorio_e_recusa_o_merge_antigo(tmp_path, monkeypatch):
    raiz = Path(__file__).resolve().parents[2]
    gate = yaml.safe_load((raiz / EXERCISES[0]).read_text(encoding="utf-8"))
    obrigatorios = json.loads((raiz / ".github/required-status-checks.json").read_text(encoding="utf-8"))["contexts"]
    assert "edited" in gate["on"]["pull_request"]["types"] and gate["jobs"]["camada"]["name"] in obrigatorios
    assert any("check_commitments.py" in p.get("run", "") and "--base-viva" in p["run"] for p in gate["jobs"]["camada"]["steps"])
    monkeypatch.setenv("GITHUB_BASE_REF", "main")
    for relacao, passa in {"ahead": True, "identical": True, "diverged": False, "behind": False}.items():
        assert (guard.check_base_viva(tmp_path, ("abc", "HEAD"), lambda cmd, r=relacao, **_: subprocess.CompletedProcess(cmd, 0, r, "")) == []) is passa
