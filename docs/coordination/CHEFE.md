# Estado do Chefe

## Fila
- Vazia. Até 17/12 vale a D1 (DEV-2026-166): só `reparo`, `remocao` e a implantação do esquema (DEV-2026-165, passos I2 a I11).

## Abertas
- Implantação DEV-2026-165: no `main` I1 a I4, I7 revisores (DeepSeek revisa, Codex reserva; placar em `docs/coordination/placar/`), I8 fase 1, modo às cegas, limpeza (DEV-2026-169, #3979 e #3987; ligada pelo Chefe em 04/12 depois de ler o ensaio, 15,17 GB em 246 itens, só o que se regenera: roda todo dia na tarefa agendada das 9h, com registro em `~/.shopman-limpeza/`), T9 sem marca (DEV-2026-171, #3988). Com executor: I5 (#3973); revisor seguro com teto de 15 achados e laço no `executor.md`; aceite da DEV-2026-172 (Opus, #4012, refeito sobre o campo tipado `"constituicao"`). Depois do I5: I5b (#4028, um veredito por revisor). Em rascunho: fichas de reparo e o plano do I9. A seguir: DEV-2026-172 tarefas 2 e 3, rodada às cegas do `deepseek-v4-pro`, travas da #4000, I7 executores, I6, I9, I10, vigia da máquina (carga, memória e disco no `make estado`, com alerta). Executor novo roda na nuvem por padrão; a máquina local (8 GB) fica com `check-fast` e o Revisor.
- DEV-2026-168: alerta quando revisor externo (DeepSeek, Codex), o `claude` de linha de comando ou o Jev caem por saldo, chave ou login. Caso real em 03/12: DeepSeek sem saldo, e o `revisor.py` cortava o motivo (guarda o começo do stderr, o erro vem no fim).
- DEV-2026-170: fantasma também no operador, na Concierge (cópia local) e no Watchman (falha provocada); entra no I8.

## Esperando o dono
- Nada.

## Passagem
- Um PR de estado do esquema por rodada (ficha, `CHEFE.md` e spec juntos), não um por decisão. Em 03 e 04/12, 19 de 23 grupos da fila foram puxados por PR só de docs, com média de 18 min. Medir de novo em 07/12.
- O executor roda o Revisor em laço antes de devolver (§3.5); o Chefe só recebe APROVA, decisão de spec ou raiz repetida.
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
