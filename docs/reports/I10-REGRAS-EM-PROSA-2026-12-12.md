# I10, parte do repositório: regras em prosa do CLAUDE.md e da Passagem (12/12/2026)

Compromisso: DEV-2026-1125. Medida M7 (linhas do `CLAUDE.md`): 235 antes, 229 depois. Itens da
Passagem do `CHEFE.md`: 44 antes, 38 depois. As 675 memórias ficam de fora: estão em `~/.claude`,
fora do repositório, e dependem da autorização do dono para serem lidas.

Classes: **(a)** já tem trava que a máquina roda; **(b)** referência que fica; **(c)** obsoleta ou
duplicada. Regra de corte: do dono, só sai com trava provada; na dúvida, fica.

## Provas rodadas (saída verde em 12/12/2026, worktree sobre `origin/main`)

`check_frentes.py`, `local_ci.py migrations`, `check_money_integer.py`, `check_tenant_config.py`,
`check_surface_versions.py`, `check_surface_registry.py`, `check_cross_kernel_refs.py`,
`check_unfold_canonical.py`, `check_refusal_has_detail.py`, `check_guard_map.py`,
`check_test_cost.py`, `check_orchestrator_units.py`: todos com saída 0. Pytest verde (4919 testes):
`test_import_boundaries.py`, `test_vocabulario_de_tela.py`, `test_copy_sem_travessao.py`,
`test_help_text_sem_travessao.py`, `test_check_frentes.py`, `test_layer_decision.py`,
`test_check_tenant_config.py`, `test_check_orchestrator_units.py`. Depois da edição, o lote de
`test_check_frentes`, `test_local_ci`, `test_esteira`, `test_check_commitments`,
`test_layer_decision` e `test_revisor` rodou de novo: 487 testes passaram. A contagem final é 229
linhas no `CLAUDE.md` e 38 itens na Passagem.

## CLAUDE.md (por seção)

| Regra | Classe | Trava ou razão | Ação |
|---|---|---|---|
| §1.0 a §1.5 princípios do dono | (b) | O 0 já cita as travas; o resto é princípio, sem trava que o substitua | fica |
| §2 escrever só em worktree, `git add` nomeado, `git stash` | (b) | O hook `guard-paralelo.sh` mora em `~/.claude`, fora do repositório: não provável aqui | fica |
| §2 Migração com número repetido | (a) | `scripts/check_migrations.py` (item 4), `local_ci.py migrations` e `test_migracao_com_numero_repetido_reprova` | removida |
| §2 PR `CONFLICTING`, scratchpad, `pg_dump`, teste pelo `make`, Coordenação | (b) | sem trava (o `make ready` só barra CONFLICTING, e o texto ensina a ler o estado da fila) | fica |
| §3 Aprovação autoriza a esteira, palavra do dono, preflight na nuvem | (b) | decisão do dono e passo a passo, sem trava que o ensine | fica |
| §3 Corpo do PR | (b) | já é ponteiro para `check_camada.py`, `check_ficou_de_fora.py`, `check_commitments.py`; o texto de `Closes` e `not planned` não é checado | fica |
| §3 Nenhum turno com trabalho dormente | (b) | o hook de `Stop` depende da instalação local | fica |
| §3 Relate fato | (b) | sem trava | fica |
| §3 Desempenho da suíte | (a) | `check_test_cost.py` (seed, shards, pesos), `ci-time-watch.yml` (teto) | encurtada a ponteiro |
| §4 Solicitação e `make intake` | (b) | `check_commitments.py` valida o ledger, não ensina o gesto | fica |
| §5 Mapa, dependência, efeito em outro app | (b) | `test_import_boundaries.py` guarda a violação, mas o mapa é navegação | fica |
| §6 Core é sagrado (4 itens) | (b) | nenhuma trava prova chave nova em JSONField nem `_do_commit()` | fica |
| §7 Nomes e dados, catálogo e compra, URL | (b) | `check_money_integer.py` cobre só campo de modelo; o resto sem trava | fica |
| §7 Palavras e copy | (b) | `test_vocabulario_de_tela.py` e o guardrail do operator-kit já são citados; a regra do "aparelho" pede leitura da linha | fica |
| §7 Config de loja (ADR-042) | (b) | já cita `check_tenant_config.py`; é regra do dono | fica |
| §7 Versão única e registro de superfície | (a) | `check_surface_versions.py`, `check_surface_registry.py` | duas linhas viram uma |
| §7 SSE, `useNextFocus`, `MoreBelow`, envelope, Marketing, Admin | (b) | `check_unfold_canonical.py` guarda só páginas listadas; os guardrails do operator-kit não cobrem todo o texto | fica |
| §8 Admin/Unfold | (b) | ponteiro para a skill; trava só em páginas listadas | fica |
| §9 Comandos, §10 Leia antes | (b) | ponteiros | fica |

