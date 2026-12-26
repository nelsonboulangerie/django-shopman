# Esquema Chefe, Revisor e Executor

> Spec do modo de trabalho da engenharia (DEV-2026-165, 03/12/2026). Escrita para o agente
> que assume o cargo de Chefe e para os executores que implantam cada passo da §10. O dono
> não lê este arquivo: o que é dele chega no chat, pelo Chefe.
>
> Estado: **aprovado pelo dono em 03/12/2026, implantação em curso pela §10.** Cada regra vale
> a partir do passo que a implanta no `main`; o `docs/coordination/CHEFE.md` diz quais já valem.
> O que ainda não vale segue pelo `CLAUDE.md`.

## 0. O problema, medido

Medido em 03/12/2026 no `main` (`0b5828904`), janela de 30 dias:

| Medida | Valor | Como repetir |
|---|---|---|
| Commits `fix` | 990 | `git log --no-merges --since='30 days ago' --format=%s \| grep -ciE '^fix'` |
| Commits `feat` | 465 | idem com `^feat` |
| PRs mergeados | 1.008 | `git log --merges --since='30 days ago' --oneline \| grep -c 'Merge pull request'` |
| Linhas versionadas (Python, testes, telas) | cerca de 1,4 milhão | `git ls-files` + `wc -l` |
| Issues `ficou-de-fora` abertas | 345 | `gh issue list --label ficou-de-fora --state open` |
| Arquivos de memória do agente | 675 | pasta de memória do projeto |
| Fila de merge | 14 min; PR mergeia em 2,1 h (mediana) | `gh run list --event merge_group` |

Leitura: são duas correções para cada funcionalidade. A CI e a máquina não são o gargalo.
O gargalo é que se produz mais do que alguém confere, quem escreve é quem aprova, o estado
mora na cabeça de uma sessão que esquece, e cada erro vira regra em prosa em vez de trava.

O dono não pode contratar um engenheiro. O papel de dono técnico é de um agente, e ele é o
único ponto de contato do dono com o repositório.

## 1. Princípios do esquema

1. **Quem escreve não aprova.** Nenhum código entra sem veredito de quem não o escreveu.
2. **O estado mora no repositório.** Qualquer sessão assume qualquer cargo lendo dois
   arquivos. Nada essencial vive em memória de sessão.
3. **Poder é trava de máquina.** Regra que não é guarda, teste ou hook não conta como regra.
4. **Poucas frentes por arquivo, até o fim.** Trabalho aberto não divide arquivo, contado por máquina.
5. **Aceite antes do código.** A jornada vira teste vermelho antes de alguém implementar.
6. **Todo defeito nomeia a origem.** Correção cita o PR que criou o defeito. É disso que o
   placar e a escolha do revisor se alimentam.
7. **O esquema substitui, não soma.** Cada peça nova aposenta uma velha no mesmo PR (§9).
8. **O esquema é julgado pelo placar.** Se os números não melhoram, muda o esquema (§12).

## 2. Os cargos

| Cargo | Quem | Faz | Nunca faz | Trava |
|---|---|---|---|---|
| Dono | Pablo | Ordem da fila, aprova jornada, lê o placar, decide negócio | Revisar código, ler documento | nada: ele manda |
| Chefe | Opus 5.5, esforço alto, uma sessão | Fala com o dono, escreve a spec de cada frente, distribui, lê vereditos, mantém estado e placar | Editar código | hook barra edit de código na sessão do Chefe (T9) |
| Auditor | modelo diferente do Chefe, contexto zerado (Codex; DeepSeek ou Opus de reserva) | Está para o Chefe como o Revisor está para o Executor: ataca a spec de cada frente antes do executor (ambiguidade, contradição, escopo impossível, aceite que uma implementação preguiçosa passa) e confere toda mudança de spec que o Chefe faz depois de um REPROVA (§3.5) | Escrever ou corrigir a spec; decidir | agente sem `Edit`/`Write` (T4); o achado volta ao Chefe, que corrige ou descarta com motivo escrito |
| Executor | Haiku 5.5 (teste da §8, 07/12); Sonnet 5.5 um degrau acima e em tarefa de mais de 120 linhas; Opus 5.5 em área de risco; DeepSeek fora do uso corrente (§8) | Implementa UMA tarefa de UMA spec fechada | Decidir escopo, tocar fora do `pode_tocar`, mudar o teste de aceite | guarda de escopo (T3) e de aceite (T5) |
| Revisor | Preferência do dono: DeepSeek (externo); Codex em segundo; Opus 5.5 com contexto zerado de reserva quando o externo estiver fora. A preferência passa pelo teste da §8 | Tenta derrubar o diff, roda o aceite, dá veredito | Escrever a correção; revisar o que o mesmo modelo escreveu | agente sem `Edit`/`Write` (T4); externo numa cópia descartável do checkout |
| Agente fantasma | agente agendado, com um papel por volta: cliente, operador ou evento (pagamento que volta, webhook atrasado, falta de estoque) | Usa o produto como quem ele faz de conta que é e registra achados (§6) | Corrigir | só lê e registra |
| Arquiteto | Fable 5.2, por marco | Esta spec; revisão no fim do teste; desenho do repositório novo | Dia a dia | sessão só abre por marco (§11) |

Área de risco (executor Opus, e dois revisores se a §8 mostrar que se complementam):
`packages/`, dinheiro (`payman`, `cashman`, pagamento no `shop`), fiscal, `doorman`,
migração de banco.

**Assistentes de rotina** são um papel, não um cargo: agentes curtos e mecânicos que o Chefe despacha para medir, buscar ou conferir (estado da fila, preflight, `make estado`). Não decidem, não escrevem spec nem código, e o que acham volta ao Chefe como fato.

**Revisor e executor nunca são o mesmo modelo.** O mesmo vale para Auditor e Chefe. Tarefa que o DeepSeek executou é revisada
por Codex ou Opus; o princípio 1 vale por modelo, não só por sessão.

