"""DEV-2026-284: as travas do Dependabot do pip ficam na medida do choque, e só enquanto o choque existir.

O python-dateutil 4.0 não instala com o botocore, que exige ``python-dateutil<3`` (#3891). O
``erpbrasil.assinatura`` desde a 1.8.1 exige ``pyOpenSSL<24.3`` (e ``signxml<4``), e o webauthn 3 do passkey exige ``>=26.3``
(#3700). Versão nova do erpbrasil chega num PR do grupo próprio; a que tiver o mesmo choque entra na lista.
Trava sem faixa envelhece o pacote inteiro em silêncio; trava cujo motivo sumiu segura a versão à toa. Por isso
o teste lê a exigência real dos pacotes instalados: no dia em que ela mudar, ele diz qual trava muda.
Sem Django e sem rede: roda com ``-p no:django``, como os outros testes de ``scripts/``.
"""

from __future__ import annotations

from importlib.metadata import requires
from pathlib import Path

import yaml
from packaging.requirements import Requirement
from packaging.version import InvalidVersion, Version

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda.
EXERCISES = (".github/dependabot.yml", "constraints.txt")

ROOT = Path(__file__).resolve().parents[2]


def _pip() -> dict:
    dado = yaml.safe_load((ROOT / ".github/dependabot.yml").read_text(encoding="utf-8"))
    pips = [u for u in dado.get("updates") or [] if u.get("package-ecosystem") == "pip" and u.get("directory") == "/"]
    assert len(pips) == 1, f"o dependabot.yml tem {len(pips)} entradas pip da raiz; é uma"
    return pips[0]


def _travas_do_pip() -> dict:
    return {t.get("dependency-name"): t.get("versions") for t in _pip().get("ignore") or []}


def _fixado(nome: str) -> Version:
    for linha in (ROOT / "constraints.txt").read_text(encoding="utf-8").splitlines():
        pacote, sep, versao = linha.strip().partition("==")
        if sep and pacote.strip().lower() == nome.lower():
            return Version(versao.strip())
    raise AssertionError(f"{nome} não está fixado no constraints.txt")


def _exigencia(pacote: str, de: str) -> Requirement:
    for linha in requires(pacote) or []:
        req = Requirement(linha)
        if req.name.lower() == de.lower() and req.marker is None:
            return req
    raise AssertionError(f"o {pacote} instalado não exige {de}")


def test_toda_trava_do_pip_tem_faixa():
    entradas = _pip().get("ignore") or []
    sem_nome = [t for t in entradas if not isinstance(t.get("dependency-name"), str)]
    assert sem_nome == [], f"trava do pip sem dependency-name: {sem_nome}"
    sem_faixa = [t["dependency-name"] for t in entradas if not isinstance(t.get("versions"), list) or not t["versions"]]
    assert sem_faixa == [], f"trava do pip sem faixa de versão (o pacote inteiro envelhece): {sem_faixa}"


def test_as_tres_travas_medidas():
    travas = _travas_do_pip()
    assert list(travas) == ["python-dateutil", "erpbrasil.assinatura", "erpbrasil.edoc"]
    assert travas["python-dateutil"] == [">=3.0.0"]
    # Quais versões do erpbrasil entram é medida de rede (o PR da tarefa 2); aqui, só que a lista existe e é exata.
    assert travas["erpbrasil.assinatura"] and travas["erpbrasil.edoc"]
    for item in travas["erpbrasil.assinatura"] + travas["erpbrasil.edoc"]:
        try:
            Version(item)  # versão exata: operador ou curinga levanta
        except InvalidVersion:
            raise AssertionError(f"a trava do erpbrasil lista versão exata, não faixa: {item!r}") from None


def test_erpbrasil_tem_grupo_proprio():
    grupos = _pip().get("groups") or {}
    assert list(grupos) == ["fiscal-erpbrasil", "python-runtime"]
    assert grupos == {
        "fiscal-erpbrasil": {"patterns": ["erpbrasil.*"], "update-types": ["minor", "patch"]},
        "python-runtime": {"patterns": ["*"], "update-types": ["minor", "patch"]},
    }


def test_dateutil_segue_travado_porque_o_botocore_exige():
    assert _fixado("python-dateutil").major == 2
    req = _exigencia("botocore", "python-dateutil")
    teto = any(s.operator == "<" and Version(s.version) <= Version("3.0.0") for s in req.specifier)
    assert teto, (
        f"Trava sem motivo: o botocore instalado aceita o python-dateutil 3 ({req}); a trava do python-dateutil "
        "no .github/dependabot.yml passa à primeira versão que ele recusa, ou sai se ele não recusar nenhuma (#3891)"
    )


def test_erpbrasil_segue_travado_porque_o_passkey_exige():
    assert _fixado("erpbrasil.assinatura") == Version("1.8.0")
    assert _fixado("erpbrasil.edoc") < Version("3.3.0")
    assert _fixado("pyOpenSSL") >= Version("24.3")
    req = _exigencia("webauthn", "pyopenssl")
    piso = any(s.operator in (">=", ">", "==", "~=", "===") and Version(s.version) >= Version("24.3")
               for s in req.specifier)
    assert piso, (
        f"Trava sem motivo: o webauthn instalado aceita pyOpenSSL abaixo de 24.3 ({req}); "
        "o choque do pyOpenSSL acabou. Antes de tirar as travas do erpbrasil do .github/dependabot.yml, confira o "
        "signxml<4 que a assinatura 1.8.1 em diante também exige (o constraints.txt fixa a 5.x) (#3700)"
    )