Resultado: 235 para 229 linhas. O teto da T8 (`TETO_CLAUDE_MD`) ainda é 235: descê-lo mexe em código e a T2 exige frente
ABERTA, que é do Chefe (issue #5059).

## Passagem do CHEFE.md (numeração pelas linhas do arquivo antes do PR)

| Linha | Item | Classe | Trava ou razão | Ação |
|---|---|---|---|---|
| 17 | PR de estado por rodada | (b) | | fica |
| 18 | executor roda o Revisor uma vez | (c) | está no esquema §3.5 | removida |
| 19 | D1 duas semanas sem funcionalidade | (c) | decisão registrada no esquema (tabela de decisões, D1) | removida |
| 20 | preferência de revisor e prazo do teste | (c) | tabela de papéis do esquema e `scripts/revisor.json` (`ordem`); prazo vencido, I7 decidido | removida |
| 21 | gabarito fora do repositório | (b) | localização de um dado externo; sem equivalente versionado | fica |
| 22 | uso do Jev | (b) | sem registro do desfecho do I7 | fica |
| 23 | pergunta operacional é do Chefe | (b) | | fica |
| 24 | fetch raso | (b) | | fica |
| 25 | `make ready` logo após o preflight | (b) | | fica |
| 26 | acelerar; executor roda `--sem-publicar` | (b)+(c) | só o primeiro trecho é do dono; o segundo está no esquema §3.5 | trecho removido |
| 27 | travas de papel (04/12) | (b) | prova de instalação local | fica |
| 28 | segundo achado, mesma raiz | (b) | | fica |
| 29 | Chefe é uma sessão | (b) | | fica |
| 30 | prosa que contradiz perde | (b) | | fica |
| 31 | Core sagrado | (b) | regra do dono; `check_cross_kernel_refs` não prova autorização | fica |
| 32 | outros modelos como braços | (b) | | fica |
| 33 | spec que volta duas vezes | (b) | | fica |
| 34 | prova só em forma que o revisor roda | (b) | | fica |
| 35 | decide o Chefe | (b) | | fica |
| 36 | vaga por arquivo (T1); revisor nunca para | (a)+(b) | T1 em `check_frentes.py`; a segunda frase não tem trava | primeira frase removida |
| 37 | `isolation: "remote"`, refspec, `codex exec` | (b) | | fica |
| 38 | símbolo novo exige manifesto | (b) | `check_orchestrator_units.py` tem a checagem, mas a falha não foi provocada por execução aqui | fica |
| 39 | até a 185 entrar, à mão | (c) | frente DEV-2026-185 está FECHADA; a regra virou trava | removida |
| 40 | aceite com variáveis da CI falsas | (a) | `scripts/revisor.py` roda o aceite com `GITHUB_REF`, `PR_BASE_SHA`, `PR_BODY` falsos | removida |
| 41 | `## Camada` em três linhas | (b) | `check_camada.py` existe, mas a reprovação de uma linha só não foi provada por execução | fica |
| 42 | `make brief` não copia bordas | (b) | `brief.py` ainda não copia | fica |
| 43 | revisor sem o corpo do PR | (b) | | fica |
| 44 | fechar ficha muda só o estado | (b) | a T5 cobre o fechamento, o resto é lição | fica |
| 45 | ficha errou quatro vezes | (b) | | fica |
| 46 | espera com qualquer desfecho | (b) | `esteira.py vigia` e `test_esteira.py` cobrem, mas não foram rodados depois da edição | fica |
| 47 | corpo de reparo, `Origem do defeito` | (a)+(b) | T6 em `check_commitments.py`; fica a lição do `rerun` | reduzida |
| 48 | aceite não se reprova por cobertura | (b) | | fica |
| 49 | critério do revisor mora na ordem | (b) | | fica |
| 50 | teste que copia ficha real | (b) | | fica |
| 51 | T6 quer UMA linha | (a)+(c) | T6; duplicada na linha 47 | removida |
| 52 | espera e fila pela esteira | (b) | comandos sem outra lista | fica |
| 53 | `pipefail` | (b) | | fica |
| 54 | `make ready` da worktree na cabeça do PR | (b) | | fica |
| 55 | auto-merge de PR de outro dono | (b) | | fica |
| 56 | corpo editado: commit vazio | (b) | | fica |
| 57 | fila derruba ficha por T1 | (b) | | fica |
| 58 | parâmetros legais vencem em 90 dias | (b) | a trava barra no dia; a prosa guarda a data | fica |
| 59 | I7: ordem de revisores e executor | (b) | `scripts/revisor.json` e o esquema dizem o mesmo, sem prova por execução | fica |
| 60 | da rodada 3, só defeito medido | (b) | | fica |

Resultado: 44 itens para 38 (6 removidos por inteiro, 3 reduzidos).
