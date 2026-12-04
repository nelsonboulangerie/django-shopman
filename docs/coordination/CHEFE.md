# Estado do Chefe

## Fila
- Vazia. Até 17/12 vale a D1 (DEV-2026-166): só `reparo`, `remocao` e a implantação do esquema (DEV-2026-165, passos I2 a I11).

## Abertas
- Implantação DEV-2026-165: no `main` I1 a I4 (T9 pelo hook do git, #3978), I8 fase 1, modo às cegas (#3974, #3980). Na fila: limpeza de disco (#3979, DEV-2026-169). Com executor: I5 (#3973). I7 revisores: 90 rodadas feitas; leitura às cegas contra o gabarito em curso. I7 executores, I6, I9, I10 (371 a converter) a seguir.
- DEV-2026-168: alerta quando revisor externo (DeepSeek, Codex), o `claude` de linha de comando ou o Jev caem por saldo, chave ou login. Caso real em 03/12: DeepSeek sem saldo, e o `revisor.py` cortava o motivo (guarda o começo do stderr, o erro vem no fim).
- DEV-2026-170: fantasma também no operador, na Concierge (cópia local) e no Watchman (falha provocada); entra no I8.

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
- Travas de edição (03/12 noite): os hooks de projeto rodavam do checkout principal (4716 commits atrás, sem a trava) e passavam em silêncio. Agora o `~/.claude/hooks/trava-shopman.sh`, no `~/.claude/settings.json`, roda a trava da árvore do arquivo; Shopman sem a trava barra Edit/Write. Provado em sessão nova: decisão de camada e papel de Chefe barram. A sessão de Chefe aberta antes disso segue sem a trava de edição: ali seguram a disciplina e o hook de commit do git. O `claude` de linha de comando está com o login vencido (só o Opus de reserva depende dele).
- Segundo achado com a mesma raiz no mesmo PR volta ao desenho, não ao executor (§3.5; #3972, #3987).
- Prova ao revisor só em forma que ele roda (#3971); escopo decidido depois da revisão vira lacuna no `## Ficou de fora` com issue.
