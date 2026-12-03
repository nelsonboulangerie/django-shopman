# Estado do Chefe

## Fila
- Vazia. Até 17/12 vale a D1 (DEV-2026-166): só `reparo`, `remocao` e a implantação do esquema (DEV-2026-165, passos I2 a I11).

## Abertas
- Implantação DEV-2026-165: no `main` I1 a I4, I8, chave do DeepSeek (#3968). Na fila: T9 (#3970, papel do Chefe pelo estado real do repositório; lacuna em #3972) e a regra da prova verificável ao revisor (#3971). Com executor: I5 (falha estrita, T5) e o modo às cegas do revisor (preparo do I7). Em leitura: candidatas do teste de executores (I7) e a triagem das 677 memórias (I10; cópia em `~/.shopman-memoria-backup/`, nada sai sem reconferência inteira e sem a palavra do dono).
- DEV-2026-168: alerta quando revisor externo (DeepSeek, Codex) ou Jev cai por saldo, chave ou rede; sai depois do modo às cegas (mesmo arquivo).

## Esperando o dono
- Nada.

## Passagem
- D1 decidida em 03/12 (DEV-2026-166): duas semanas sem funcionalidade nova, até o I11 (17/12).
- Revisor: preferência do dono DeepSeek, depois Codex, Opus de reserva; a prova é a §8 (I7). Prazo dado ao dono: números do teste de revisores entre 05 e 06/12; 10 a 11/12 é o limite.
- Gabarito do teste de revisores (20 com defeito, 10 controles) fica FORA do repositório, na pasta de notas da sessão do Chefe (`gabarito-revisores-2026-12.json`).
- Jev (decisão tipada, nunca lê nem escreve código) será medido no I7 em quatro usos: alarme de funcionalidade com nome de conserto, conferir o revisor, tipo do pedido na entrada, triagem do que vai ao dono. Chave: a que já existe.
- O dono não quer pergunta operacional (qual chave, qual ferramenta, onde gravar): é do Chefe, que decide e conta em uma linha.
- Fetch raso no `.git` compartilhado corta o histórico de todas as worktrees (03/12): conserto é `git fetch --unshallow origin`.
- `make ready` logo depois do preflight na nuvem terminar pode não achar o artefato ainda e cair na evidência local `fast`: repetir em um minuto (03/12, #3967).
- Dono (03/12): acelerar sempre que seguro (paralelo, nuvem); executor roda o revisor com `--sem-publicar` antes de devolver; o Chefe publica.
- Prova ao revisor só em forma que ele roda (#3971); escopo decidido depois da revisão vira lacuna no `## Ficou de fora` com issue.
