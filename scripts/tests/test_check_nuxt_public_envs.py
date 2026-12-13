"""Aceite da trava de `runtimeConfig.public` × spec do alpha (DEV-2026-1157, #5091).

A regra: o Nuxt deriva `NUXT_PUBLIC_<CHAVE>` do nome da chave pública; sem a env no serviço,
o bundle serve o fallback de dev. O teste carrega o script por caminho (com `assert` de
existência antes do import), reproduz um caso sintético e confere a ligação na CI e no Makefile.
No `main` de antes, o primeiro `assert` falha: é o vermelho-verde do trilho rápido.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check_nuxt_public_envs.py"
WORKFLOW = ROOT / ".github" / "workflows" / "runtime-gate.yml"
MAKEFILE = ROOT / "Makefile"


def _modulo():
    assert SCRIPT.is_file(), "scripts/check_nuxt_public_envs.py não existe: a trava não nasceu"
    spec = importlib.util.spec_from_file_location("check_nuxt_public_envs", SCRIPT)
    assert spec is not None and spec.loader is not None, "o script não é importável por caminho"
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def _escrever(root: Path, relativo: str, texto: str) -> None:
    caminho = root / relativo
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(texto, encoding="utf-8")


def _caso(root: Path, *, com_env: bool) -> None:
    """Um app de operador que usa `public.posUrl`; o spec tem (ou não) a env do Gestor."""
    _escrever(
        root,
        "surfaces/registry.json",
        json.dumps(
            {
                "surfaces": {
                    "orders": {
                        "dir": "orders-nuxt",
                        "deployment": "digitalocean",
                        "service": "operator-floor",
                        "uses_operator_kit": True,
                    }
                }
            }
        ),
    )
    _escrever(
        root,
        "surfaces/orders-nuxt/nuxt.config.ts",
        'export default defineNuxtConfig({\n'
        "  runtimeConfig: {\n"
        "    public: {\n"
        '      djangoBaseUrl: process.env.NUXT_PUBLIC_DJANGO_BASE_URL || "http://127.0.0.1:8000",\n'
        "    },\n"
        "  },\n"
        "})\n",
    )
    _escrever(
        root,
        "surfaces/orders-nuxt/app/components/OrderPreorderList.vue",
        "<script setup lang=\"ts\">\n"
        'const posUrl = computed(() => String(useRuntimeConfig().public.posUrl || ""));\n'
        "</script>\n",
    )
    _escrever(
        root,
        "surfaces/operator-kit/nuxt.config.ts",
        'export default defineNuxtConfig({\n'
        "  runtimeConfig: {\n"
        "    public: {\n"
        '      posUrl: process.env.NUXT_PUBLIC_POS_URL || "http://127.0.0.1:3002/",\n'
        "    },\n"
        "  },\n"
        "})\n",
    )
    if com_env:
        envs = (
            "  - name: operator-floor\n"
            "    envs:\n"
            "      - key: NUXT_PUBLIC_DJANGO_BASE_URL\n"
            "      - key: ORDERS__NUXT_PUBLIC_POS_URL\n"
            "  - name: operator-office\n"
            "    envs:\n"
            "      - key: NUXT_PUBLIC_POS_URL\n"
        )
    else:
        envs = "  - name: operator-floor\n    envs:\n      - key: NUXT_PUBLIC_DJANGO_BASE_URL\n  - name: operator-office\n    envs: []\n"
    _escrever(root, ".do/app.alpha-subdomains.yaml", "services:\n" + envs)


def test_a_trava_existe_e_reprova_o_caso_sintetico(tmp_path):
    modulo = _modulo()
    _caso(tmp_path, com_env=False)
    faltas = modulo.faltantes(tmp_path)
    assert faltas, "a trava aceitou uma chave sem env"
    assert any("ORDERS__NUXT_PUBLIC_POS_URL" in falta for falta in faltas), faltas
    assert any("operator-kit" in falta and "NUXT_PUBLIC_POS_URL" in falta for falta in faltas), faltas


def test_a_trava_aceita_o_mesmo_caso_com_as_envs(tmp_path):
    modulo = _modulo()
    _caso(tmp_path, com_env=True)
    assert modulo.faltantes(tmp_path) == []


def test_a_trava_esta_ligada_na_ci_e_no_make():
    assert "scripts/check_nuxt_public_envs.py" in WORKFLOW.read_text(encoding="utf-8")
    assert "check-nuxt-public" in MAKEFILE.read_text(encoding="utf-8")


def test_o_spec_do_alpha_tem_o_caso_real_do_gestor():
    spec = yaml.safe_load((ROOT / ".do" / "app.alpha-subdomains.yaml").read_text(encoding="utf-8"))
    floor = next(servico for servico in spec["services"] if servico["name"] == "operator-floor")
    envs = {entrada["key"]: entrada for entrada in floor["envs"]}
    assert "ORDERS__NUXT_PUBLIC_POS_URL" in envs, "a env que o Gestor usa para o link do PDV sumiu do spec"
    assert envs["ORDERS__NUXT_PUBLIC_POS_URL"]["value"] == "https://sistema.boulangerie.com.br/pdv/"


def test_a_trava_passa_no_repositorio():
    modulo = _modulo()
    assert modulo.faltantes(ROOT) == []


def test_chave_entre_aspas_tambem_exige_env(tmp_path):
    """O TypeScript aceita `"apiUrl": ...`; o parser não pode deixar a chave passar fora da trava."""
    modulo = _modulo()
    _escrever(
        tmp_path,
        "surfaces/registry.json",
        json.dumps(
            {
                "surfaces": {
                    "sample": {
                        "dir": "sample-nuxt",
                        "deployment": "digitalocean",
                        "service": "svc",
                        "uses_operator_kit": False,
                    }
                }
            }
        ),
    )
    _escrever(
        tmp_path,
        "surfaces/sample-nuxt/nuxt.config.ts",
        'export default defineNuxtConfig({\n'
        "  runtimeConfig: {\n"
        "    public: {\n"
        '      "apiUrl": "http://127.0.0.1:8000",\n'
        "    },\n"
        "  },\n"
        "})\n",
    )
    _escrever(tmp_path, "surfaces/operator-kit/nuxt.config.ts", "export default defineNuxtConfig({ runtimeConfig: {} })\n")
    _escrever(tmp_path, ".do/app.alpha-subdomains.yaml", "services:\n  - name: svc\n    envs: []\n")
    faltas = modulo.faltantes(tmp_path)
    assert any("NUXT_PUBLIC_API_URL" in falta for falta in faltas), faltas


def test_prefixo_de_app_inexistente_nao_satisfaz_a_layer(tmp_path):
    """`TYPO__NUXT_PUBLIC_POS_URL` não chega a filho nenhum: o prefixo tem de ser de app do grupo."""
    modulo = _modulo()
    _escrever(
        tmp_path,
        "surfaces/registry.json",
        json.dumps(
            {
                "surfaces": {
                    "orders": {
                        "dir": "app",
                        "deployment": "digitalocean",
                        "service": "svc",
                        "uses_operator_kit": True,
                    }
                }
            }
        ),
    )
    _escrever(tmp_path, "surfaces/app/nuxt.config.ts", "export default defineNuxtConfig({ runtimeConfig: { public: {} } })\n")
    _escrever(
        tmp_path,
        "surfaces/operator-kit/nuxt.config.ts",
        'export default defineNuxtConfig({\n'
        "  runtimeConfig: {\n"
        "    public: {\n"
        "      posUrl: 'http://127.0.0.1:3002/',\n"
        "    },\n"
        "  },\n"
        "})\n",
    )
    _escrever(
        tmp_path,
        ".do/app.alpha-subdomains.yaml",
        "services:\n  - name: svc\n    envs:\n      - key: TYPO__NUXT_PUBLIC_POS_URL\n",
    )
    faltas = modulo.faltantes(tmp_path)
    assert any("operator-kit" in falta and "NUXT_PUBLIC_POS_URL" in falta for falta in faltas), faltas


def test_chave_entre_aspas_com_hifen_tambem_exige_env(tmp_path):
    """`"api-url"` é chave válida de objeto TS; a env derivada é `NUXT_PUBLIC_API_URL`."""
    modulo = _modulo()
    _escrever(
        tmp_path,
        "surfaces/registry.json",
        json.dumps(
            {
                "surfaces": {
                    "sample": {
                        "dir": "sample-nuxt",
                        "deployment": "digitalocean",
                        "service": "svc",
                        "uses_operator_kit": False,
                    }
                }
            }
        ),
    )
    _escrever(
        tmp_path,
        "surfaces/sample-nuxt/nuxt.config.ts",
        'export default defineNuxtConfig({\n'
        "  runtimeConfig: {\n"
        "    public: {\n"
        '      "api-url": "http://127.0.0.1:8000",\n'
        "    },\n"
        "  },\n"
        "})\n",
    )
    _escrever(tmp_path, "surfaces/operator-kit/nuxt.config.ts", "export default defineNuxtConfig({ runtimeConfig: {} })\n")
    _escrever(tmp_path, ".do/app.alpha-subdomains.yaml", "services:\n  - name: svc\n    envs: []\n")
    faltas = modulo.faltantes(tmp_path)
    assert any("NUXT_PUBLIC_API_URL" in falta for falta in faltas), faltas


def test_prefixo_no_servico_errado_nao_satisfaz_a_layer(tmp_path):
    """O prefixo de um app só vale no serviço daquele app: o launcher do outro grupo recusa a chave."""
    modulo = _modulo()
    _escrever(
        tmp_path,
        "surfaces/registry.json",
        json.dumps(
            {
                "surfaces": {
                    "orders": {"dir": "orders", "deployment": "digitalocean", "service": "floor", "uses_operator_kit": True},
                    "bi": {"dir": "bi", "deployment": "digitalocean", "service": "office", "uses_operator_kit": True},
                }
            }
        ),
    )
    for app in ("orders", "bi"):
        _escrever(
            tmp_path,
            f"surfaces/{app}/nuxt.config.ts",
            "export default defineNuxtConfig({ runtimeConfig: { public: {} } })\n",
        )
    _escrever(
        tmp_path,
        "surfaces/operator-kit/nuxt.config.ts",
        'export default defineNuxtConfig({\n'
        "  runtimeConfig: {\n"
        "    public: {\n"
        "      posUrl: 'http://127.0.0.1:3002/',\n"
        "    },\n"
        "  },\n"
        "})\n",
    )
    _escrever(
        tmp_path,
        ".do/app.alpha-subdomains.yaml",
        "services:\n  - name: floor\n    envs: []\n  - name: office\n    envs:\n      - key: ORDERS__NUXT_PUBLIC_POS_URL\n",
    )
    faltas = modulo.faltantes(tmp_path)
    assert any("operator-kit" in falta and "NUXT_PUBLIC_POS_URL" in falta for falta in faltas), faltas


def test_chave_entre_aspas_com_apostrofo_tambem_exige_env(tmp_path):
    """Aspas duplas podem conter apóstrofo; a chave não pode escapar da varredura."""
    modulo = _modulo()
    _escrever(
        tmp_path,
        "surfaces/registry.json",
        json.dumps(
            {
                "surfaces": {
                    "sample": {
                        "dir": "sample-nuxt",
                        "deployment": "digitalocean",
                        "service": "svc",
                        "uses_operator_kit": False,
                    }
                }
            }
        ),
    )
    _escrever(
        tmp_path,
        "surfaces/sample-nuxt/nuxt.config.ts",
        'export default defineNuxtConfig({\n'
        "  runtimeConfig: {\n"
        "    public: {\n"
        '      "customer\'sUrl": "http://127.0.0.1:8000",\n'
        "    },\n"
        "  },\n"
        "})\n",
    )
    _escrever(tmp_path, "surfaces/operator-kit/nuxt.config.ts", "export default defineNuxtConfig({ runtimeConfig: {} })\n")
    _escrever(tmp_path, ".do/app.alpha-subdomains.yaml", "services:\n  - name: svc\n    envs: []\n")
    assert modulo.faltantes(tmp_path), "a chave com apóstrofo passou sem env"


@pytest.mark.parametrize(
    "config",
    [
        "/* runtimeConfig: { public: {} } */ export default defineNuxtConfig({runtimeConfig:{public:{apiUrl:'http://127.0.0.1'}}})\n",
        "export default defineNuxtConfig({runtimeConfig:{public:{\"apiUrl\" /* URL pública */ : 'http://127.0.0.1', laterUrl: 'http://127.0.0.1'}}})\n",
        "export default defineNuxtConfig({runtimeConfig:{public:{[\"apiUrl\"]: 'http://127.0.0.1', laterUrl: 'http://127.0.0.1'}}})\n",
        "export default defineNuxtConfig({runtimeConfig:{public:{[`apiUrl`]: 'http://127.0.0.1'}}})\n",
        "const apiUrl = 'http://127.0.0.1'; export default defineNuxtConfig({runtimeConfig:{public:{apiUrl}}})\n",
        "const s = 'runtimeConfig: { public: {} }'; export default defineNuxtConfig({runtimeConfig:{public:{apiUrl:'http://127.0.0.1'}}})\n",
        "export default defineNuxtConfig({runtimeConfig:{nested:{public:{foo:'x'}},public:{apiUrl:'http://127.0.0.1'}}})\n",
        "/* \" exemplo */\nconst exemplo = 'runtimeConfig: { public: {} }'\nexport default defineNuxtConfig({runtimeConfig:{public:{apiUrl:'http://127.0.0.1'}}})\n",
    ],
)
def test_formatos_validos_de_chave_nao_escapam_da_trava(tmp_path, config):
    """Comentário antes ou entre a chave, chave computada e propriedade abreviada são TS válido."""
    modulo = _modulo()
    _escrever(
        tmp_path,
        "surfaces/registry.json",
        json.dumps(
            {
                "surfaces": {
                    "sample": {
                        "dir": "sample-nuxt",
                        "deployment": "digitalocean",
                        "service": "svc",
                        "uses_operator_kit": False,
                    }
                }
            }
        ),
    )
    _escrever(tmp_path, "surfaces/sample-nuxt/nuxt.config.ts", config)
    _escrever(tmp_path, "surfaces/operator-kit/nuxt.config.ts", "export default defineNuxtConfig({ runtimeConfig: {} })\n")
    _escrever(tmp_path, ".do/app.alpha-subdomains.yaml", "services:\n  - name: svc\n    envs: []\n")
    faltas = modulo.faltantes(tmp_path)
    assert any("NUXT_PUBLIC_API_URL" in falta for falta in faltas), faltas
