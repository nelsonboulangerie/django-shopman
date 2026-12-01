# Preflight na nuvem (DEV-2026-122, 01/12/2026)

Pergunta do dono: "tempo é dinheiro", o `make preflight` local leva ~40 min num Mac de 8 GB.
Vale rodá-lo em runner da nuvem (Ubicloud)?

## 1. Preço (fonte oficial)

[Ubicloud, preços](https://www.ubicloud.com/docs/about/pricing), lido em 01/12/2026 (a página
não traz data de atualização). US$ por minuto, x64 padrão / premium / arm64, com o preço
publicado do GitHub ao lado:

| vCPU | Ubicloud padrão | Ubicloud premium | GitHub x64 | Ubicloud arm64 | GitHub arm64 |
|---:|---:|---:|---:|---:|---:|
| 2 | 0,00125 | 0,002 | 0,006 | 0,00125 | 0,005 |
| 4 | 0,0025 | 0,004 | 0,012 | 0,0025 | 0,008 |
| 8 | 0,005 | 0,008 | 0,022 | 0,005 | 0,014 |
| 16 | 0,01 | 0,016 | 0,042 | 0,01 | 0,026 |
| 30 | 0,01875 | 0,030 | 0,077 | 0,01875 | 0,04687 |

Crédito: US$ 2,50/mês (1.250 min de 2 vCPU). Cobrança por minuto, mensal. Datacenters na
Alemanha. A página não diz limite de concorrência.

## 2. O que o repositório gasta hoje

`gh api orgs/nelsonboulangerie/settings/billing/usage` (medido): o repositório é **público**,
então o runner padrão do GitHub é de graça (líquido US$ 0).

| mês | Linux min | bruto | líquido |
|---|---:|---:|---:|
| set | 288.401 | US$ 1.730 | 0 |
| out | 510.536 | US$ 3.063 | 0 |
| nov | 773.608 | US$ 4.642 | 0 (mais `linux-4core` 16.872 min = US$ 184 líquidos) |

**Consequência:** rodar o preflight no runner padrão custa US$ 0. Ubicloud só compra
velocidade ou vaga, e o benchmark de 25/11 (plano #3634, §9.2) deu 1,20x em 8 vCPU.

## 3. Desenho

`.github/workflows/preflight-nuvem.yml`: sob demanda (`workflow_dispatch` com `-f runner=`, ou
push em `ci-preflight/**`), roda `python3 scripts/local_ci.py run preflight` e publica o
artefato `preflight-<sha>` com a evidência JSON. Não é check obrigatório.

O que muda no `make ready` (não feito neste PR): `find_evidence(tree)` hoje lê só
`~/Library/Caches/shopman-local-ci/evidence/<tree>.json`. Passaria a, sem evidência local,
procurar via `gh run list --workflow preflight-nuvem.yml --commit <head>` um run verde do
HEAD exato e baixar o artefato, conferindo `evidence.tree == HEAD^{tree}`. Evidência da nuvem
vale como a local (mesma chave, a árvore). Um `make preflight-nuvem` faria o push do branch
`ci-preflight/<pr>` e esperaria o run.

## 4. Passo do dono para a Ubicloud (só se quiser o runner pago)

Nada foi instalado nem criado. O dono: (1) criar conta em ubicloud.com; (2) em
Console › GitHub Runners, instalar o app da Ubicloud só neste repositório; (3) definir teto de
gasto lá; (4) dizer o rótulo (ex. `ubicloud-standard-8`). Depois: `-f runner=<rótulo>`.

## 5. Medição real (01/12/2026, runner padrão, US$ 0)

Run [46711738044](https://github.com/nelsonboulangerie/django-shopman/actions/runs/46711738044),
`ubuntu-latest` (4 vCPU), diff de infraestrutura (escopo inteiro, 39 passos): **todos verdes,
1404,7 s (23,4 min)** de preflight, mais 53 s de instalação; o job inteiro ~28 min. O mesmo diff
levou 26 min 45 s no Mac (§6 do plano #3634) e ~40 min com a máquina disputada. A evidência saiu
no artefato `preflight-<sha>` (`.json` com `tree`, `level`, `status`). O primeiro run (2 s)
reprovou por usar o `python3` do sistema, sem `yaml`; corrigido para a `.venv`.
