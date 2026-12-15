# Piloto: Superpowers no Executor e portões do Spec-kit na ficha

Compromisso: DEV-2026-1236 (pedido do dono em 15/12/2026). Os resultados vão para
`docs/coordination/placar/piloto-superpowers-speckit-2026-12.json`.

## Por que

Linha de base: 272 PRs mergeados entre 08/12 e 15/12 que passaram pelo revisor. A contagem
usou o texto dos comentários de veredito, então os números são aproximados.

| Medida | Valor |
|---|---|
| Vereditos por PR (média) | 3,33 |
| REPROVA por PR (média) | 1,31 |
| PRs sem nenhum REPROVA | 118 de 272 (43%) |
| PRs com 3 ou mais REPROVA | 49 |

Das 34 PRs `fix` com 3 ou mais REPROVA, 14 são `fix(frentes)`. Nelas, o objeto revisado era
a própria ficha, não o código. Isso aponta duas causas com dono diferente:

- **Executor:** conserto entregue sem causa raiz e sem prova fresca. Ataque: as skills do
  Superpowers.
- **Chefe:** ficha com lacuna, prova-retrato ou "Pronto é" sem aceite que o cubra. Ataque:
  os portões do Spec-kit (`analyze` e `checklist`), lidos como regra, sem instalar o CLI.

## Fontes fixadas

As cópias ficam fora do repositório, em `~/Dev/Claude/.chefe-trabalho/superpowers-piloto/`.
Ambas são licença MIT.

- **Superpowers** `obra/superpowers` @ `522986dabe61efd8bee711a6ffe30df679cf6195`
  (12/12/2026). Skills usadas: `test-driven-development`, `systematic-debugging`,
  `verification-before-completion`, `receiving-code-review` e a revisão por tarefa de
  `subagent-driven-development` (`task-reviewer-prompt.md`).
- **Spec-kit** `github/spec-kit` @ `a53b04db00fa540a1d58968196b91b2ed598b676`
  (15/12/2026). Comandos lidos: `analyze`, `checklist`, `clarify` e `converge`.

## Desenho

O piloto não toca código de produto. Ele refaz trabalho que já está no `main`, como o teste
da §8 do esquema.

**Braço E: executor.**
- Seis PRs de código que tiveram de 3 a 5 REPROVA: #4996, #4992, #4949, #5063, #5192 e
  #4975.
- Cada uma é refeita duas vezes a partir do pai do PR, com a ficha como estava no primeiro
  commit do PR:
  - E0: o brief de hoje;
  - E1: o brief de hoje mais as skills do Superpowers. Antes de entregar, o executor faz a
    revisão por tarefa (spec e qualidade) num subagente.
- O revisor da `ordem` revisa a primeira entrega de cada um, uma vez só.
- Medidas:
  - REPROVA na primeira entrega;
  - achados importantes;
  - o aceite do PR original passa na entrega;
  - tempo;
  - tokens.

**Braço C: ficha.**
- As 14 fichas das PRs `fix(frentes)` com 3 ou mais REPROVA, no estado do primeiro commit.
- Uma leitura só, sem editar nada, aplica `analyze` e `checklist` adaptados à ficha:
  - cada "Pronto é" tem aceite que o cobre;
  - cada prova mede invariante, não retrato;
  - não há termo vago nem borda sem dono.
- Medida: quantos achados de REPROVA reais da PR ela teria apontado antes do código
  (cobertura), e quantos alarmes falsos.

## Regra de decisão

- **E1 entra no brief padrão** se cumprir as três condições:
  - reduzir pela metade o REPROVA na primeira entrega em relação a E0;
  - não piorar o aceite;
  - custar no máximo o dobro de tempo.
- **O portão C entra no despacho do Chefe** se apontar antes do código ao menos metade dos
  achados reais, com no máximo 1 alarme falso a cada 3 fichas.
- O que não passar sai sem cerimônia.
- O que passar entra num PR próprio, que muda o `make brief` e a §3 do esquema.

## Resultado (15/12/2026)

Os dois braços reprovaram na regra. Nada entra no brief nem no despacho, e o plugin não se
instala. Números em `docs/coordination/placar/piloto-superpowers-speckit-2026-12.json`.

**Braço E, executor com as skills do Superpowers.** Seis PRs, uma rodada por braço, mesmo
revisor cego nos dois braços de cada PR.

| | E0 (brief de hoje) | E1 (brief + skills + revisão por tarefa) |
|---|---|---|
| REPROVA na 1ª entrega | 5 de 6 | 5 de 6 |
| Achados importantes | 8 | 12 |
| Aceite original passa | 2 de 6 | 2 de 6 |
| Tempo do executor | 2153 s | 4678 s (2,17×) |

- Não corta o REPROVA pela metade e passa do dobro do tempo. Empata no aceite.
- As seis rodadas E1 fizeram a revisão por tarefa num subagente novo e corrigiram o que ela
  achou. O revisor do projeto reprovou no mesmo ritmo.
- Cerca de um terço dos achados (4 de 8 no E0, 3 de 12 no E1) caiu em arquivo que o executor
  não tocou, quase sempre a ficha que ele recebeu pronta. Skill de executor não alcança isso.

**Braço C, portão do Spec-kit na ficha.** 14 fichas, portão congelado (sha256 `a1fe46d8…`).

- Pegou 32 de 76 defeitos reais (42%); só nas fichas, 22 de 48 (46%). Com os parciais, 66%.
- 27 alarmes falsos em 14 fichas, contra o teto de 4.
- O que ele pega bem: prova que lê texto onde diz executar, ou que se certifica sozinha.
- O que ele perde: prova de retrato, número medido, forma de entrada específica, defeito no
  próprio teste.

**Limites.** Uma rodada por braço e por PR, veredito cego (não o publicado), e em 3 das 6 PRs
o aceite também falha na entrega real, porque foi escrito nas rodadas de REPROVA.

**O que se aproveita.** Os dois braços apontam o mesmo lugar: o defeito que custa rodadas
nasce na ficha, antes do executor. A pergunta "a prova lê texto onde diz executar?" é a única
peça que passou no teste; ela entra no checklist da ficha do Chefe depois do I11, quando o
esquema descongela.

## Ficou de fora

- Instalar o plugin `superpowers` e o CLI `specify`: o piloto não mostrou ganho, então não se
  instalam.
- O braço ao vivo de uma semana (#5229) cai junto: não há ganho medido para confirmar.
- A pergunta "a prova lê texto onde diz executar?" no checklist da ficha: #5230, depois do I11.
