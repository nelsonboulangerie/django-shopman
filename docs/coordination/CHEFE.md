# Estado do Chefe

## Fila
- Vazia. Até 17/12 vale a D1 (DEV-2026-166): só `reparo`, `remocao` e a implantação do esquema (DEV-2026-165, passos I2 a I11).

## Abertas
- DEV-2026-167 (reparo): teste do PIN do gerente no PDV falha por sorte. Tarefa 1 (haiku) sai depois do I4, para estrear o revisor.
- Implantação DEV-2026-165: I1, I2, I3 e I8 (fase 1) no `main`; I4 (revisor, T4, T9) com executor Opus.

## Esperando o dono
- Desde 03/12: sim para a tarefa agendada do fantasma às 4h nesta máquina (o classificador barra criar config persistente sem a palavra dele).

## Passagem
- D1 decidida em 03/12 (DEV-2026-166): duas semanas sem funcionalidade nova, até o I11 (17/12).
- Revisor: preferência do dono DeepSeek, depois Codex, Opus de reserva; a prova é a §8 (I7). Prazo dado ao dono: números do teste de revisores entre 05 e 06/12; 10 a 11/12 é o limite.
- Gabarito do teste de revisores (20 com defeito, 10 controles) fica FORA do repositório, na pasta de notas da sessão do Chefe (`gabarito-revisores-2026-12.json`).
- Jev (decisão tipada, nunca lê nem escreve código) será medido no I7 em quatro usos: alarme de funcionalidade com nome de conserto, conferir o revisor, tipo do pedido na entrada, triagem do que vai ao dono. Chave: a que já existe.
- O dono não quer pergunta operacional (qual chave, qual ferramenta, onde gravar): é do Chefe, que decide e conta em uma linha.
- Fetch raso no `.git` compartilhado corta o histórico de todas as worktrees (03/12): conserto é `git fetch --unshallow origin`.
