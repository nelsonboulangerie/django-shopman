# Resposta com prova: plano de partes, lastro, moldes e verificação

> **Estado:** vigente
> **Dono:** F6

Responde: como uma resposta é planejada em partes, com que lastro cada afirmação sai, em que
moldes, e como a saída é verificada. A fonte é o código: `conversational_commerce/reply/`.
A forma do registro (`ReplyPlan`) é do `01-contracts.md`.

Derivado de: v2 4.6 e o plano do framework, seção 3.6.

## 1. Lastro por afirmação

Toda resposta é um plano de partes; toda parte tem afirmações; toda afirmação tem um lastro,
que aponta uma chave da `Evidence`:

| Lastro | Aponta | Vale quando |
|---|---|---|
| `fact` | um fato do snapshot ou de uma porta | `Known` e dentro da validade (`Unknown` ou vencido não sustenta nada, N02) |
| `receipt` | um recibo do executor | existe; para afirmar um efeito, só `success` (seção 4) |
| `commitment` | um compromisso registrado | existe (promessa com dono e prazo) |
| `policy` | uma linha do perfil ou regra da casa | existe |
| `courtesy` | nada | saudação, agradecimento |
| `reading` | a leitura que o agente repete (`Evidence.readings`) | "é isso?" do verificador em dúvida (`ask_clarification.confirm_reading`, ADR-051): o que o CLIENTE disse, nunca afirmação da casa |

A `Evidence` também diz o **tipo** de cada lastro: `fact:<faceta>` (por exemplo
`fact:factual` e `fact:promisable`, as leituras da promessa do F3), `receipt:<status>` e
`commitment:<promise|case>`. Cada espaço do molde diz que tipos aceita.

## 2. Moldes (`templates.py`)

O molde é a frase da casa preenchida pelo código: prova por construção. Ele é a base sempre
gerada; redação por modelo não entra neste plano (corte). Regras do molde, conferidas quando
ele é criado:

- os espaços `{nome}` do texto são exatamente os declarados, e cada espaço aceita ao menos um
  tipo de lastro;
- **o texto fixo não tem dígito.** Preço, quantidade, horário, prazo e total só entram por
  espaço, vindos de lastro (N03);
- o valor de cada espaço é **bloco travado**: o reparo da verificação nunca o altera.

O pacote traz só moldes genéricos mínimos (`GENERIC_TEMPLATES`), para os testes e como
exemplo da forma. A voz e a língua da casa são do perfil e do adaptador. A formatação também
(dinheiro, data e quantidade, por `formatters`); a padrão é neutra (`engine/format.py`:
dinheiro, `done` para o estado do recibo, `items`, `fulfillment` e `conditions` dos termos).

Moldes de efeito com mais de um lastro: `change_cart.done` afirma o efeito pelo recibo (`{done}`,
o estado do recibo de sucesso) e mostra o carrinho pelos termos novos (`{items}`, `{total}`);
`commit_order.done` diz o pedido pelo recibo (`{order}` e `{track}`, que a casa formata como o
caminho dela para acompanhar) e o total pelo pedido lido depois do efeito (`{total}`);
`present_terms.confirm` mostra `{items}`, `{total}`, `{fulfillment}` e `{conditions}` do mesmo
fato dos termos. Com uma condição obrigatória ausente (`requirements.<carrinho>`, spec 03), a parte do
`present_terms` pergunta por ela: `present_terms.needs_<código>` (`needs_payment_method`, com as
opções do canal num espaço de LISTA lastreado no fato; `needs_delivery_address` e
`needs_delivery_complement`, sem espaço; `needs_delivery_address_details`, com a lista do que falta) ou
o genérico `present_terms.needs` (`{missing}`); os termos não se apresentam, e nenhuma pergunta de
confirmação nasce.

**Formatador de referência.** Há valor que o lastro carrega só como referência opaca, porque o texto é
pessoal (o endereço da entrega: o recibo traz `address_ref`). Quem o diz em texto é um formatador da casa
que resolve a referência, e ele segue quatro regras:
- recebe só a referência do lastro, nunca texto vindo do modelo;
- resolve só o que é do próprio sujeito da conversa;
- o texto existe só no envio (o `ReplyPlan` grava espaços e referências, e o corpo vive só durante o
  envio, em `bodies`);
- quando não resolve, levanta `UnresolvedReference`: o espaço fica vazio, a verificação acha
  `reference_unresolved` e SEGURA a mensagem. Nunca sai frase sem o valor, nem o valor de outro sujeito. O molde da casa mantém esses espaços, como todos.