**Ponto único de contato.** O dono fala com o Chefe. Outra sessão que receba um pedido dele
nunca recusa: registra com `make intake`, responde "registrado, o Chefe ordena" e segue.
Pergunta e coisa de poucos comandos se resolvem ali mesmo.

## 3. Os contratos

### 3.1 Frente: `docs/frentes/DEV-AAAA-NNN.md`

Uma frente é um pacote de trabalho (*work package*): uma jornada entregue, que contém as tarefas que a cumprem. O arquivo `docs/frentes/DEV-*.md` é a spec da frente. A palavra "ficha" não se usa para ela: no domínio, ficha é a ficha técnica (`Recipe`) e a ficha do cliente. O ID é o do ledger (`make intake`): nada de numeração
nova. O arquivo abre com um cabeçalho JSON entre linhas `---` (JSON é YAML válido; o guarda
lê com `json` da stdlib) e segue em prosa curta.

```
---
{
  "id": "DEV-2026-170",
  "tipo": "frente",
  "estado": "ABERTA",
  "risco": false,
  "jornada_aprovada_em": "2026-12-05",
  "aceite": ["surfaces/storefront-nuxt/tests/journeys/j12-cupom.spec.ts"],
  "constituicao": ["principios-omotenashi-kaizen.md#o1-toda-recusa-diz-o-que-aconteceu-e-o-que-resolve"],
  "tarefas": [
    {"n": 1, "papel": "aceite", "modelo": "sonnet",
     "pode_tocar": ["surfaces/storefront-nuxt/tests/journeys/j12-*"]},
    {"n": 2, "papel": "execucao", "modelo": "sonnet", "teto_linhas": 600,
     "pode_tocar": ["shopman/shop/services/coupons.py", "shopman/shop/tests/test_coupons*.py"]}
  ]
}
---
## Jornada (aprovada pelo dono)
Três linhas, na língua dele, com um exemplo concreto.

## Pronto é
O teste de aceite verde na fila e a prova mostrada ao dono (qual tela, qual gesto).

## O que a base já resolve
Onde o Core ou o framework já fazem parte disto (a decisão de camada do CLAUDE.md §1.2).

## Constituição
As cláusulas e invariantes que a frente toca, em link com âncora (`[C3](../constitution.md#c3-identidade-cross-domain-usa-refs-textuais)`,
`[O1](../reference/principios-omotenashi-kaizen.md#o1-toda-recusa-diz-o-que-aconteceu-e-o-que-resolve)`), e como o aceite prova cada uma. Ex.: "O1: a recusa do cupom vencido diz o que aconteceu e o que fazer;
o aceite confere o texto e a ação". Frente que não toca nenhuma diz `nenhuma` e por quê.

## Fora desta frente
O que parece fazer parte e não faz.

## Notas por tarefa
O que o executor da tarefa n precisa saber e não descobre sozinho.
```

- `tipo`: `frente` (funcionalidade) · `reparo` (defeito) · `remocao` (só apaga código). O valor `frente` passa a `funcionalidade` no I11 (#4044).
- `estado`: `RASCUNHO` → `PRONTA` (jornada aprovada, na fila) → `ABERTA` (conta na T1)
  → `NO_AR` (mergeada e publicada, falta a prova) → `FECHADA`. Ou `CANCELADA`, com motivo.
- Só o Chefe escreve em `docs/frentes/` e muda `estado`.
- `reparo` dispensa a aprovação de jornada: o "aceite" é o teste que reproduz o defeito. Se o
  conserto muda um comportamento que testes existentes afirmam, a spec da frente lista esses testes pelo
  nome antes de o executor começar; só eles podem mudar. Teste de aceite alterado fora da lista
  é achado importante (é o que a T5 protege).
- A citação que a trava confere mora no cabeçalho, tipada: `"constituicao"` é a lista de
  `constitution.md#<âncora>` e `principios-omotenashi-kaizen.md#<âncora>` que a frente toca, ou
  `{"nenhuma": "<motivo>"}`. A seção `## Constituição` em prosa explica a quem lê como o aceite
  prova cada uma; nenhuma trava lê a prosa (trava que lê texto livre abre uma fuga por leitura:
  lição da T5 e do aceite da DEV-2026-172, 04/12).
