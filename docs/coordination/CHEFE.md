# Estado do Chefe

## Fila
- DEV-2026-1237 (15/12, dono: "Prioridade para PDV funcional SEM RESSALVAS!"): o balcão saiu APTO COM RESSALVA na avaliação só de código do main 360c22323 (5 partes, nenhuma NÃO APTO). Onda 1 em trilho rápido, executor Opus, revisor DeepSeek (Codex de reserva), prazo 07h00 de 16/12: L1 caixa e estorno; L2 NFC-e emissão e cancelamento; L3 bobina da NFC-e (Reforma Tributária, datada 01/01/2027, e contingência); L4 impressão que não mente; L5 venda e Pix do balcão e cupom. Onda 2: balança EAN-13 (#2401), turno de ontem e conferência de cartão e Pix no fechamento, venda sem conexão com NFC-e em contingência, KDS; depois os consertos P fora do balcão (iFood, cartão online, Compras, calendário, Central, B.I.). A maquininha integrada (#5097) segue pós go-live por decisão do dono. Até 17/12 vale a D1 (DEV-2026-166): só `reparo`, `remocao` e a implantação do esquema.

## Abertas
- Plano até o I11 (Chefe, 07/12; página ao dono: https://claude.ai/artifact/QTNCm49L8Dd1eVkh6Q4J75): 10 a 12/12 I8 fase 2 (operador e Watchman; Concierge estacionada); 11 a 15/12 I10; 16/12 placar M1 a M8; 17/12 I11.
- Em 08/12 fecharam 189 (esteira no repositório, #4482), 230, 232, 233, 244, 245, 246, 248, 250, 252, 253, 254, 255, 257, 263, 264, o I7 e a leitura do I9. Em curso: 251 (ficha #4399 e execução #4418), 256, #3960 fatia 2 e os lotes de reparo da triagem (`docs/reports/FICOU-DE-FORA-TRIAGE-2026-12-07.md`).
- Para o I11: provas offline que não alcançam evidência de navegador ou da web (249, 263, 264 voltaram duas vezes por isso), a vaga T1 do `orchestrator-inventory.json` (remoções em série), o aviso de vencimento dos parâmetros legais (#4491), a arte do Menu Café (#4392, ficha #4437, por decisão do dono em 08/12) e a Concierge.
- DEV-2026-168: alerta quando revisor externo, o `claude` de linha de comando ou o Jev caem por saldo, chave ou login.

## Esperando o dono
- 42 decisões de 12/12 (issues que só ele decide, Core C1 a C12 inclusive; respondidas no chat em 12/12: #2665, #3785, #2340 e #4443, que geraram #5095, #5096 e #5097), cada uma com exemplo e recomendação, na página de Pendências: https://claude.ai/artifact/79ddveqx5xEd7uRL8i8qN9 (ids `d1212-<issue>`; as respostas caem no db da página, coleção `answers`).

## Passagem
- Um PR de estado do esquema por rodada (ficha, `CHEFE.md` e spec juntos), não um por decisão. Em 03 e 04/12, 19 de 23 grupos da fila foram puxados por PR só de docs, com média de 18 min. Medir de novo em 07/12.
- Gabarito do teste de revisores (20 com defeito, 10 controles) fica FORA do repositório, na pasta de notas da sessão do Chefe (`gabarito-revisores-2026-12.json`).
- Jev (decisão tipada, nunca lê nem escreve código) será medido no I7 em quatro usos: alarme de funcionalidade com nome de conserto, conferir o revisor, tipo do pedido na entrada, triagem do que vai ao dono. Chave: a que já existe.
- O dono não quer pergunta operacional (qual chave, qual ferramenta, onde gravar): é do Chefe, que decide e conta em uma linha.
- Fetch raso no `.git` compartilhado corta o histórico de todas as worktrees (03/12): conserto é `git fetch --unshallow origin`.
- `make ready` logo depois do preflight na nuvem terminar pode não achar o artefato ainda e cair na evidência local `fast`: repetir em um minuto (03/12, #3967).
- Dono (03/12): acelerar sempre que seguro (paralelo, nuvem).
- Travas (04/12, depois do #3988): nenhuma marca por worktree. O papel é da sessão, em `<git-common-dir>/shopman-papeis/<CLAUDE_CODE_SESSION_ID>`, gravado só pela skill `/chefe`; o hook de commit pergunta à variável e deixa passar `agent-*`. O `~/.claude/hooks/trava-shopman.sh` roda a trava da árvore do arquivo. Provado em 04/12 por ferramenta numa sessão do app (Write: sem decisão de camada barra; com papel de Chefe barra; sessão comum com decisão passa) e por commit real no hook instalado (id do Chefe barra; outro id passa na worktree onde o Chefe rodou comandos). O commit de código por ferramenta numa sessão com papel não foi feito: o classificador do modo automático o recusa. Lacunas declaradas na #3977. O `claude` de linha de comando segue com o login vencido (só o Opus de reserva depende dele).
- Segundo achado com a mesma raiz no mesmo PR volta ao desenho, não ao executor (§3.5; #3972, #3987).
- Chefe é UMA sessão de vida longa (dono, 04/12, substitui a regra de 02/12). Depois de compactar: `make estado`, esta seção e a nota de estado vivo, e segue. Nunca abre sessão-filha nem grava memória de passagem; lição nova entra aqui, num PR de estado. Sessão nova só quando o dono a abrir, de topo, começando por `/chefe`.
- Regra em prosa (memória, hook) que contradiz este arquivo ou o esquema perde: vale o versionado, e a prosa se corrige na hora (04/12, aninhamento de Chefes).
- Core sagrado (dono, 04/12): mudança em `packages/`, inclusive remoção de código sem chamador e ficha já ABERTA, só entra com autorização EXPLÍCITA do dono, dada depois de um laudo de como o pacote foi concebido e com prova de que não há regressão. "Duvide da implementação, acredite no Core." Casos: 176 (autorizado depois do laudo), 181 (só 5 resíduos; `ids.py` é contrato e fica).
- Outros modelos como braços na implantação (dono, 04/12): Codex e DeepSeek leem (I9, levantamentos) e executam tarefas de spec fechada, sob o Chefe. Quem escreve nunca revisa, e toda análise de um modelo é conferida pelo outro (rodada invertida: CONFIRMA, REFUTA ou DECISÃO, cada um com prova própria). Nada da memória do dono vai a modelo externo. Primeiro caso: remoção 180 (#4056), escrita pelo Codex e revisada pelo DeepSeek.
- Spec que volta duas vezes pela mesma família de raiz fecha pelo CONTRATO, não pelo caso: a 177 só parou de deixar conserto preguiçoso passar quando a ficha fixou as entradas do acerto (matriz de preparo, linha lida do movimento e do ticket), #4050 e #4053.
- Prova ao revisor só em forma que ele roda (#3971); escopo decidido depois da revisão vira lacuna no `## Ficou de fora` com issue.
- Decide o Chefe, sem perguntar (dono, 04/12): escopo, critério de vaga, desempenho da CI, ordem e modelos. Ao dono só credencial dele, reseed, produto ou escopo, apagar dado e Core.
- Revisor nunca para: DeepSeek, Codex, Opus e, se todos caírem, o Chefe revisa interinamente (#4068).
- `isolation: "remote"` do Agent rodou LOCAL sem aviso (04/12): nuvem de verdade é sessão de nuvem ou o preflight. No zsh, refspec é `"${h}:refs/..."` (`$h:r` corta o SHA). `codex exec` precisa de `</dev/null`.
- Símbolo novo de nível superior em `shopman/shop/` exige o manifesto `docs/architecture/orchestrator-units.json` no `pode_tocar` (#4066).
- Despacho dá a `## Camada` em três linhas (`Camada:`, `A base já resolve:`, `Por que não é remendo:`); numa linha só a trava reprova depois de revisor e preflight verdes (#4103).
- O `make brief` não copia o bloco de bordas da ficha: até a 189 t2, o Chefe as anexa ao despacho.
- Revisor que não lê o corpo do PR não respeita lacuna declarada: achado que pode voltar como importante se conserta no PR (#4113 voltou importante na rodada 8 do #4107). Família de bordas que reaparece (3 rodadas) se fecha pelo desenho, em lista do que vale, nunca caso a caso (#4110).
- Fechar ficha muda só o `estado` (isento da auditoria); a T5 confere o fechamento pela máquina. A narrativa vai ao corpo do PR: prosa de fato na ficha sem `provas` é lacuna importante na auditoria (#4114).
- Ficha errou quatro vezes em 04/12 (184 pesos de shard, 183 `weight_for`, 177 manifesto, 172 t3 ordem): afirmação de fato sem execução é hipótese. Falha repetida do mesmo tipo é defeito do processo: o Chefe para e redesenha sem esperar o dono (185).
- Toda espera em segundo plano sai em QUALQUER desfecho: merge, check vermelho (só o resultado mais recente de cada check), fora da fila sem auto-merge, verde e fora da fila há 15 min, ou prazo vencido (`vigia-pr.sh` na pasta de notas). O #4085 ficou 2h verde, com auto-merge e fora da fila, e o laço que só esperava "MERGED" não acordou ninguém (dono, 04/12: "não queria ter que ser babá"). Executor despachado tem prazo com despertador.
- A linha `Origem do defeito` do corpo do PR é da T6 (`check_commitments.py`).
- Aceite não se reprova por falta de cobertura (DEV-2026-188): sete rodadas seguidas do #4088 acharam pares novos (7, 3, 3, 5, 4, 2, 3); sob a regra "só defeito do próprio aceite que a máquina vê" passou na primeira. A falta de cobertura vira borda nominal da tarefa, na ficha e no docstring do aceite ("fora do aceite (entregue à tN)").
- Critério que o revisor aplica mora na ORDEM dele (`.claude/agents/revisor.md`) e no DIFF; ele roda sem o corpo do PR e a ordem vence a ficha (#4092, DEV-2026-187).
- Teste que copia ficha real força o estado na cópia; nunca depende do estado real (186, 187).
- Espera e fila pela esteira do repositório (DEV-2026-189, #4482): `make vigia pr=N`, `make fila pr=N [apos=M]`, `make revisa-e-enfileira pr=N [sem_preflight="motivo"]` e `make fecha frente=DEV-AAAA-NNN pr=N` (espera o merge e o Deploy Images, abre o PR que muda só o `estado` e o enfileira). O `make` troca o código de saída por 2; quando o desfecho importa, `python3 scripts/esteira.py`. Os scripts soltos da pasta de notas se aposentam.
- Cadeia em shell com `| grep` antes de `&&` engole a falha: o passo seguinte roda mesmo assim (08/12, a 251 ficou esperando uma execução que não entraria). Toda cadeia usa `set -o pipefail`.
- `make ready` roda da worktree na cabeça do PR (a de `main` não tem a linha do ledger nova e reprova o `Compromisso`); `gh pr merge --auto` não enfileira quando a fila manda.
- Auto-merge desligado em PR de outro dono não se religa: quem é dono enfileira o seu (08/12, recusa do classificador respeitada).
- Corpo editado depois do check: `gh run rerun <run> --failed` no Quality basta (ele lê o corpo vivo, DEV-2026-1407, #5476); `Ficou de fora` e `Camada` rodam sozinhos na edição. Fechar e reabrir o PR ou commit vazio não é mais preciso.
- Fila que derruba ficha por T1 (dois ABERTA no mesmo arquivo) só volta depois que a outra fecha no `main`; confira o log do `Quality + deploy contract` do `merge_group` antes de reenfileirar (251 e 255, 08/12).
- Parâmetros legais (`shopman/shop/legal_parameters.py`) vencem em 90 dias (`JANELA_DE_REVISAO_DIAS`), mas o vencimento NÃO trava mais a fila (#5677): o `maintenance_worker` roda `conferir_parametros_legais --vencidos --alertar` e o aviso crítico nasce 14 dias antes (`DIAS_DE_AVISO`), sai no sino e no e-mail do gestor, e a ponte de incidentes abre a issue `alerta` para a Engenharia (`legal_parameter_stale` em `shopman/backstage/incidents/owners.py`), que renova o `conferido_em`. Cada leitura mora em `docs/reference/normas/`. Os 8 vencem juntos em 09/03/2027 (#4491).
- Trava por AST de "quem chama X" sempre tem mais uma fuga (apelido, import relativo, atribuição anotada: quatro rodadas no #5682, 22/12). Para "nada se perde", a repescagem que fecha a classe (heartbeat que refaz a tarefa que faltou, com dedupe) vence a guarda de quem chama.
- I7 decidido em 08/12: revisor na ordem DeepSeek, Codex, Opus; executor Haiku, sobe a Sonnet acima de 120 linhas ou depois de duas reprovações.
- Da rodada 3 em diante só defeito medido reprova a ficha; reprovou duas vezes pela mesma razão, para e redesenha (249, 263, 264).
- Acesso a arquivo (dono, 11/12): o Chefe lê e escreve só dentro de `~/Dev`. Saída de comando e de agente vai para `~/Dev/Claude/.chefe-trabalho/`, nunca para `/private/tmp`; o classificador recusa a leitura de lá.
- APROVA vale para a árvore exata: qualquer mudança depois dele, até subir um teto na ficha, pede nova rodada antes do `make ready` (#5081 caiu no T4). E o auto-merge ligado por um `make ready` antigo continua ligado depois de um REPROVA: desligue (`gh pr merge N --disable-auto`) ao saber do REPROVA (#5083, #5079).
- Achado do revisor sobre linhas alheias à frente num arquivo do diff costuma ser base velha: compare com `git merge-base origin/main <head>` antes de mexer (#5079, `runtime-gate.yml`). Ref de PR com force-push só se atualiza com `+` no fetch.
- `pgrep -f padrão` acha a si mesmo: use `pgrep -f "[x]..."`.
- Página de Pendências: a lista lida do db vem congelada (`push` lança "object is not extensible" e a página toda some). Copie antes de juntar e confira a página renderizada depois de qualquer mudança no `boot()`.
- Teto não sobe, divide (15-16/12): quatro reincidências (#5279, #5282, a tentativa no #5340 e a do L27). A trava mecânica é a #5293, depois do I11.
- Desenho antes do executor (15-16/12, completa a regra do segundo achado): o Chefe escreve o desenho, o Auditor (agente Plan, sem escrita) o ataca e só então o executor implementa (Pix #5250, link #5261).
- Pedido ao dono por `packages/` (15-16/12): a prova escrita vem ANTES (o que existe com arquivo:linha, por que não resolve, por que é geral) e varre TODOS os pacotes afetados. No L27 faltou o stockman e foi preciso um segundo pedido.
- Regra fiscal se pesquisa na lei, sem esperar o contador (ex.: Ajuste SINIEF 19/16, cl. 15ª e cl. 11ª §1º IV "a").
- Esta máquina tem 8 GB: no máximo 3 executores ao mesmo tempo e um teste pesado por vez.
- PR verde com auto-merge que não entra na fila: há no rollup um run antigo CANCELLED ou FAILURE de "Ficou de fora declarado" ou "Camada declarada"; `gh run rerun <id>` destrava.
- O red-green do trilho rápido só aceita AssertionError: `pytest.raises` que dá "DID NOT RAISE" reprova (#5339). Teste o desfecho com `assert`.
- DeepSeek sem saldo: o `revisor.py` cai sozinho no codex, e o lock do codex serializa as revisões.
- Ordem do go-live (dono, 17/12): o PDV abre primeiro, com a loja online, o iFood e o WhatsApp fechados. Se o Stripe atrasar, a loja pode abrir só com Pix.
- Spec do app na DO só por `make deploy-spec-apply` (#5440, #5450): ele parte do spec vivo e mantém os segredos. Nunca `apps update` com o arquivo `.do`, que leva SECRET sem valor e o esvazia.
- Token escopado da DO falha no `doctl auth init` e funciona na API: grave o token no config do doctl. O antigo só se revoga depois de provar o novo (17/12).
- Merge só com APROVA do revisor, nunca por override. REPROVA só por achado pré-existente: o PR fica draft até a dependência entrar (#5270, esperando o Core #5299).