O adaptador entrega os moldes dele ao `Engine` em `house_templates`, pelo `template_id`. Cada molde
da casa troca a frase de um molde do pacote e mantém o movimento e os espaços (nome, lastro aceito
e faceta), porque é isso que a parte montada pelo movimento preenche. Um molde sem par no pacote,
ou com outro movimento ou outros espaços, reprova na criação do `Engine`. O que a casa não trocar
segue com o do pacote.

Um espaço é preenchido só quando o lastro vale **e** é de um tipo que o espaço aceita. Se não,
o espaço fica vazio e a verificação segura a mensagem. Espaço sem lastro informado é erro de
programação, nunca texto vazio que passa.

Cada parte composta registra o molde que a compôs (`RenderedPart.template_id`, e a lista em
`Composed.template_ids`). É só registro: não muda texto, lastro nem verificação. Serve ao
adaptador que decide ou mede por molde (por exemplo, ligar o motor só onde a casa tem a frase
dela).

## 3. Compor (`compose.py`)

`compose(specs, templates, evidence, rules, formatters, decision_id, record) -> Composed(plan,
verification, text)`. Cada `PartSpec(move, template_id, bindings)` diz o movimento, o molde e,
para cada espaço, o lastro (`backing`, `ref`). O molde tem de ser do mesmo movimento da
parte. O resultado é um `ReplyPlan` com:

- as partes e as afirmações;
- os blocos travados (`part<i>.<espaço>`);
- a verificação gravada;
- o texto, que é `None` quando a verificação segurou a mensagem.

A parte com `separate=True` vai em mensagem própria, depois da principal (`Composed.follow_ups`, na ordem): é o
texto que o cliente copia (o código Pix, OC-05), que não se mistura à frase porque a conversa não tem botão de
copiar. Ela é verificada com as outras, no mesmo plano; segura uma, seguram todas. O motor envia cada uma com a
chave `send:<decisão>:<n>`, depois da principal; a primeira falha para as seguintes e fica registrada
(`send_failed:follow_up:<código>`).

## 4. Verificação de saída (`verify.py`)

`verify(partes, evidência, regras) -> pass | repair | hold`. Vale para **toda** mensagem,
inclusive a de molde e a redigida com marcadores (um `RenderedPart` montado por qualquer
caminho). *Repara* troca o trecho proibido e segue; *segura* não envia e leva o caso a uma
pessoa; tudo vira achado no `ReplyPlan`.

Regras genéricas do pacote, estruturais e sem língua nenhuma:

| Achado | Quando | Ação |
|---|---|---|
| `claim_without_backing`, `fact_not_in_evidence`, `receipt_not_in_evidence`, `commitment_not_in_evidence`, `policy_not_in_evidence` | o lastro apontado não está na evidência | segura (N01) |
| `fact_unknown`, `fact_expired` | o fato não vale | segura (N02) |
| `backing_kind_not_accepted` | o lastro existe, mas não é do tipo que o espaço aceita (o que se pode prometer não é unidade em mãos) | segura (K27) |
| `number_without_fact` | dígito no texto livre, fora de um bloco travado | segura (N03, K23) |
| `template_not_in_voice` | com `voice` (o `Engine` com `house_voice_only`), a parte é de molde que a casa não assina: o texto neutro do pacote | segura |
| `action_without_receipt` | parte de movimento que muda o negócio (`change_cart`, `set_fulfillment`, `commit_order`, `cancel_order`, `amend_order`, `grant_discount`) sem afirmação lastreada em recibo de **sucesso** | segura (K24) |

**A voz da casa.** A casa que fala com moldes próprios liga `house_voice_only`: o `compose` passa a
conferir cada parte contra os moldes da casa, e a parte que cairia no molde do pacote segura
(`template_not_in_voice`). Vale onde a sombra não vê: a resposta depois do efeito (os termos de novo,
a recusa no ponto de efeito, o pendente). Uma casa com voz própria nunca fala com a voz do pacote.

Efeito pendente não é efeito. A resposta a um recibo `pending` é uma parte `wait`, com o
prazo do compromisso de reconciliação, nunca a confirmação do pedido.

**Regras da casa** entram como dado: `PhraseRule(code, pattern, action, replacement?,
unless_backing?)`, por exemplo "ação afirmada no texto sem recibo de sucesso" com as palavras
da casa. Elas olham só o texto livre e não valem quando a parte tem o lastro de
`unless_backing`. O reparo não pode introduzir número. O pacote traz o mecanismo, nunca as
palavras de uma casa.

O verificador também erra e também é avaliado (v2 4.6). O que não pode errar (preço, total,
estado, efeito) não depende dele, porque nunca veio de texto livre: vem do lastro, por espaço.

## 4.1 Conferência antes do envio (`conference.py`)