- A seção `## Constituição` é obrigatória: cita, em link com âncora, os
  [princípios do produto](../constitution.md#0-princípios-do-produto), as
  [cláusulas pétreas](../constitution.md#2-cláusulas-pétreas) e as invariantes O1 a O6 e K1 a K6 dos
  [princípios Omotenashi e Kaizen](../reference/principios-omotenashi-kaizen.md) que a frente toca. O esquema liga a lei ao trabalho;
  nunca a muda. Mudar, resumir ou reorganizar a Constituição é [emenda](../constitution.md#7-emendas), com o sim
  do dono, em PR próprio.
- `remocao`: o diff só tem linhas removidas (e ajuste de import); o aceite é a suíte verde.
- Tarefa cabe num PR de até `teto_linhas` linhas adicionadas (padrão 600, fora arquivo
  gerado). Não cabe: a frente está grande, o Chefe a parte.

### 3.2 Tarefa, branch e PR

Uma tarefa = um executor = um branch = um PR. O corpo do PR mantém o que o `CLAUDE.md` já
exige e ganha duas linhas:

```
Compromisso: DEV-2026-170
Tarefa: 2
Origem do defeito: #3871
```

A linha `Origem do defeito:` só existe em PR de correção (T6) e não leva nada depois do valor.

### 3.3 Brief do executor: `make brief frente=DEV-2026-170 tarefa=2`

Gerado da spec, nunca escrito à mão. Imprime, nesta ordem: a jornada, o "pronto é", a
`## Constituição` (as duas perguntas dos princípios do produto e o bloco de cada cláusula ou
invariante citada na frente, copiados sem mudar uma letra; DEV-2026-172), as notas da tarefa, o
`pode_tocar`, o caminho do aceite, e o bloco fixo abaixo. Antes de ir ao executor, a spec passa
pelo Auditor (§2): ele tenta achar ambiguidade, contradição, escopo impossível ou aceite que
uma implementação preguiçosa passa, e o Chefe corrige. Em 04/12, o primeiro ataque
(DEV-2026-172) achou 19 pontos antes de uma linha de código. Substitui as
"Regras comuns" de `COORDENACAO-GO-LIVE.md` §2.

> Você implementa só esta tarefa. Toque só no que está em `pode_tocar`. O teste de aceite
> não se altera: entregar é só renomear o aceite pendente para o nome final. Travou, faltou informação ou a
> spec parece errada: pare e devolva `BLOQUEADO: <motivo em uma frase>`. Não improvise, não
> amplie o escopo, não conserte o que achou no caminho (devolva como `ACHADO: ...`).
> Termine com: o que mudou, a saída do `make check-fast`, o número do PR.

**A pergunta da prova** (#5230). Antes de despachar, o Chefe responde sobre a ficha: **a prova lê texto
(grep, leitura de arquivo) onde a ficha diz que executa, ou se certifica sozinha?** O `make brief` mostra a
pergunta e os comandos das provas, na saída de erro, fora do que vai ao executor, e não reprova por isso.
Não há recusa automática: medido em 24/12 (711 fichas, 2.632 provas), ela pegaria 1 caso e exigiria interpretar shell por regex.

### 3.4 Aceite antes do código

1. A tarefa de `papel: aceite` escreve o teste da jornada com o nome `pendente_<nome final>`
   (a frente lista o nome final), sem marca nenhuma, e o mergeia. A suíte normal não o coleta. No
   PR de aceite, o `revisor.py` roda o pendente pelo caminho explícito e exige que falhe (saída 1
   ou 2 do pytest); passar sem implementação (0) ou não coletar nada (5) é achado `importante`.
   Em TS (`.test.ts` no Vitest, `.spec.ts` no Playwright), `exclude` e `testIgnore` o tiram da suíte e `SHOPMAN_PENDENTE=1`
   o devolve; só teste do pendente que falha no relatório JSON prova, e o de Playwright roda sem pilha nem servidor.
2. Quem escreve o aceite não é quem executa a tarefa de `execucao`.
3. O PR de execução entrega o aceite com `git mv <pendente> <final>`, sem mudar um byte: a T5
   pergunta ao git (`--name-status -M100%` tem de dar `R100` desse par). O arquivo de aceite é
   congelado; a trava não lê o código do teste. Isso substitui a marca `xfail` estrita (Arquiteto,
   04/12, depois de oito rodadas de revisão em que cada leitura do código abria uma fuga nova). O
   que se perde: a falha estrita por teste, e o pendente não roda na suíte até a entrega.
4. O aceite afirma sobre código de erro, campo estruturado ou prefixo fixado na frente, nunca
   sobre a redação livre de uma mensagem. Se o aceite precisa ler uma mensagem, a frente fixa o
   contrato dela antes (caso DEV-2026-172: todo erro do guarda começa com `Constituição:`).
5. A tarefa de `papel: aceite` de frente com `risco: true` vai para o executor mais forte (Opus);
   a de execução segue no modelo da frente. O aceite é pequeno em linhas, e um aceite que aprova
   implementação errada desarma a T5 inteira (Chefe, 04/12, depois de três rodadas do aceite da
   DEV-2026-172). Vale até o placar de rodadas por tipo de tarefa e por modelo (#4000) dizer outra
   coisa.
6. O PR da tarefa de aceite cita a frente em `PRONTA` (a T2 aceita PRONTA só para tarefa de
   `papel: aceite`). A frente vai a `ABERTA` depois, por PR do Chefe, quando o pendente já está
   no `main`.

### 3.5 Veredito do Revisor

O Revisor recebe a spec da frente, o diff e um checkout de leitura. Não recebe a descrição
do PR nem a conversa do executor. Ordem dele, em resumo (o texto inteiro mora em
`.claude/agents/revisor.md`): desconfie; rode o aceite e os testes tocados você mesmo;
procure teste afrouxado para passar, escopo estourado, camada errada, resíduo de rename;
para cada achado dê `arquivo:linha` e o cenário concreto (entrada, o que sai errado); todos
os achados que confirmar, até quinze, do mais grave ao menos; sem palpite de estilo. O teto
era cinco: com mais furos que isso, cada rodada mostrava só os cinco primeiros, e o resto
aparecia em rodadas seguidas (DEV-2026-172 e I5, 04/12).

O executor roda o Revisor uma vez antes de devolver o trabalho (`revisor.py rodar
--sem-publicar`), nunca em laço "até APROVA": cada rodada de modelo é uma amostra, e repetir até
passar escolhe a amostra que aprova (04/12: a mesma árvore teve APROVA e REPROVA em ao menos três PRs;
§3.7). O primeiro passo de cada conserto é pôr no PR o teste que mostra o defeito, falhando. Essa
rodada não é publicada e não conta como reprovação. O veredito publicado vem de uma rodada que o Chefe roda (`rodar`)
sobre a árvore final; o JSON do executor nunca é publicado. O Chefe põe na spec dessa rodada
os achados importantes das rodadas anteriores, para o Revisor julgar um a um se ainda valem
(o executor não decide sozinho que um achado é improcedente).

Quem escreve a spec (o Chefe) não diz ao Revisor onde não procurar nem o que não suspeitar,
e não afirma que algo já foi provado. Prova só como comando, teste ou roteiro que o Revisor
roda e lê sozinho.
Quem encomenda não estreita a suspeita de quem revisa; a prova oferecida nunca rebaixa a
certeza do Revisor.

```json
{
  "pr": 3990, "arvore": "<git rev-parse HEAD^{tree}>", "revisor": "opus-5.5",
  "veredito": "REPROVA",
  "aceite_rodado": {"comando": "...", "resultado": "passou"},
  "achados": [
    {"arquivo": "shopman/shop/services/coupons.py", "linha": 88, "gravidade": "importante",
     "certeza": "CONFIRMADO",
     "cenario": "cupom vencido ontem às 23h59 em pedido criado 00h01 ainda aplica"}
  ]
}
```

`REPROVA` se houver achado `importante` com certeza `CONFIRMADO`. O veredito vale para a
árvore exata; commit novo exige veredito novo. `scripts/revisor.py veredito` valida o
formato, confere `arvore` contra o HEAD do PR, publica o JSON como comentário e marca o
status `revisor` no commit.

Duas reprovações publicadas na mesma tarefa: não vai uma terceira vez igual. Ou a spec está errada (o
Chefe corrige e conta em M8) ou o modelo é pouco (sobe um degrau). Segundo achado com a mesma
raiz de um anterior não volta ao executor: volta ao desenho, porque é o desenho que mente (casos
de 03/12: a T9 adivinhando o commit pelo texto do comando, #3972; a limpeza usando log antigo
como prova de que alguém leu a lista, #3987).

Spec mudada depois de um REPROVA: quem escreve a spec é quem publica o veredito, então a
mudança não se julga sozinha. A ordem da revisão seguinte leva o diff da spec e a pergunta
"esta mudança esclarece uma decisão que já estava tomada, ou apaga o achado?", que o revisor
responde como achado normal. O placar conta à parte o REPROVA resolvido por mudança de spec e o
resolvido por mudança de código; o primeiro crescendo é sinal para o I11 (caso de 04/12: #3988).

### 3.6 Estado do Chefe: `docs/coordination/CHEFE.md`

Um arquivo, um escritor (o Chefe), teto de 80 linhas (T7). Quatro seções e nada mais:

1. **Fila**: as próximas frentes `PRONTA`, na ordem que o dono deu.
2. **Abertas**: ID, uma linha, tarefa em curso, PR.
3. **Esperando o dono**: a pergunta, desde quando, o link que resolve.
4. **Passagem**: o que a próxima sessão do Chefe precisa saber e não está em outro lugar.

`make estado` imprime este arquivo mais o que se deriva por comando (frentes por estado,
PRs por tarefa, o que `make inflight` acusa). Quem assume o cargo lê esta spec e roda
`make estado`. Deve bastar; se não bastar, o defeito é do `CHEFE.md`.

### 3.7 Validar cedo (DEV-2026-185, 04/12)

Medido em 04/12: 110 vereditos em 24 PRs, 64 REPROVA, só 10 PRs sem reprovação, o #4012 com 16
rodadas, e quatro fichas com afirmação falsa ou escopo sem o registro acoplado, todas achadas no
preflight ou na revisão. A raiz é uma só: o esquema validava tarde e por amostra, em vez de fechar o
contrato e prová-lo executável antes do código. O revisor achava caso novo a cada rodada porque o
contrato deixava o domínio aberto e o mandato dele não tinha fronteira: ele fazia o desenho da spec em
parcelas, pago com preflight.

As quatro peças, cada uma travada pela tarefa da DEV-2026-185 que a implanta:

1. **Contrato e provas na ficha.** A seção `## Contrato` fecha o domínio de entrada, os limites e as
   invariantes; toda afirmação de fato da ficha é uma prova que roda (`"provas"` no cabeçalho). O
   ataque do Auditor (§3.3) passa a ser o veredito do revisor no PR que leva a ficha a `PRONTA`, na
   árvore exata (T4, sem isenção para esse PR): a máquina roda as provas no sandbox e o modelo ataca o
   contrato. Spec mudada depois é árvore nova e veredito novo.
2. **Achado com teste.** Achado `importante` só reprova se a máquina rodou o teste dele no sandbox e
   viu o defeito. O que o contrato não decide é `lacuna`: não reprova, volta ao Chefe uma vez e, se
   muda o contrato, a ficha muda pelo item 1. Um veredito publicado por árvore. O `defeito` importante que a máquina
   não mediu não reprova e também não aprova (Chefe, 25/12: no #5950 dois saíram `nao_medido` por ambiente, o PR ficou
   verde e os dois eram defeito): o status `revisor` fica `pending` até `revisor.py medir --pr N` rodar o teste do
   próprio achado na árvore do head e publicar comando, saída e resultado (mostra o defeito: failure; não mostra:
   success; não rodou: segue pendente e chama o Chefe). Lacuna e achado menor não mudam. Na auditoria de ficha,
   a lacuna importante reprova nas duas primeiras rodadas do PR; da terceira em diante fica só no veredito
   publicado (`TETO_LACUNA_AUDITORIA`), e só o `defeito` medido reprova.
3. **Brief que recusa.** O brief entrega o contrato ao executor e recusa tarefa fora do estado ou com
   dependência (`"depende_de"`) fora do `main`. O Chefe despacha só pelo brief.
4. **Escopo e fila que olham o lugar certo.** Registro que um portão confere (manifesto do
   orquestrador, pesos de shard) entra no escopo sozinho e roda no `make check-fast`; o `make ready`
   busca o `main` antes de conferir o ledger.

Até cada peça entrar, o Chefe a aplica à mão (`CHEFE.md`, Passagem).

### 3.8 Trilho rápido pré-go-live (DEV-2026-308, 10/12)

Medido em 10/12 no `main` (as 15 últimas frentes FECHADA, DEV-2026-279 a 302): da ficha PRONTA no `main` à
FECHADA, mediana de 4,3 h (média 5,3 h); 5 PRs por frente na mediana (de 3 a 9): ficha, aceite pendente, ficha
ABERTA, código, fechamento. A DEV-2026-305 (uma linha de docstring) passou por 8 rodadas de revisor e travou numa
contradição entre T3/T5/T6 e `aceite_alteravel` (#4824). O dono aprovou a opção A: um PR por conserto até o go-live.

Vale enquanto a tag `go-live-v1` não existe (`check_frentes.trilho_rapido_vigente`, a mesma regra do ADR-015). Com a
tag, toda trava abaixo volta ao rito estrito sozinha, sem PR. Ficha sem o campo `trilho` segue o rito de sempre.

1. **Um PR por conserto.** A ficha leva `"trilho": "rapido"`, `tipo: reparo`, uma tarefa só (`papel: execucao`) e
   `aceite` dentro do `pode_tocar`: `test_*.py` (pytest) ou `surfaces/<app>/…/*.test.ts` (vitest da superfície). Ela entra no próprio PR do código e do aceite, já
   `FECHADA`, e o compromisso dela entra `FEITO`, com a prova. A T2 aceita a ficha no diff só se é a de trilho
   rápido que o PR cita; a ficha e o arquivo do ledger dela contam no escopo da T3; a T6 continua.
2. **Prova vermelho-verde na CI do PR** (`scripts/prova_vermelho_verde.py`, Quality do `runtime-gate.yml`): cada
   aceite passa no merge do PR e falha no `main` de antes, com só o aceite trazido do PR. Só a falha por
   `AssertionError` prova (no vitest, o `expect` que falha); erro de coleta, de import ou de fixture não conta. Substitui o PR do `pendente_` e a
   regra "quem escreve o aceite não conserta". Mudança sem comportamento (docstring, texto) se prova por um teste
   que lê o arquivo (precedente: o aceite por `ast` da DEV-2026-305).
3. **Sem preflight duplicado.** O `make ready` do PR de trilho rápido não pede preflight: a fila roda a bateria
   pesada na árvore exata que pousa. O veredito APROVA (T4) continua obrigatório.
4. **Revisor convergente** (`revisor.py`, `rodada_convergente` e `convergir`). A rodada 1 revisa tudo. Da segunda
   em diante o revisor recebe os achados do último veredito publicado e o interdiff desde aquela árvore, e só
   (a) confere cada achado anterior (o que ainda vale volta marcado `[anterior N]`, seguido pelos blocos do
   interdiff) e (b) procura defeito nas linhas que mudaram. Achado importante fora disso a
   máquina rebaixa a `menor`: vira comentário no PR, não bloqueia e não vira issue. O escopo encolhe a cada
   rodada, então converge sem teto de rodadas. Continua valendo que só bloqueia o defeito que a máquina reproduz
   (§3.7). Issue nova só para o que está provadamente fora do escopo do PR. Vale também no rito.
5. **Fecha no merge.** Não há PR de fechamento: a ficha já entra FECHADA e o compromisso FEITO; o PR abandonado não
   deixa nada aberto no `main`. A T1 não conta o trilho rápido em voo (a ficha não fica ABERTA): o conflito de
   arquivo aparece no git e na fila.
6. **Fila em lote.** Medido em 10/12 (`gh api repos/<repo>/rules/branches/main`): `grouping_strategy` ALLGREEN,
   `max_entries_to_merge` 10, `max_entries_to_build` 2, `min_entries_to_merge` 1. O agrupamento já é de até 10 por
   merge; nada mudou. Subir `max_entries_to_build` dobra o runner da fila: é decisão de custo do dono.

## 4. O ciclo de uma frente

1. **Pedido.** O dono fala. O Chefe roda `make intake` e responde em uma linha.
2. **Jornada.** O Chefe escreve as três linhas com exemplo e pede o sim do dono. Estado
   `RASCUNHO`.
3. **Spec.** O Chefe lê o código que a frente toca, preenche o arquivo e as tarefas. Em
   `tipo: frente`, o Revisor lê a spec antes de abrir (o aceite prova a jornada? o
   `pode_tocar` é plausível?). Estado `PRONTA`.
4. **Aceite** (tarefa 1), mergeado como pendente, sem marca (§3.4), com a frente ainda `PRONTA`.
5. **Abre** quando não divide arquivo com outra `ABERTA` (T1) e o pendente já está no `main` (T5). Estado `ABERTA`.
6. **Execução** (tarefas seguintes), cada uma com `make brief`, em worktree própria.
7. **Revisão.** Veredito por PR. Reprovou: volta ao mesmo executor com os achados.
8. **Fila de merge**, pelo `make ready`, que passa a exigir o veredito (T4).
9. **No ar.** O Chefe confere no alpha e mostra a prova ao dono. Estado `NO_AR`, depois
   `FECHADA` com a prova no ledger.

## 5. As travas

Cada trava é um guarda com teste próprio, entra pelo passo da §10 indicado e roda no PR e
na fila. Enquanto o passo não entrou, a trava não existe.

| # | Regra | Trava | Passo |
|---|---|---|---|
| T1 | Frentes ABERTA não dividem arquivo (`pode_tocar` sem sobreposição) | `scripts/check_frentes.py` compara o `pode_tocar` das `estado: ABERTA` em `docs/frentes/` | I2 |
| T2 | PR de código cita frente `ABERTA` e tarefa existente | estende o gate de `Compromisso:` (`check_commitments.py --pr-body`) | I2 |
| T3 | O diff cabe no `pode_tocar` e no `teto_linhas` da tarefa | `scripts/check_frentes.py --escopo` | I3 |
| T4 | Sem veredito `APROVA` da árvore exata não enfileira nem mergeia | `make ready` + `queue-guard.yml` leem o status `revisor` | I4 |
| T5 | Frente só abre com o aceite pendente no `main`; execução só renomeia o pendente para o nome final (`R100`) | `check_frentes.py --aceite` | I5 |
| T6 | PR de correção declara `Origem do defeito:` (`#N`, `anterior ao esquema` ou `externo`) | gate de corpo do PR | I6 |
| T7 | `CHEFE.md` com até 80 linhas e só as quatro seções | `check_frentes.py --estado` | I2 |
| T8 | `CLAUDE.md` não cresce: teto no número de linhas de hoje (235), só desce | guarda de teto | I2 |
| T9 | Sessão do Chefe não edita código | o `layer_decision_guard.py` passa a ler o papel da sessão | I4 |

Fora das travas T2 a T4, declarado no guarda e em nenhum outro lugar: PR só de `docs/` do
Chefe, Dependabot, e os PRs da própria implantação criados antes de 05/12 (`IMPLANTACAO_ATE`).
A abertura da T5 não tem isenção: o PR só de docs que passa uma frente a `ABERTA` é justamente o
que ela confere (I5b, #4049).

## 6. Agente fantasma

Já existe `journeys-nightly.yml`: as jornadas roteirizadas da cliente na loja, contra uma
pilha com seed, toda madrugada. O fantasma estende isso, não duplica:

- **Fase 1, sem tocar no alpha.** Na mesma pilha da madrugada: (a) jornadas roteirizadas
  do operador que faltam (PDV, Cozinha, Gestor, Produção), uma por frente fechada; (b) uma
  volta exploratória de um agente com navegador, com um roteiro de papéis ("cliente com
  pressa no celular", "caixa abrindo o dia") e a ordem de achar o que confunde ou quebra.
- **Fase 2, no alpha**, só com a palavra do dono (decisão D2): escreve pedido de teste e
  fala com a Concierge, que hoje só responde a ele.
- Todo achado vira `make intake tipo=achado` com o passo a passo e a captura. O Chefe
  transforma em `reparo` ou descarta com motivo.
- Todo fantasma roda autônomo: comandos pré-liberados um a um, nenhum pedido de aprovação, modelo
  Opus explícito (regra em `scripts/fantasma/README.md`, dono, 05/12).

## 7. O placar

`make placar` (script `scripts/placar.py`, só leitura, `git` e `gh`) imprime uma tela e
grava `docs/coordination/placar/AAAA-Wnn.json`. Semana fecha na segunda.

| # | Medida | Definição | Hoje | Meta |
|---|---|---|---|---|
| M1 | Correções por funcionalidade | PRs mergeados na semana com título `fix` ÷ com título `feat` | 2,1 (por commit, 30 dias) | 1,0 em 2 semanas; 0,5 em 6 |
| M2 | Defeito escapado | reparos cuja `Origem do defeito` é PR aprovado sob o esquema, por revisor | sem dado | cai toda semana |
| M3 | Quem achou primeiro | achados da semana por fonte: dono, fantasma, revisor, CI | sem dado | dono = 0 |
| M4 | Frentes fechadas | `FECHADA` na semana, com prova; e dias da `PRONTA` à prova (mediana) | sem dado | sobe, depois estabiliza |
| M5 | Abertas agora | abertas por tipo e sobreposições | — | 0 |
| M6 | Reprovações por tarefa | vereditos `REPROVA` ÷ tarefas | sem dado | abaixo de 0,5 |
| M7 | Tamanho | linhas versionadas, linhas do `CLAUDE.md`, arquivos de memória | 1,4 mi · 235 · 675 | só desce |
| M8 | Spec corrigida depois de aberta | frentes cuja spec mudou após `ABERTA` | sem dado | abaixo de 1 em 5 |

As metas são alvos, não medidas. O número de PRs por dia vai cair (hoje cerca de 34), e
isso é o esperado: a medida de entrega passa a ser M4, não volume.

**Prazo.** Depois de três frentes `FECHADA`, o Chefe dá prazo pela mediana de M4 vezes a
posição na fila, sempre como faixa. Antes disso, não promete data.

## 8. Revisor e executor escolhidos por prova

Antes de fixar o revisor, o Chefe roda este teste e grava o resultado em
`docs/coordination/placar/revisores-2026-12.json`.

- **Amostra.** 20 PRs dos últimos 30 dias que entraram com defeito (para cada PR `fix`
  recente, achar pelo `git blame` das linhas corrigidas o PR que as introduziu) e 10 PRs
  de controle sem correção posterior. Sem os 10, um revisor que reprova tudo ganharia.
- **Candidatos, na ordem de preferência do dono (03/12):** DeepSeek, Codex, Opus 5.5 com
  contexto zerado. O repositório é público, então mandar diff para fora não é questão de
  sigilo; o cuidado é nunca mandar segredo nem dado de cliente. Os dois externos rodam
  nesta máquina, com os logins do dono, sem tela (conferido em 03/12, nenhum testado ainda):
  DeepSeek por `dsh --profile headless --permission-mode read-only --approval-policy never
  --json "<tarefa>"` (o diretório de trabalho é a raiz do workspace); Codex por `codex exec
  -s read-only --ephemeral -C <cópia> --output-schema <esquema> -o <saída> "<tarefa>"`.
  `scripts/revisor.py` (I4) escolhe um por uma única configuração (`deepseek`, `codex` ou
  `opus`), roda sempre numa cópia descartável do checkout do PR, exige o JSON da §3.5 e o
  valida antes de publicar. Candidato que falhar no acesso sai do teste.
- **Às cegas.** Cada um recebe o diff, o checkout daquele commit e o mesmo texto da §3.5,
  sem saber qual PR é controle.
- **Nota.** Achou o defeito que a correção real consertou? Reprovou controle? Custo e
  tempo por PR.
- **Regra de escolha.** Passa o corte quem reprova no máximo 2 dos 10 controles **só por alarme
  falso** (controle reprovado com achado que o código confirma conta como defeito achado, não
  como alarme; mudou em 03/12 porque os controles não eram limpos). Entre os
  que passam, vale a preferência do dono; se um candidato de preferência menor acertar mais
  defeitos, o Chefe leva os números ao dono e ele decide. Preferência não dispensa prova:
  quem não passa o corte não revisa. A reserva é o segundo colocado que passou o corte. Se dois acertam defeitos diferentes, os dois revisam área de risco.
- **Resultado (03/12, `docs/coordination/placar/revisores-2026-12.json`).** Defeito conhecido
  apontado: DeepSeek 7 de 20, Codex 4, Opus 2; os três com zero alarme falso (todo controle
  reprovado tinha defeito real, confirmado no código por um juiz só: provisório até o reparo
  de cada um ter o teste que falha no `main`; o que ninguém conseguir provar vira alarme falso). Revisor: DeepSeek; reserva: Codex, depois
  Opus, na `ordem` de `scripts/revisor.json`, cada um no modelo medido de `modelos` (decisão do dono em 04/12: quem cai
  passa ao próximo sem travar o fluxo); os três fora, o Chefe revisa interinamente com o agente revisor e publica pelo
  `veredito`. **O melhor revisor aponta 35% dos defeitos conhecidos:** aprovado pelo
  revisor não é "sem defeito". As paredes principais são o aceite escrito antes (T5), o escopo
  (T3) e o fantasma (§6); o revisor é mais uma.
- **Rodada de 07/12 (I7; mesmo placar, `rodada_2026_12_07`).** A mesma amostra pela entrada de hoje do
  `revisor.py`. DeepSeek aponta 5 de 20, sem alarme, mas não respondeu em 4 dos 30 (limite de 1800 s, mediana de
  1058 s; nesses o PR passa ao Codex). Codex aponta 2 de 20, com 1 alarme falso. Opus aponta 3 de 20, sem alarme,
  mas só responde com `USER` no ambiente e o CLI do app (DEV-2026-257). Os três passam o corte. Decisão, sem
  mudança na `ordem`: revisor DeepSeek; reserva Codex, depois Opus. O Opus apontou um a mais que o Codex, mas no
  que reprova (importante confirmado) empatam em 2, e somadas as duas rodadas o Codex tem 6 e o Opus 5: vale a
  preferência do dono.
- **Canário, toda semana.** O Chefe passa ao revisor em uso um diff sorteado entre os defeitos
  que ESSE revisor já pegou no teste (o DeepSeek pegou 7 em 03/12 e 5 em 07/12), pela mesma entrada de um PR real. Aprovou um defeito conhecido: alarme no placar e reteste.

Executor, mesmo método: seis tarefas já resolvidas no `main`, refeitas com spec fechada em
Sonnet 5.5, Haiku 5.5 e DeepSeek (decisão do dono em 03/12: barato e, a conferir, razoável
nisso). Mede-se o mesmo nos três: passou no aceite de primeira, estourou escopo, custo.
Executor externo não obedece aos hooks do Claude Code; o que o segura são as travas que
rodam no PR e na fila (T3, T4, T5). Por isso o DeepSeek pode entrar no teste a qualquer
momento, mas só vira executor de uso corrente depois do I5. O que ele escrever é revisado
por Codex ou Opus, nunca por ele.

- **Resultado do executor (07/12, `docs/coordination/placar/executores-2026-12.json`).** Os três passaram no aceite
  de primeira nas seis tarefas, sem estourar escopo nem teto. Custo por tarefa: Sonnet US$ 0,17, Haiku US$ 0,024,
  DeepSeek cerca de US$ 0,01. Um juiz às cegas deu 10 de 12 ao Sonnet e ao Haiku, 8 ao DeepSeek, que também
  estourou o tempo numa tarefa. Executor: Haiku 5.5, porque empata com o Sonnet em tudo e custa um sétimo; a
  amostra é de tarefas até 120 linhas, então acima disso, ou depois de duas reprovações (§3.5), sobe ao Sonnet.
  O DeepSeek não vira executor de uso corrente. A definição do agente muda pela DEV-2026-257.

## 9. O que este esquema aposenta

Cada linha sai no mesmo PR que põe a substituta. Nada convive.

| Sai | Entra | Passo |
|---|---|---|
| `COORDENACAO-GO-LIVE.md` §1 a §5 (papel, regras comuns, estado) | esta spec, `make brief`, `CHEFE.md` | I2, I3 |
| `docs/coordination/BOARD.md` e `make coordination` | `docs/frentes/` e `make estado` | I2 |
| Entradas novas em `ROUNDS/` e `ORDERS/` | a própria frente e o ledger | I2 |
| Memórias de passagem da coordenação | `CHEFE.md` §Passagem | I2 |
| "Uma frente = um branch = um PR" no `CLAUDE.md` | "uma tarefa = um branch = um PR" | I2 |
| Cargo "Coordenadora" | cargo "Chefe" | I2 |
| Regra em prosa que tem trava | só a trava (I10) | I10 |

Fica como está, porque funciona: ledger de compromissos e `make intake`, `make ready` e o
preflight, fila de merge, decisão de camada, `## Ficou de fora`, `make inflight`.

## 10. Implantação

O Chefe distribui cada passo como tarefa fechada. Os passos I1 a I5 ainda não têm as
travas: valem as regras do `CLAUDE.md` de hoje, com revisão feita por um agente `revisor`
chamado à mão a partir do I4. Cada passo é um PR, com `Compromisso: DEV-2026-165`.

| Passo | Entrega | Prova de pronto | Modelo |
|---|---|---|---|
| I0 | O Chefe assume: lê esta spec, confere as quatro dúvidas de harness abaixo, leva D1 ao dono, deixa os PRs abertos de hoje terminarem pela regra antiga e não abre frente nova de funcionalidade | resposta do dono a D1; lista dos PRs em voo | Chefe |
| I1 | `scripts/placar.py`, `make placar`, primeira linha de base gravada | `make placar` imprime M1, M4, M5, M7 do `main` de hoje; teste do script | Sonnet |
| I2 | `docs/frentes/` com o formato da §3.1, `check_frentes.py` (T1, T2, T7, T8), `CHEFE.md`, `make estado`; aposenta o que a §9 marca I2; `CLAUDE.md` troca as linhas correspondentes sem crescer | guarda reprova duas frentes abertas que dividem arquivo e um PR sem tarefa (teste); `make docs-governance` verde | Opus |
| I3 | Guarda de escopo (T3) e `make brief` | teste: diff fora do `pode_tocar` reprova; brief de uma frente de exemplo sai inteiro | Sonnet |
| I4 | `.claude/agents/revisor.md` (sem `Edit`/`Write`), `executor.md`, skill `/chefe`, `scripts/revisor.py`, trava no `make ready` e no `queue-guard.yml` (T4), papel da sessão no hook (T9); `.gitignore` passa a versionar `.claude/agents/` e `.claude/skills/` | `make ready` recusa PR sem veredito da árvore; sessão do Chefe barrada ao editar `.py` | Opus |
| I5 | Aceite pendente por nome e T5 | teste: execução que altera o corpo do aceite reprova | Sonnet |
| I6 | `Origem do defeito:` no gate de corpo do PR (T6); M2 no placar | PR `fix` sem a linha reprova | Sonnet |
| I7 | Teste de revisores e executores (§8), decisão gravada | arquivo de resultado; revisor e executor fixados nas definições de agente | Chefe + candidatos |
| I8 | Agente fantasma fase 1 (§6) | uma madrugada rodada; achados no ledger | Sonnet |
| I9 | Encolher: leitura módulo a módulo, uma frente `remocao` por módulo | M7 desce; suíte verde | Sonnet, Opus em área de risco |
| I10 | Triagem das 675 memórias e das regras em prosa: cada uma vira trava, linha de referência ou some | contagem antes e depois em M7 | Chefe distribui |
| I11 | Fim das duas semanas: placar ao dono e revisão do Arquiteto (§12) | decisão: mantém, ajusta ou desmonta | Arquiteto |

Ordem: I1 primeiro (a linha de base vem antes de qualquer mudança); I2 a I6 em série,
porque tocam os mesmos guardas; I7 e I8 em paralelo com I5 e I6; I9 e I10 só depois de I4.

**Quatro dúvidas de harness que o I0 resolve antes do I4** (pergunte ao agente
`claude-code-guide`; não construa em cima de suposição):

1. O cabeçalho de `.claude/agents/*.md` aceita `model`, `tools` e esforço?
2. O hook `PreToolUse` recebe algo que distingue subagente de sessão principal?
3. Skill de projeto em `.claude/skills/<nome>/SKILL.md` vira `/nome` no app?
4. O Claude Approvals (`.claude/approvals.yml`, skill `claude-approvals`) serve de revisor
   na nuvem, independente de sessão? Se servir, é o caminho da decisão D3.

Respostas (I0, 03/12, `claude-code-guide` sobre a documentação oficial em
`code.claude.com/docs/en/`; o que diz "conferir" se prova no I4 antes de construir em cima):

1. **Sim.** `sub-agents.md`: `model` (`sonnet`, `opus`, `haiku`, `fable`, ID completo ou
   `inherit`), `tools` (lista do que pode) e `disallowedTools` (lista do que não pode),
   `effort` (`low` a `max`), `isolation: worktree`, `permissionMode` e `hooks` próprios. O
   `revisor.md` usa `disallowedTools: Edit, Write, NotebookEdit`.
2. **Sim, com uma conferência.** `hooks.md`: em chamada feita por subagente, a entrada do
   `PreToolUse` traz `agent_id` e `agent_type`. A doc não diz com todas as letras que a
   sessão principal chega sem `agent_id`, e `agent_type` aparece também na sessão aberta com
   `--agent`. T9: hook do projeto em `Edit|Write` que barra quando falta `agent_id`; o I4
   começa gravando a entrada real das duas pontas antes de escrever a trava.
3. **Sim no CLI; conferir no app.** `skills.md`: a pasta vira `/<nome>`; nenhum campo é
   obrigatório (`description` é o recomendado); há `allowed-tools`, `model`, `effort`,
   `disable-model-invocation`. A doc não fala da aba Code do app: o I4 prova lá.
4. **Serve, com custo e plano.** `approvals*.md`: é um check do GitHub pelo app Claude, roda
   sem sessão e pode virar check obrigatório. Quem revisa é o classificador
   `claude/code_review` (o Code Review), cobrado por tokens em créditos de uso, com teto por
   serviço na organização. Exige plano Team ou Enterprise da Anthropic na organização. É a
   opção de nuvem da D3, a comparar com o resultado da §8.

Executor é subagente em worktree isolada por padrão (o resultado volta ao Chefe no mesmo
turno e o dono vê uma sessão só). Vira sessão própria quando o dono quiser acompanhar.

## 11. O que é do dono

O Chefe leva uma de cada vez, com assunto, contexto, opções, exemplo e recomendação.

| # | Decisão | Recomendação |
|---|---|---|
| D1 | Duas semanas sem funcionalidade nova: só consertar, encolher e implantar o esquema | **decidida: sim, em 03/12 (DEV-2026-166), até o I11.** Pedido de funcionalidade nesse prazo se registra com `make intake` e espera; defeito se conserta |
| D2 | Agente fantasma escrever pedido de teste e falar com a Concierge no alpha | depois da fase 1 |
| D3 | Revisor rodando na nuvem, com chave de API e custo por PR | decidir com o resultado da §8 |

O que o dono recebe: o pedido de sim para cada jornada (três linhas), a prova de cada
frente fechada (tela ou vídeo), o placar da semana em uma tela, e as decisões acima.
Nunca: lista de PRs, jargão, documento para ler.

O Arquiteto volta em três marcos: I11, o desenho do repositório novo (quando houver nome)
e decisão de arquitetura que o Chefe escalar.

## 12. Como isto falha, e o que acontece

| Falha | Sinal | Resposta |
|---|---|---|
| O Chefe compacta e perde o fio | `make estado` não basta para retomar | o defeito é do `CHEFE.md`; corrige-se o arquivo |
| O Chefe começa a codar | T9 dispara | delega; se a tarefa é pequena demais para delegar, é `reparo` |
| O revisor carimba | M2 sobe; canário aprovado | reteste da §8, troca de revisor |
| O revisor barra tudo | M6 acima de 1 | conferir com os controles da §8 |
| Executor sai do escopo | T3 dispara | a spec estava incompleta: conta em M8 |
| Spec pesada demais para coisa pequena | reparos demorando mais que antes | `reparo` não pede jornada; se ainda pesar, o Chefe leva ao Arquiteto |
| O dono abre frente por fora | PR sem frente (T2) | a sessão registra e passa ao Chefe; o Chefe ordena |
| O esquema vira burocracia | M4 não sobe e M1 não cai em duas semanas | I11: o Arquiteto corta peça, não acrescenta |

Critério do I11: M1 em 1,5 ou menos e ao menos três frentes `FECHADA` com prova mantêm o
esquema. Fora disso, ele é revisto antes de continuar.
