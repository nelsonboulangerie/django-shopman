# Estado do Chefe

## Fila
- Vazia. Até 17/12 vale a D1 (DEV-2026-166): só `reparo`, `remocao` e a implantação do esquema (DEV-2026-165, passos I2 a I11).

## Abertas
- Plano até o I11 (Chefe, 07/12; página ao dono: https://claude.ai/artifact/QTNCm49L8Dd1eVkh6Q4J75): 08/12 fecha a fila em curso e leva a DEV-2026-189 a PRONTA; 09 a 10/12 I7 (prazo ao dono 10 a 11/12); 09 a 12/12 I9 (11 de 28 módulos por ler, uma remoção por módulo); 10 a 11/12 189 em execução; 10 a 12/12 I8 fase 2 (operador e Watchman; Concierge estacionada); 11 a 15/12 I10; 16/12 placar M1 a M8; 17/12 I11.
- Em curso em 07/12: 230 (T2 #4364), 232 e 233 em série (dividem `permissions.py`), 234, 244, 245, 246, 248; lacunas #4121, #4191, #4265, #4228. Esperam frente aberta: #3960 fatias 2 a 4 (230), #4343 (233), #4337 (232), #4345 e #4351 (234), #4108 (244, 246).
- Implantação DEV-2026-165: no `main` I1 a I6 e I5b. Em 07/12 fecharam 37 frentes; M1 de 8 dias 1,24 (fix 67 ÷ feat 54).
- I9: 183 com PR #4078 parado (ficha errada no `weight_for`, #4080); #4070 e #4072 viraram 233 e 232.
- DEV-2026-168: alerta quando revisor externo, o `claude` de linha de comando ou o Jev caem por saldo, chave ou login.

## Esperando o dono
- Nada.

## Passagem
- Um PR de estado do esquema por rodada (ficha, `CHEFE.md` e spec juntos), não um por decisão. Em 03 e 04/12, 19 de 23 grupos da fila foram puxados por PR só de docs, com média de 18 min. Medir de novo em 07/12.
- O executor roda o Revisor UMA vez antes de devolver, com o teste do achado primeiro (§3.5 e §3.7); nunca em laço "até APROVA".
- D1 decidida em 03/12 (DEV-2026-166): duas semanas sem funcionalidade nova, até o I11 (17/12).
- Revisor: preferência do dono DeepSeek, depois Codex, Opus de reserva; a prova é a §8 (I7). Prazo dado ao dono: números do teste de revisores entre 05 e 06/12; 10 a 11/12 é o limite.
- Gabarito do teste de revisores (20 com defeito, 10 controles) fica FORA do repositório, na pasta de notas da sessão do Chefe (`gabarito-revisores-2026-12.json`).
- Jev (decisão tipada, nunca lê nem escreve código) será medido no I7 em quatro usos: alarme de funcionalidade com nome de conserto, conferir o revisor, tipo do pedido na entrada, triagem do que vai ao dono. Chave: a que já existe.
- O dono não quer pergunta operacional (qual chave, qual ferramenta, onde gravar): é do Chefe, que decide e conta em uma linha.
- Fetch raso no `.git` compartilhado corta o histórico de todas as worktrees (03/12): conserto é `git fetch --unshallow origin`.
- `make ready` logo depois do preflight na nuvem terminar pode não achar o artefato ainda e cair na evidência local `fast`: repetir em um minuto (03/12, #3967).
- Dono (03/12): acelerar sempre que seguro (paralelo, nuvem); executor roda o revisor com `--sem-publicar` antes de devolver; o Chefe publica.
- Travas (04/12, depois do #3988): nenhuma marca por worktree. O papel é da sessão, em `<git-common-dir>/shopman-papeis/<CLAUDE_CODE_SESSION_ID>`, gravado só pela skill `/chefe`; o hook de commit pergunta à variável e deixa passar `agent-*`. O `~/.claude/hooks/trava-shopman.sh` roda a trava da árvore do arquivo. Provado em 04/12 por ferramenta numa sessão do app (Write: sem decisão de camada barra; com papel de Chefe barra; sessão comum com decisão passa) e por commit real no hook instalado (id do Chefe barra; outro id passa na worktree onde o Chefe rodou comandos). O commit de código por ferramenta numa sessão com papel não foi feito: o classificador do modo automático o recusa. Lacunas declaradas na #3977. O `claude` de linha de comando segue com o login vencido (só o Opus de reserva depende dele).
- Segundo achado com a mesma raiz no mesmo PR volta ao desenho, não ao executor (§3.5; #3972, #3987).
- Chefe é UMA sessão de vida longa (dono, 04/12, substitui a regra de 02/12). Depois de compactar: `make estado`, esta seção e a nota de estado vivo, e segue. Nunca abre sessão-filha nem grava memória de passagem; lição nova entra aqui, num PR de estado. Sessão nova só quando o dono a abrir, de topo, começando por `/chefe`.
- Regra em prosa (memória, hook) que contradiz este arquivo ou o esquema perde: vale o versionado, e a prosa se corrige na hora (04/12, aninhamento de Chefes).
- Core sagrado (dono, 04/12): mudança em `packages/`, inclusive remoção de código sem chamador e ficha já ABERTA, só entra com autorização EXPLÍCITA do dono, dada depois de um laudo de como o pacote foi concebido e com prova de que não há regressão. "Duvide da implementação, acredite no Core." Casos: 176 (autorizado depois do laudo), 181 (só 5 resíduos; `ids.py` é contrato e fica).
- Outros modelos como braços na implantação (dono, 04/12): Codex e DeepSeek leem (I9, levantamentos) e executam tarefas de spec fechada, sob o Chefe. Quem escreve nunca revisa, e toda análise de um modelo é conferida pelo outro (rodada invertida: CONFIRMA, REFUTA ou DECISÃO, cada um com prova própria). Nada da memória do dono vai a modelo externo. Primeiro caso: remoção 180 (#4056), escrita pelo Codex e revisada pelo DeepSeek.
- Spec que volta duas vezes pela mesma família de raiz fecha pelo CONTRATO, não pelo caso: a 177 só parou de deixar conserto preguiçoso passar quando a ficha fixou as entradas do acerto (matriz de preparo, linha lida do movimento e do ticket), #4050 e #4053.
- Prova ao revisor só em forma que ele roda (#3971); escopo decidido depois da revisão vira lacuna no `## Ficou de fora` com issue.
- Decide o Chefe, sem perguntar (dono, 04/12): escopo, critério de vaga, desempenho da CI, ordem e modelos. Ao dono só credencial dele, reseed, produto ou escopo, apagar dado e Core.
- Vaga se decide por arquivo em comum (T1, #4063), não por número. Revisor nunca para: DeepSeek, Codex, Opus e, se todos caírem, o Chefe revisa interinamente (#4068).
- `isolation: "remote"` do Agent rodou LOCAL sem aviso (04/12): nuvem de verdade é sessão de nuvem ou o preflight. No zsh, refspec é `"${h}:refs/..."` (`$h:r` corta o SHA). `codex exec` precisa de `</dev/null`.
- Símbolo novo de nível superior em `shopman/shop/` exige o manifesto `docs/architecture/orchestrator-units.json` no `pode_tocar` (#4066).
- Até a 185 entrar, à mão: ficha nova só vai a PRONTA com ataque cruzado e provas rodadas; despacho só pelo `make brief`; um veredito publicado por árvore, nunca o JSON do executor; `make ready` de worktree em `origin/main` (lia o ledger do checkout velho, #4079).
- Aceite que passa local e quebra na CI: teste herdou `GITHUB_REF` e `PR_BASE_SHA` do runner (#4100, conserto #4103). Todo aceite roda também com as variáveis da CI falsas (borda da 185 t4).
- Despacho dá a `## Camada` em três linhas (`Camada:`, `A base já resolve:`, `Por que não é remendo:`); numa linha só a trava reprova depois de revisor e preflight verdes (#4103).
- O `make brief` não copia o bloco de bordas da ficha: até a 189 t2, o Chefe as anexa ao despacho.
- Revisor que não lê o corpo do PR não respeita lacuna declarada: achado que pode voltar como importante se conserta no PR (#4113 voltou importante na rodada 8 do #4107). Família de bordas que reaparece (3 rodadas) se fecha pelo desenho, em lista do que vale, nunca caso a caso (#4110).
- Fechar ficha muda só o `estado` (isento da auditoria); a T5 confere o fechamento pela máquina. A narrativa vai ao corpo do PR: prosa de fato na ficha sem `provas` é lacuna importante na auditoria (#4114).
- Ficha errou quatro vezes em 04/12 (184 pesos de shard, 183 `weight_for`, 177 manifesto, 172 t3 ordem): afirmação de fato sem execução é hipótese. Falha repetida do mesmo tipo é defeito do processo: o Chefe para e redesenha sem esperar o dono (185).
- Toda espera em segundo plano sai em QUALQUER desfecho: merge, check vermelho (só o resultado mais recente de cada check), fora da fila sem auto-merge, verde e fora da fila há 15 min, ou prazo vencido (`vigia-pr.sh` na pasta de notas). O #4085 ficou 2h verde, com auto-merge e fora da fila, e o laço que só esperava "MERGED" não acordou ninguém (dono, 04/12: "não queria ter que ser babá"). Executor despachado tem prazo com despertador.
- Corpo de PR de reparo ou correção leva `Origem do defeito: #N` (T6, #4086). Corpo editado depois do check não vale por `rerun`, que relê o evento antigo: feche e reabra o PR (mesmo HEAD).
- Aceite não se reprova por falta de cobertura (DEV-2026-188): sete rodadas seguidas do #4088 acharam pares novos (7, 3, 3, 5, 4, 2, 3); sob a regra "só defeito do próprio aceite que a máquina vê" passou na primeira. A falta de cobertura vira borda nominal da tarefa, na ficha e no docstring do aceite ("fora do aceite (entregue à tN)").
- Critério que o revisor aplica mora na ORDEM dele (`.claude/agents/revisor.md`) e no DIFF; ele roda sem o corpo do PR e a ordem vence a ficha (#4092, DEV-2026-187).
- Teste que copia ficha real força o estado na cópia; nunca depende do estado real (186, 187).
- T6 quer UMA linha `Origem do defeito: #N`, valor exato; outra origem vai em prosa. Corpo editado: feche e reabra o PR.
- Espera e fila pelos scripts da pasta de notas: `vigia-pr.sh` (sai em qualquer anomalia), `fila-pr.sh` (religa o auto-merge quando o GitHub não enfileira: #4085 e #4092) e `revisa-e-enfileira.sh` (update-branch, preflight, revisor uma vez, fila).