`confer(...) -> Conference(send | fallback)` junta três perguntas antes de a resposta sair:
**aceitável** (a verificação de saída não segurou), **correta** (molde sobre lastro é correto
por construção; texto redigido não é, enquanto ninguém o conferir) e **útil** (cumpre o
contrato estrutural da resposta, abaixo).

**Útil não exige próximo passo** (cláusulas pétreas do dono, 30/11/2026): "Indisponível."
sozinho é resposta completa, e a oferta não pedida é defeito. O contrato
(`contract.check_reply(necessidades, partes, recommend_eligible=...) -> ReplyContract`) é
função pura sobre a estrutura, sem língua, e vale para TODA resposta:

- `need_without_part`: toda necessidade lida no turno tem ao menos uma parte;
- `unsolicited_initiative`: parte de iniciativa comercial (o movimento `recommend`, ou parte
  marcada `initiative`: substituto, próxima fornada) só com `recommend` elegível para a
  necessidade que ela atende;
- `repeated_part`: nenhuma parte afirma o mesmo lastro de outra, nem repete o texto dela.

Texto sem estrutura (redigido, ou de caminho que não compõe por partes) passa por
`contract.text_only`, que só confere a repetição literal entre blocos.

O juiz é a porta `ReplyJudge` (`judge(customer, reply, previous) -> JudgeVerdict(answers |
off_target | contradicts)`), opcional e falível, e **fica em sombra** por padrão (v2 2.6: juiz
automático só depois de medido contra pessoa): a palavra dele é registrada (`judge.mode`) e não
decide. `judge_mode="enforce"` é para quando a medida existir; valendo, juiz que cai é
`unavailable`, nunca "passou". Qualquer reprovação leva à alternativa segura que o adaptador
monta (o texto literal das fontes, ou o "vou verificar" com dono e prazo), nunca ao erro.
`conferred(..., mode="shadow")` devolve sempre a candidata: é como a conferência se mede antes
de valer.

## 4.2 Escada de conferência (`ladder.py`)

**Papéis separados, nunca intercambiáveis:** o conferente (`ReplyJudge`) é um decisor tipado
(escolha entre opções fechadas, com confiança) e não redige; o redator (`Drafter`) é um modelo
de linguagem e não se confere; só o redator sobe de degrau, e só quando o de baixo foi
reprovado, com teto. A configuração é por papel.

`climb(...) -> LadderResult` parte da resposta da casa já conferida. Reprovada, cada degrau
(`Drafter`, do barato ao capaz; com mais tentativas que degraus, o último se repete) reescreve
recebendo **só os fatos** da tentativa reprovada, os **passos permitidos** (o que a casa cumpre
no turno seguinte) e o **motivo** da reprovação; a reescrita é conferida de novo sem o benefício
da construção (precisa do juiz valendo, `judge_mode="enforce"`; em sombra a reescrita nunca é
escolhida), cumpre o contrato (`contract_of`) e passa por `numbers_outside` (número fora dos fatos segura). Para
quando uma passa, quando as tentativas acabam (`LadderPolicy.max_attempts`, contando a da casa),
quando o custo chegaria ao teto do turno, ou quando o custo de um degrau é desconhecido (não se
sobe às cegas). Esgotou: a alternativa segura do adaptador. Degrau que cai é tentativa
reprovada. `LadderResult.rejections` é a pauta (os motivos somados); em `mode="shadow"`, `text`
é sempre a resposta da casa.

## 5. Prova

`make test-conversational-commerce`, em `conversational_commerce/tests/reply/test_reply.py`:

| Prova | Escopo |
|---|---|
| K23 preço ou estado sem fato: barrado no molde, segurado na redação, segurado com fato desconhecido | `adapter` |
| K24 ação afirmada sem recibo de sucesso: segurada, pelo movimento e pela regra da casa | `adapter` |
| K27 o que se pode prometer não sai como unidade em mãos | `adapter` |
| Conferência: juiz que cai não é "passou"; molde sai sem juiz, redigida não; juiz em sombra não decide; sombra não muda o envio | núcleo |
| Contrato (`test_contract.py`): o replay de 30/11 (linha repetida, suco oferecido) reprova; "Indisponível." sozinho aprova; necessidade sem parte, iniciativa sem `recommend` elegível e repetição por lastro ou texto | núcleo |
| Escada: regera com o motivo e só os fatos; sobe de degrau; número fora dos fatos nunca sai; teto e custo desconhecido param; degrau que cai segue; sombra manda a da casa | núcleo |
| Fato vencido não sustenta; espaço sem lastro é erro; reparo não toca o bloco travado nem cria número | núcleo |

Os três K são `adapter`: o adaptador real repete com os moldes e as regras da casa dele.
