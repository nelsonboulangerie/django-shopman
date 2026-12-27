# Entrega por parceiro (TaOn/Machine): corrida de prova e ensaio

Três roteiros neste arquivo:

1. **[Rodada de homologação da revisão das Entregas](#rodada-de-homologação-da-revisão-das-entregas-16112026)**
   (16/11/2026): todas as sondas que a revisão adversarial das Entregas deixou atrás de "homologar",
   com o que cada resposta destrava. É o roteiro da vez, e o
   [roteiro da corrida real com o dono](#roteiro-da-corrida-real-com-o-dono-produção-08122026)
   diz quem faz o quê na hora de produção.
2. **[Corrida de prova em produção](#corrida-de-prova-em-produção)** (decisão do dono E2=1,
   13/10/2026): uma corrida curta de verdade, acompanhada de A a F, e outra cancelada antes da
   coleta, na janela que o dono combinar. A casa não tem chave de homologação da TaOn
   (ensaio de 01/10, abaixo).
3. **[Ensaio na homologação](#o-ensaio-cerca-de-15-min)**: o roteiro original, chamada a chamada no
   `manage.py shell`, para quando houver chave de homologação.

## Rodada de homologação da revisão das Entregas (16/11/2026)

A revisão adversarial das Entregas (DEV-2026-026) deixou atrás de "homologar" tudo o que a
documentação da TaOn não responde sozinha. Esta rodada mede cada ponto uma vez e diz qual frente
cada resposta destrava. A primeira coisa que ela destrava é a **decisão 6C do dono**: o cliente
recebe "entregue" pelo aviso da TaOn por parada, e não só no fim da corrida inteira.

Corrida aqui se chama por **letra** (A a G), como na tela.

### Onde a rodada roda, e o que pedir ao dono

| Ambiente | O que é | Custa | Credencial |
|---|---|---|---|
| **Homologação** (`api-vendas.taximachine.com.br`) | simulado: nada chega à central nem a entregador | nada | **própria**. A de produção não vale lá (medido em 01/10: "Chave da API inválida.") |
| **Produção** (`api.taximachine.com.br`) | a conta de verdade | cada corrida aberta chama entregador e é paga (a cotação de 01/10 deu R$ 8,00 para 3,4 km) | já está no app, como `SECRET` |

Três coisas a pedir ao dono, nesta ordem:

1. **"Você tem a credencial de HOMOLOGAÇÃO da TaOn?"** São três valores do ambiente `api-vendas`:
   usuário de API, senha e API Key. Se ele não tiver, quem emite é a TaOn (pedir ao suporte uma
   chave de homologação para a conta da casa).
2. **Com a credencial:** ele digita os três valores no terminal que a coordenação abre com
   `make taon-probe homolog=1` já rodando. A senha e a chave não aparecem na tela, nada vai para
   arquivo e nada passa pelo chat.
3. **Sem a credencial:** as sondas de leitura (L1 a L8) rodam em produção sem ele, pelo console do
   app. As sondas de corrida (C1 a C6) pedem uma janela de cerca de 60 min com ele presente, dois
   destinos curtos de verdade com alguém para receber, e o custo de até seis corridas abertas,
   duas delas até o fim.

Três sondas dependem de chave que só o painel da TaOn liga (`cloud.taximachine.com.br`), e quem
liga é o dono ou a central: **impulsionamento de entregas liberado para a empresa** (sem isso o
impulsionar responde `254`), **edição de pedidos em andamento** (sem isso o `PUT` recusa) e
**solicitar código de confirmação de entrega** (decide o erro `118`).

### A ferramenta: `courier_machine_probe`

Um comando só, que **só faz `GET`** enquanto não receber `--write`. O laudo mostra formato e não
conteúdo: chaves presentes, letras de status, ids e códigos de erro. Nome, telefone, CPF, placa,
endereço, coordenada e código de confirmação saem mascarados, e link de rastreio sai só com a parte
fixa. Por isso o laudo pode ser colado no PR da rodada.

```bash
# Produção (console do app; a credencial já está lá):
doctl apps console 40b86e35-bafe-4a1a-a1b0-e124d3d9fd0f directive-worker --context shopman-do-app-admin
python manage.py courier_machine_probe --recent 3 --out /tmp/taon-laudo.txt

# Homologação (da máquina de quem roda; pergunta as três credenciais no terminal):
make taon-probe homolog=1 args='--pickup="<lat>,<lng>;<rua e número>;<bairro>;<cidade>;<UF>"'
```

| Opção | O que faz | Escreve na TaOn? |
|---|---|---|
| (nenhuma) | conta: webhooks cadastrados, categorias, e se a mesma API Key abre a v2 | não |
| `--ride <id>` | lê a corrida pelas cinco vias da v1 e pelas cinco da v2 | não |
| `--recent <n>` | lê as últimas corridas gravadas nos pedidos, as de várias paradas primeiro (só no console do app, que tem o banco) | não |
| `--stop="<ponto>"` (repetível) | cota: direta, com retorno e com paradas nos quatro formatos de `latlng_paradas` | não (cotar não abre corrida) |
| `--window <min>` | lista as corridas abertas nos últimos minutos, com o pedido de cada parada; tenta até três formatos de data | não |
| `--out <arquivo>` | grava o laudo num arquivo | não |
| `--cancel <motivo>` | cancela a corrida com este motivo (v1) | **sim** |
| `--attach <id>[,<id>]` | agrupa estas corridas na corrida de `--ride` (v2) | **sim** |
| `--remove-stop <parada_id>` | tira a parada da corrida (v2) | **sim** |
| `--boost <reais>` | impulsiona a corrida (v2), de 2,00 a 100,00, uma vez por corrida | **sim, e gasta** |

Toda sonda que escreve pede `--write`, uma corrida só em `--ride` e o mesmo id repetido em
`--confirm`. Sem os três o comando recusa antes de chamar a TaOn.

O ponto de `--stop` e de `--pickup` é `"lat,lng;rua e número;bairro;cidade;UF"`, sempre com `=`
(`--stop="-23.31,-51.16;…"`): a latitude começa com `-` e, sem o `=`, é lida como outra opção. O
último `--stop` é o destino e os anteriores são paradas. Sem `--pickup` a partida é o endereço da
loja.

**Como ver o aviso (webhook) chegar.** Numa segunda aba, antes de abrir a primeira corrida:

```bash
doctl apps logs 40b86e35-bafe-4a1a-a1b0-e124d3d9fd0f web-operator --context shopman-do-app-admin --follow | grep machine.webhook
```

Cada linha `machine.webhook` é um aviso: o id da corrida, a letra ou o evento (`AP`, `ER`), o
`event_id`, o `stop_id` e o `will_reopen`. É por ela que se responde C1, C2 e C3.

### Sondas de leitura (sem corrida nova; rodam hoje em produção)

| # | Pergunta | Passo | É sucesso quando | Destrava |
|---|---|---|---|---|
| **L1** | A mesma API Key abre a v2? | `courier_machine_probe` sem opção | a linha `v2: a api-key VALE na v2`. Recusa `B4`, ou 403 com corpo `-`: a chave não vale e a v2 precisa de habilitação da TaOn | toda a F9 e a camada B do P1-4. Sem a v2, cada item da F9 espera a habilitação |
| **L2** | Quantas categorias a central tem? | o mesmo laudo, linha `categorias (n)` | uma categoria: o seletor de veículo fecha como `not planned` (TAON-19). Mais de uma: vira item da F9 | F9, categoria do veículo |
| **L3** | O aviso está cadastrado, e para onde? | o mesmo laudo, linhas `webhook:` | um `status` e um `posicao` apontando para `/api/webhooks/machine/`. Nenhum: rode o cadastro (passo 3 do roteiro de 13/10, abaixo) antes das sondas de corrida | F7 (sonda do watchman com `listarWebhook`) e todas as sondas C |
| **L4** | Qual é o separador de `latlng_paradas`, e a cotação conta as paradas? | `--stop=` três vezes (duas paradas e o destino), com endereços reais e curtos | exatamente um formato com `veredito … paradas contadas`. Nenhum: a cotação de várias paradas não é confiável e a sugestão não vem marcada | F4b (cotação "juntas contra separadas") e a regra de preço da F5 (marcar a sugestão só com cotação) |
| **L5** | O que uma corrida de várias paradas já feita devolve? | `--recent 3` (ou `--ride <id>` de uma corrida juntada antiga) | no laudo: `links: LISTA com n itens` ou `OBJETO ÚNICO`; `stops: n · status vistos`; `listagem: … numero_pedido em n · link_rastreio_pedido em n`; `taxas_cancelamento`. Compare o `parada_id` de cada link com o `id` de cada parada da listagem | F2a (casar o link por parada), F2b (`stop_id` por pedido), parte da #2428 e da #2427, e a taxa de cancelamento da F9 |
| **L6** | Qual é o teto de paradas? | `--stop=` seis vezes (cinco paradas e o destino). A resposta final é da central: perguntar "quantas paradas a nossa empresa pode pôr numa entrega?" | a cotação responde 200 com cinco paradas, ou recusa com o código do limite | `MAX_RIDE_STOPS` (hoje 4, no código) e a copy da corrida cheia na F5 |
| **L7** | A TaOn avisa o limite de chamadas? | `--ride <id>` de uma corrida **encerrada**, até quatro vezes em menos de um minuto (a v1 limita a 3 consultas por minuto por corrida em `solicitacao` e `solicitacaoStatus`) | uma linha `HTTP 429` com `Retry-After=`. Anote também os `X-RateLimit-*` que aparecerem nas outras linhas | F1b (429 como transitório, reagendado pelo `Retry-After`) |
| **L8** | A listagem acha uma corrida pelo pedido? | logo depois de abrir qualquer corrida da rodada: `--window 30` | a corrida aparece com `numero_pedido` igual ao pedido em **todas** as paradas. O filtro é por data: a listagem não filtra por `id_externo`. A linha `RESUMO DA JANELA`, no topo, diz qual formato de data a TaOn aceitou; se não for o do adaptador, corrija `LISTING_FORMAT`. Medido em 27/12/2026: só vale a hora em UTC, `AAAA-MM-DDTHH:MM:SSZ`; a hora da loja e o ISO com `-03:00` dão código 24. "Não consegui listar" e lista vazia não provam ausência de corrida | o reconcile do despacho sem resposta (P2, TAON-16): com `numero_pedido` em todas as paradas ele adota a corrida; sem isso fica a conferência manual |

L7 nunca se roda em corrida viva: o limite é por corrida, e a batida do polling disputa o mesmo
balde.

### Sondas de corrida (abrem corrida)

Na homologação, abra as corridas pelo bloco 2 do [ensaio](#o-ensaio-cerca-de-15-min), com duas
entradas em `paradas` quando a sonda pede duas paradas. Em produção, abra pelo Gestor, com pedidos
de verdade: é o caminho que prova também o nosso lado (o aviso, a tela, a página do cliente).

| # | Corrida | Pré-condição | Passo | O que anotar |
|---|---|---|---|---|
| **C1** | **A**: uma parada, com retorno (cobrança na porta em dinheiro, com troco) | aba do `machine.webhook` aberta (L3 feito) | chamar, acompanhar até o fim, e anotar a hora em que o entregador **volta** à loja | no log: a hora do `ER` (vem? traz `stop_id`?), a hora do `F`, e a hora da volta física. Depois do fim, `--ride <A>` |
| **C2** | **B**: duas paradas, com retorno | dois pedidos prontos, dois destinos | chamar juntas pelo Gestor (ou duas `paradas` no bloco 2) | no log: um `ER` por parada, cada um com o seu `stop_id`, e em que ordem. `--ride <B>` **durante** a rota (depois do primeiro `ER`) e depois do fim: `links`, `stops`, `status vistos`. A hora da volta física. É a mesma corrida do passo 6a da [corrida de prova](#corrida-de-prova-em-produção): anote também o `tracking_match` de cada pedido e abra os dois links |
| **C3** | **C**: desistência | um entregador que aceite e desista. Na homologação não há entregador: combine com a central da TaOn, ou colha o primeiro caso que acontecer sozinho | chamar, esperar o aceite e a desistência | no log: a linha `C` traz `will_reopen=true`? O `A` do entregador seguinte vem com outro `event_id` para o mesmo id de corrida? O id da corrida muda? |
| **C4** | **D**: cancelar antes do aceite | corrida recém-aberta, ainda em `D`, `G` ou `P` | `--ride <D> --cancel 1 --write --confirm <D>` e depois o mesmo com `--cancel 10` | motivo 1: recusa com código `102`? Motivo 10: sucesso, e o status seguinte é `C`? |
| **C5** | **E**: cancelar depois do aceite (opcional: tira um entregador da rua e pode gerar taxa) | corrida aceita, antes da coleta. Avise a central | `--cancel 10` e depois `--cancel 12` | motivo 10 depois do aceite: recusa `102`? Motivo 12 cancela? No dia seguinte, `--ride <E>`: `taxas_cancelamento` veio preenchida? |
| **C6** | **F** e **G**: a v2 numa corrida viva | L1 deu "VALE". Duas corridas de uma parada abertas, as duas antes do aceite | nesta ordem: `--ride <F> --attach <G>`; `--ride <G>` (só leitura); `--ride <F>` (só leitura); `--ride <F> --remove-stop <parada_id de G>`; `--ride <F> --boost 2`; `--ride <F> --cancel 10` | agrupar: 200, ou 406/409/422 com a mensagem. `G` vira `U`, e a leitura dela responde `97` com `solicitacao_agrupadora_id` igual a `F`? Os links de `F` passam a ter duas entradas? Tirar a parada: 200 com a nova `estimativa`, e o que acontece com `G` (cancele-a se voltar a existir)? Impulsionar: 200 com `origem: 'empresa'`, ou `254` (não liberado)? |
| **C7** | campos da abertura (**só na homologação**) | credencial de homologação | bloco 2 do ensaio, um campo novo por vez: `valor_cobrar` numa parada; `info_antes_aceite` com mais de 70 caracteres; `codigo_confirmacao` sem `exigir_codigo_confirmacao`; e a mesma abertura duas vezes com o mesmo `id_externo` | no painel da TaOn: o que o entregador vê de `valor_cobrar` (soma ao valor? vira cobrança na porta?). `info_antes_aceite` na v1: aceito ou ignorado, e onde corta. Código sem a exigência: recusa `118`? Mesmo `id_externo`: recusa com código `8`? Cancele cada corrida aberta (`--cancel 10`) |

O `PUT` da v2 (editar a corrida em andamento) é substituição total das paradas e só responde com a
"edição de pedidos em andamento" ligada no painel. Sonda, depois do impulsionar de C6 e antes do
cancelamento final, no `manage.py shell`:

```python
from shopman.shop.adapters import courier_machine as m
V2 = m._base_url().replace("/api/integracao", "/api/v2/integracao")
ride, stop = "<id de F>", <parada_id lido em --ride>
# A mesma parada, só com a observação trocada: é o "Atualizar a cobrança na TaOn".
m._request("PUT", f"/entregas/{ride}", base=V2, json_body={"paradas": [{
    "pedido_id": stop, "endereco_parada": "<o mesmo>", "bairro_parada": "<o mesmo>",
    "cidade_parada": "<a mesma>", "estado_parada": "<o mesmo>",
    "observacao_parada": "Sonda: cobrar R$ 58,00 em dinheiro"}]})
```

Volta `{}`: aceitou (confira a observação no painel da TaOn). `CourierError` com a mensagem da
recusa: anote o texto, que é o motivo de a edição não estar disponível.

Em produção C7 fica de fora: `codigo_confirmacao` e `valor_cobrar` numa corrida de verdade mudam o
que o entregador cobra e pede na porta. O `id_externo` repetido se responde sem abrir nada: um
pedido que teve "Chamar de novo" já abriu duas corridas com o mesmo `id_externo`. Conte quantos há
(`manage.py shell`, só leitura):

```python
from shopman.orderman.models import Order
sum(1 for o in Order.objects.filter(data__courier__has_key="attempts")
    if len(o.data["courier"]["attempts"]) > 1 or o.data["courier"].get("ride_ref"))
```

Maior que zero: a TaOn aceita o `id_externo` repetido depois de uma corrida encerrada.

### O F chega na porta ou na loja? (os documentos discordam)

Dois documentos da casa dizem coisas opostas sobre a corrida com retorno, e nenhum dos dois foi
medido:

- [DELIVERY-EXTERNAL-LOGISTICS-PLAN](../plans/DELIVERY-EXTERNAL-LOGISTICS-PLAN.md), decisão 6:
  "cada pedido só vira 'entregue' no `F` da corrida inteira (com retorno, depois da volta à loja)".
- Este runbook, na corrida de prova, passo 6: "**F (finalizou)** na porta".

C1 e C2 resolvem com três horas anotadas por corrida: a do `ER`, a do `F` e a da volta física.

| Medido | O que muda |
|---|---|
| `F` chega **na porta** (antes da volta) | Entrega por parada (P1-7): o `ER` é ganho só na corrida de várias paradas; na de uma parada o `F` já basta. Falha na porta (P1-8): o `F` não prova entrega em mãos, e "Voltou com a sacola" se trata na volta, como a decisão 6C descreve. Página do cliente: o estado "voltando" depois do `F` é verdadeiro e fica |
| `F` chega **na loja** (depois da volta) | Entrega por parada (P1-7): o `ER` passa a ser a ÚNICA forma de dizer "entregue" na hora, também na corrida de uma parada com retorno; sem ele o cliente espera a volta inteira. Falha na porta (P1-8): o `F` coincide com o "Entregador voltou", e os dois gestos viram um. Página do cliente: o estado "voltando" nunca aparece depois do `F`, e sai |
| `ER` **não vem**, ou vem sem `stop_id` | a decisão 6C não tem como ser cumprida pelo aviso. Fica o interino (B, como hoje), e a alternativa é ler `stops[].status` na batida, se C2 mostrar que o status muda por parada |

Enquanto C1 e C2 não rodarem, o item "o estado 'back' diz 'está voltando' depois do F" da revisão
fica **não decidido**, e não refutado.

### Resultado → frente destravada

| Sonda | Se a resposta for | Frente |
|---|---|---|
| L5, C2: links | lista com um item por parada, com `parada_id` | confirma o casamento da F2a (já no ar): o `tracking_match` de cada pedido diz por onde o link casou (`id`, `stop` ou `position`). Se a listagem liga o `parada_id` ao nosso pedido (`paradas[].id` com `numero_pedido`), o casamento por `id` vale sempre. Fecha a medição da #2427: a parte fixa do link vira `MACHINE_TRACKING_LINK_BASE` |
| L5, C2: links | objeto único `{link}` numa corrida de várias paradas | F2a mantém a falha fechada: corrida de várias paradas sai sem link, e o botão do cliente não aparece. Resta o `link_rastreio_pedido` da listagem, se L5 mostrar que ele vem por parada |
| L5, C2: `stops`, `numero_pedido` | cada parada traz o nosso pedido (`external_id` ou `numero_pedido`) | o casamento por pedido da F2a deixa de depender da posição, e a F2b grava `courier.stop_id` por pedido |
| C2: `ER` | um por parada, com `stop_id` | **a F2b sai: decisão 6C**. O cliente recebe "entregue" na parada dele |
| C2: `stops[].status` | muda por parada durante a rota | os valores vistos preenchem `STOP_DONE_CODES` (convergência do polling). Fecha a #2428 |
| C3: `will_reopen` | vem `true` na desistência, e o id da corrida continua | confirma a F1b como foi feita. Se o campo não vier, a F1b ganha a regra de reserva: `C` seguido de `D` ou `A` do mesmo id é reabertura |
| C1, C2: hora do `F` | na porta ou na loja | a tabela da seção anterior: P1-7, P1-8 e o estado "voltando" da página do cliente |
| C4, C5: cancelamento | 1 recusa com `102` antes do aceite e 10 cancela; depois do aceite, 12 cancela | confirma a F1a (tabela letra → motivo) |
| C5: `taxas_cancelamento` | vem preenchida | F9, `cancel_fee_q` somado no B.I. |
| L1 | a chave vale na v2 | abre a F9 inteira |
| C6: agrupar | 200, e `G` responde `97` com a agrupadora | F9 encaixe (P1-14, "Encaixar na corrida B") e a camada B do P1-4 (seguir a agrupadora no `U`) |
| C6: tirar parada | 200 com a nova estimativa | F9, o pedido cancelado sai da corrida juntada (TAON-10) |
| C6: impulsionar | 200 com `origem: 'empresa'` | F9, "Aumentar a oferta". A TaOn aceita de R$ 2,00 a R$ 100,00, uma vez por corrida |
| C6: impulsionar | `254` | pedir à TaOn para liberar o impulsionamento da empresa; até lá o botão não aparece |
| `PUT` | aceita a observação nova | F9, "Atualizar a cobrança na TaOn". Recusa: a tela oferece "Ligar para o entregador" |
| `--ride`, v2 status | traz `fase` e `data_hora_*` | F8, espera no balcão por leitura. A doc diz que só o gestor da central lê este endereço (usuário de empresa recebe `67`): o esperado é a recusa, e a espera no balcão vem do aviso (`AP`, `AN`, `AW`) |
| `--ride`, v2 detalhes | `stops[].comprovante` com `url` | F9, "Ver foto da entrega" (o link vale 30 min e não se guarda) |
| L2 | uma categoria | a categoria do veículo fecha como `not planned` |
| L4 | um separador conta as paradas | a F4b cota a corrida juntada, e a F5 pode marcar a sugestão |
| L6 | teto diferente de 4 | ajustar `MAX_RIDE_STOPS` e a copy da corrida cheia |
| L7 | 429 com `Retry-After` | a F1b respeita o tempo pedido |
| L8 | `numero_pedido` em todas as paradas | o reconcile do despacho sem resposta (P2) adota a corrida achada |
| C7: `valor_cobrar` | o entregador vê como cobrança na porta | F9, `valor_cobrar` no lugar da observação. Qualquer outra leitura: não usar |
| C7: `info_antes_aceite` | a v1 aceita | F9, resumo antes do aceite com corte nosso em 70 caracteres. A v1 ignora: só pela v2 |
| C7: código de confirmação | `118` sem a exigência | #2466: o código nosso pede `exigir_codigo_confirmacao`, ou a chave ligada no painel |

### Onde anotar

Abra um PR `docs(taon): resultado da rodada de homologação` que preenche a tabela abaixo neste
arquivo e cola o laudo de cada sonda (`--out`). Comente o resultado nas issues #2428 e #2427 e
feche a que a rodada responder.

| Sonda | Data | Ambiente | Resultado | Laudo |
|---|---|---|---|---|
| L1 | | | | |
| L2 | | | | |
| L3 | | | | |
| L4 | | | | |
| L5 | | | | |
| L6 | | | | |
| L7 | | | | |
| L8 | | | | |
| C1 | 08/12/2026 | produção | Não rodou como desenhada: nenhuma corrida teve retorno à loja. A de uma parada (802562401, Z83) virou de duas quando a TaOn juntou o N02 nela | log do `web-operator` de 08/12 |
| C2 | 08/12/2026 | produção | 802562392 (D71 e T95): um `ER` por parada (15h50 e 15h53), `F` cerca de 2 s depois do último `ER`, sem retorno. Em rota, `stops[].status` deu `['A','S']`. Os dois pedidos concluíram sozinhos. Qual parada cada `ER` fecha: sem prova no log (#4544) | comentários de 08/12 na #2428 e na #2489 |
| C3 | 08/12/2026 | produção | Não aconteceu: nenhuma linha `code=C` no log | log do `web-operator` de 08/12 |
| C4 | | | Não rodou | |
| C5 | | | Não rodou | |
| C6 | 08/12/2026 | produção | Só o agrupar, e feito pela própria TaOn: 802562465 (N02) recebeu `NA` e `U`, e a leitura dela responde `97` com `solicitacao_agrupadora_id` 802562401. Tirar parada e impulsionar não rodaram | comentários de 08/12 na #2497 |
| C7 | | | Não rodou | |

As sondas de leitura L1 a L8 rodaram em produção em 17/11/2026; o laudo está no comentário
dessa data na #2489.

## Roteiro da corrida real com o dono (produção, 08/12/2026)

A rodada C da seção acima, em produção, com o dono presente. O dono chama as corridas pelo
produto, como num dia de entrega: o pedido nasce pela Loja e sai pelo Gestor, em Entregas. O
Chefe acompanha a sonda no Admin e o log do aviso, e só escreve na TaOn com o "sim" do dono, na
hora. Não há credencial de homologação, então C7 se responde em produção pelo "Chamar de novo" da
C5 e da C6 (abaixo). Marcado para 23/11/2026, não rodou; rodou em 08/12/2026, com C2 e parte
da C6 respondidas: [resultado de 08/12](#resultado-da-corrida-real-de-08122026) e tabela "Onde
anotar".

### Para o dono, numa tela

| | |
|---|---|
| Quanto tempo | Cerca de 60 min no balcão (estimado, não medido). Antes disso o Chefe confere tudo, só lendo, sem precisar de você |
| O que ter | Dois destinos curtos de verdade, com alguém em cada um para receber. No destino 1 a pessoa paga em dinheiro e precisa de troco. O login de gestor do painel da TaOn (`cloud.taximachine.com.br`). Você no balcão a hora inteira: é você quem faz os pedidos na Loja, chama no Gestor e entrega a sacola |
| Quanto custa | Até seis corridas abertas (A, B, D, E, F, G), mas só A e B rodam até o fim e se pagam como corrida curta. Referência: a cotação de 01/10 deu R$ 8,00 para 3,4 km; para estes destinos é estimado, não medido. D, F e G se cancelam antes de alguém aceitar (se a central cobra taxa nisso, não foi medido). E é opcional e pode gerar taxa. O "Impulsionar" gasta R$ 2,00, se a central aceitar |
| Quem faz o quê | Você: pede, chama, entrega a sacola, anota a hora em que o entregador volta, e diz "sim" ou "não" a cada escrita. O Chefe: confere antes, lê a sonda e o log, e anota tudo |

O que cada etapa responde, em palavras de padaria:

| Etapa | A pergunta |
|---|---|
| **C1**, uma entrega com volta | O cliente recebe "entregue" na hora em que o entregador deixa a sacola, ou só quando ele volta à loja? O entregador vê que é para cobrar em dinheiro e levar troco? |
| **C2**, duas entregas na mesma viagem | Cada cliente recebe "entregue" quando a sacola dele chega, ou os dois só no fim da viagem? O link de acompanhamento de cada um mostra só a entrega dele? |
| **C4**, desistir antes de alguém aceitar | Se eu chamo e desisto antes de um entregador aceitar, a corrida cancela sem erro e o pedido volta a esperar, pronto, no balcão? |
| **C5**, desistir depois do aceite (você decide na hora) | Se o entregador aceitou e não está vindo, eu cancelo e chamo outro? A central cobra por isso? |
| **C6**, mexer numa corrida já chamada | Dois pedidos chamados separados viram uma viagem só depois de chamados? Dá para tirar um pedido da viagem? Dá para oferecer R$ 2,00 a mais para a corrida sair mais rápido? |
| **C3**, só se acontecer | Quando um entregador aceita e desiste, a corrida volta a procurar sozinha, sem você chamar de novo? |
| **C7**, sem passo a mais | Chamar de novo o mesmo pedido funciona depois de uma corrida encerrada? |

### O que mudou desde o roteiro de 23/11 (conferido em 08/12)

- **As escritas da sonda estão no ar** desde 23/11 (#3326 às 00h22 UTC, #3329 às 01h12 UTC).
  A C6 e os testes negativos da C4 e da C5 entram; a regra "se o #3329 não estiver no ar" saiu.
- **O cartão "Central de entregas" não tem botões "Ler ...".** É um campo "O que fazer" com
  "A conta e as corridas", "Os avisos cadastrados" e as escritas `ESCREVE: ...`, os campos
  "Corridas", "Corridas abertas nos últimos minutos", "Últimas corridas gravadas nos pedidos" e
  "Valor da escrita", e um botão só: "Ler, ou ver a prévia da escrita". A escrita mostra a
  prévia ("Prévia: nada foi enviado ainda", o que vai sair e o custo) e só sai com a
  "Confirmação" digitada e o botão "Mandar à central".
- **"Juntar entregas" não existe no Gestor.** No quadro o atalho é "Montar corridas" (com
  "(n sugeridas)" quando a casa sugere), que leva a Entregas (`/delivery`). Lá, cada sugestão
  cotada tem "Chamar juntas"; sem cotação, "Montar a corrida" e depois "Chamar as corridas" na
  barra de baixo. "Juntar numa corrida só" é das corridas de cartão (maquininha), não desta.
- **O aviso já chegou.** O log do `web-operator` de 08/12 (só existe o do deploy em curso: das
  13h45 às 15h22 UTC) mostra 8 avisos `kind=status` e 239 `kind=position_batch` com resposta
  200, da corrida `802425912`, aberta **fora do nosso sistema** (`machine.webhook: corrida sem
  pedido`). Letras, em ordem: `G` 14h26, `A` 14h26, `AP` 14h29, `E` 14h30, `ER` 14h35, `ER`
  14h59, `ER` 15h09 e `F` 15h09 (UTC), menos de um segundo depois do último `ER`. O cadastro de
  17/11 vingou. É pista para a C2 (um `ER` por parada, com `stop`), não medida: não sabemos
  quem abriu a corrida nem se ela tinha volta.
- **O log mascara o id da parada** (#4544): os três `ER` saíram com `stop=[phone]`. O log
  responde "o `ER` trouxe a parada?", mas não "qual parada". Até o #4544 sair, a parada de
  cada `ER` se lê no laudo da corrida ("A conta e as corridas", Corridas `<B>`).
- **A L8 lê** (medido em 27/12/2026, #2822): com a data em UTC, a listagem volta filtrada. O
  "Corridas abertas nos últimos minutos" abre com `RESUMO DA JANELA`; código 24 nele é anomalia.
- Os nomes dos botões do Gestor que o roteiro usa ("Chamar entregador", "Entregador voltou",
  "Cancelar corrida", "O entregador não está vindo", "Chamar de novo", "Copiar link de
  acompanhamento") e os motivos (10 antes do aceite, 12 depois) seguem os mesmos no `main`.
- As issues que o roteiro cita seguem abertas e valendo: #2427, #2428, #2495, #2497, #2498,
  #2822 e #3325 (o `PUT` segue fora da sonda; triagem de 08/12 na própria #3325).

### A pilha

| O quê | Onde | Quem |
|---|---|---|
| Versão no ar | `main`, com a sonda no Admin (no ar desde 23/11) | Chefe, antes de começar |
| Fila de merge | Merge no `main` é deploy, e o deploy reinicia o `web-operator`: o `--follow` do log cai e o log volta do zero. Recomendado: o Chefe segura a fila durante a hora | Chefe |
| Conta TaOn | produção (`api.taximachine.com.br`), usuário de integração que o app já usa (`MACHINE_*` como `SECRET`) | já no app |
| Serviço padrão | `https://admin.boulangerie.com.br/admin/shop/deliveryservice/`: a TaOn ("Central de entregas por API (TaOn)") padrão e ativa. Com "Entregadores da casa" como padrão, a corrida vai para eles | Chefe, antes de começar |
| Webhook | `status` e `posicao` para `https://api.boulangerie.com.br/api/webhooks/machine/` (17/11; aviso visto chegando em 08/12) | Chefe, antes de começar |
| Sonda | Admin, Diagnóstico (`https://admin.boulangerie.com.br/admin/diagnostics/`, só superusuário), cartão "Central de entregas" | Chefe, no Chrome do dono |
| Log do aviso | `doctl apps logs 40b86e35-bafe-4a1a-a1b0-e124d3d9fd0f web-operator --context shopman-do-app-admin --follow \| grep machine.webhook` | Chefe |
| Loja | o pedido de entrega nasce pela Loja, como o de um cliente | dono |
| Gestor | `orders-nuxt`: o quadro do pedido, e Entregas (`/delivery`) | dono, no balcão |
| Painel TaOn | `cloud.taximachine.com.br`, logado como gestor da central | dono |

**Sem console.** O console da DigitalOcean não recebe as variáveis `SECRET`, e o token de deploy
não tem `exec`. A sonda roda pelo Admin, no Diagnóstico: é o mesmo `courier_machine_probe`, com
as mesmas travas, dentro do processo que tem a credencial. O laudo aparece na tela e se cola no
PR do resultado.

### Antes de começar: conferência, só leitura (Chefe, no Chrome do dono)

1. `https://admin.boulangerie.com.br/admin/shop/deliveryservice/`: a linha de Tipo "Central de
   entregas por API (TaOn)" com "padrão" e "ativo" marcados; "Entregadores da casa" sem
   "padrão".
2. `https://admin.boulangerie.com.br/admin/diagnostics/`, cartão "Central de entregas". No
   topo: o selo "Configurada" e "Ambiente: produção. Credencial no processo: sim. Despacha as
   corridas: sim." "Sem credencial" ou "Desligada": a rodada não começa.
3. No mesmo cartão, "O que fazer": "A conta e as corridas", campos vazios, "Ler, ou ver a
   prévia da escrita". Espera no laudo: `ambiente: PRODUÇÃO`, `v2: a api-key VALE na v2`,
   `categorias (n): ...` e as linhas `webhook: tipo=status` e `webhook: tipo=posicao`.
   `Credenciais da TaOn ausentes` ou recusa na conta: a rodada não começa.
4. "O que fazer": "Os avisos cadastrados". Espera: `cadastrado: tipo=status` e
   `cadastrado: tipo=posicao`. Faltando um: "ESCREVE: Cadastrar os avisos que faltam", com
   `CADASTRAR` na "Confirmação". Isso escreve na TaOn e pede a palavra do dono.
5. "O que fazer": "A conta e as corridas", Corridas `802425912` (a corrida de 08/12 aberta fora
   do sistema). Só leitura. Anote do laudo `links` (lista ou objeto único), `stops` e
   `status vistos`: é a L5 de graça, numa corrida de três paradas.
6. `https://admin.boulangerie.com.br/admin/shop/channel/`, o canal que recebe entrega, aba
   "Config resolvida", `fulfillment.courier`. Espera: `none` (manual), o padrão da loja. Se
   aparecer `auto`, cada pedido Pronto chama a própria corrida e a C2 não junta os dois
   pedidos: pare e chame o dono.

### Os passos

Toda escrita na TaOn sai do cartão com a corrida, o valor e a confirmação (o número da corrida
repetido), e só com o "sim" do dono. Os pedidos levam letra; `<A>` é o número da corrida que o
Gestor mostra. "Ler `<A>`" quer dizer: "O que fazer" = "A conta e as corridas", Corridas `<A>`.
Os minutos contam do início; são estimados.

Com dois destinos, C1 e C2 correm juntas e o pedido A divide o destino 1 com B1. Se quem recebe
preferir uma sacola por vez, C2 começa quando A voltar, e a hora passa de 60 min.

| # | Quando | O dono faz | No Diagnóstico e no log (Chefe) | Fica registrado |
|---|---|---|---|---|
| **C1** | 0 min | Pedido **A** pela Loja, destino 1, pagamento na porta em dinheiro com troco. No Gestor: Pronto, depois "Chamar entregador". Entrega a sacola ao entregador. **Anota a hora em que ele volta à loja** e toca "Entregador voltou" | Log: a hora de cada linha (`code=` e se `stop=` veio). Logo depois da abertura: "Corridas abertas nos últimos minutos" 30 (é a L8, #2822; o `RESUMO DA JANELA` diz que o formato do adaptador valeu, e a corrida aparece com o pedido **A**). Depois do fim: Ler `<A>` | Horas do `ER`, do `F` e da volta física. O `ER` traz `stop=`? A observação no painel da TaOn diz cobrança e troco? |
| **C2** | 5 min, junto com C1 | Pedidos **B1** e **B2** pela Loja, destinos 1 e 2, os dois Prontos. No Gestor, "Montar corridas" leva a Entregas: na sugestão, "Chamar juntas" (sem cotação: "Montar a corrida" e "Chamar as corridas"). No aceite, abre no celular os dois links ("Copiar link de acompanhamento" em cada parada): cada um mostra só a entrega do próprio cliente? Anota a hora da volta | No primeiro `ER` do log: Ler `<B>`. Depois do fim, de novo | Um `ER` por parada e a ordem; qual parada cada um fecha se lê no laudo (o log mascara, #4544). `links` (lista ou objeto único), `stops` e `status vistos`. O botão de link aparece nas duas paradas |
| **C4** | 15 min | Pedido **X** pela Loja (qualquer destino; ele não sai da loja), Pronto, "Chamar entregador" | **Antes do aceite** (letra D, G ou P): "ESCREVE: Cancelar a corrida", Corridas `<D>`, "Valor da escrita" `1`, prévia, "Confirmação" `<D>`, "Mandar à central". Logo depois o dono toca "Cancelar corrida" no Gestor (o app manda o motivo 10) | Motivo 1 recusou com `102`? O 10 cancelou, e a letra seguinte é `C`? O Gestor devolve a corrida ao histórico sem aviso de falha, e X continua Pronto? |
| **C5** | 25 min, **o dono decide na hora** (tira um entregador da rua e pode gerar taxa; avisar a central antes) | X: "Chamar de novo". No aceite, "Cancelar corrida" com "O entregador não está vindo" | Antes do toque: "ESCREVE: Cancelar a corrida", Corridas `<E>`, valor `10`, confirmação `<E>` | O 10 depois do aceite recusou com `102`? O 12 do Gestor cancelou? No dia seguinte: Ler `<E>`, `taxas_cancelamento` preenchida? |
| **C6** | 35 min | Pedido **Y** pela Loja, como o X. X e Y Prontos, "Chamar entregador" em cada um (duas corridas, **F** e **G**) | Antes de qualquer aceite, nesta ordem: "ESCREVE: Agrupar corridas nesta", Corridas `<F>`, valor `<G>`; Ler `<G>`; Ler `<F>`; "ESCREVE: Tirar uma parada", Corridas `<F>`, valor: a parada de G lida no laudo de F; "ESCREVE: Impulsionar", Corridas `<F>`, valor `2,00` (gasta R$ 2,00); "ESCREVE: Cancelar a corrida", Corridas `<F>`, valor `10`. A cada escrita, o print do Gestor | Agrupar: 200, ou o código. G vira `U` e a leitura dela traz `97` com a agrupadora? O que o Gestor mostra de G depois do agrupamento (a F9 ainda não segue a agrupadora). Tirar a parada: 200 e a nova estimativa. Impulsionar: 200 com `origem: 'empresa'`, ou `254`. O `PUT` fica de fora (#3325) |
| **C3** | a hora toda | Se a central oferecer, pede que um entregador aceite e desista de uma das corridas | Log: uma linha `code=C` com `will_reopen=` | `will_reopen=true`? O aceite seguinte vem com outro `event` e o mesmo id? |
| **C7** | C5 e C6 | nada a mais | O "Chamar de novo" do X abre uma corrida nova com o mesmo `id_externo` de uma corrida encerrada | Abriu: a TaOn aceita o `id_externo` repetido depois de uma corrida encerrada. Recusou: anotar o código (esperado `8`) |
| **Fim** | cerca de 60 min | Cancela X e Y no Gestor | Para o log; o Chefe solta a fila de merge | O custo de cada corrida no painel da TaOn |

Corridas abertas: **A**, **B**, **D**, **F** e **G**, mais **E** se o dono quiser. A e B vão até
o fim e se pagam como corrida curta (a cotação de 01/10 deu R$ 8,00 para 3,4 km; estimado, não
medido para estes destinos). D, F e G se cancelam antes do aceite; se a central cobra taxa
nesse caso, isso também não foi medido. O impulsionar custa R$ 2,00 se for aceito.

### O que o dono precisa ter em mãos

- Dois destinos curtos de verdade, com alguém em cada um para receber. No destino 1, a pessoa
  paga em dinheiro e precisa de troco.
- O login de gestor do painel da TaOn. O Admin fica aberto como superusuário no Chrome dele,
  para o Chefe. Se quiser medir o impulsionar, ligue antes, no painel ou pela central,
  **impulsionamento de entregas liberado para a empresa**. Sem a chave, a recusa (`254`) também
  é resultado, e fica anotada.
- A palavra para: o cadastro dos avisos (só se faltar um) e cada escrita, na hora.

### Depois

- No mesmo dia, um PR `docs(taon): resultado da rodada de homologação` preenche a tabela "Onde
  anotar" com os laudos. O Chefe comenta na #2428 e na #2427 e fecha a que a rodada
  responder. A #2489 fecha com esse PR.
- Com o primeiro aviso de uma corrida nossa visto no log, o dono decide se o polling cai para 0
  (`Shop.defaults.delivery.courier_poll_seconds`).
- C2 com um `ER` por parada e a parada certa no laudo destrava a F2b (decisão 6C). As horas do
  `F` em C1 e C2 decidem o estado "voltando" da página do cliente (tabela "O F chega na porta ou
  na loja?").

### Resultado da corrida real de 08/12/2026

Medido nos logs do `web-operator` e do `directive-worker` (hora local, UTC-3). O dono chamou
pelo Gestor, em Entregas. Nenhuma corrida teve retorno à loja.

| Corrida | Pedidos | O que aconteceu |
|---|---|---|
| 802562392 | D71 e T95, juntos pelo Gestor (2 paradas) | Chamada às 15h36. Passou por `G`, `A`, `AP` e `E`. Um `ER` por parada (15h50 e 15h53). O `F` chegou cerca de 2 s depois do último `ER`, às 15h53. Os dois pedidos concluíram sozinhos. R$ 9,70, 9 min, 2,6 km. Em rota, `stops[].status` deu `['A','S']` |
| 802562401 | Z83 | Passou por `NA`, `A`, `AP` e `E`: o `NA` não é terminal. A TaOn juntou nela a corrida do N02 (802562465, que ficou `U`). Às 15h53 chegou o `ER` da parada do N02, que se perdeu. Às 16h14 chegaram o `ER` do Z83 e o `F`, e o Z83 concluiu sozinho. O N02 foi concluído à mão (#2497) |
| 802581672 | nenhum | Aberta pela própria TaOn às 16h12; chegou como `machine.webhook: corrida sem pedido` (#2497) |

O que isso responde:

- **C2:** o `ER` vem por parada, e `stops[].status` muda por parada durante a rota. Fecha a
  #2428. Qual parada cada `ER` fecha segue sem prova no log, que mascara o id (#4544).
- **O `F` na corrida sem retorno** chega junto com o último `ER`. Na corrida com retorno segue
  sem medida (C1), e a tabela "O F chega na porta ou na loja?" segue em aberto.
- **Agrupamento pela TaOn:** a corrida absorvida responde `97` com `solicitacao_agrupadora_id`,
  e o `ER` da parada dela se perde enquanto o sistema não segue a agrupadora (#2497).

Falhas registradas:

| Falha | Issue |
|---|---|
| `courier.finished_details_failed` com HTTP 404 no `F` (802562392 e 802562401): o valor final da corrida se perde | #4553 |
| Linha do tempo do pedido com itens duplicados | #4561 |
| `web-operator` reiniciado às 15h26, antes da primeira chamada | #4554 |
| `stop=[phone]` no log do `ER` | #4544 |

As observações do dono sobre a tela Entregas viraram as issues #4556 a #4560 e um comentário na
#2466. O compromisso dos achados é o DEV-2026-273 (PR #4562).

Segue aberta a #2489: falta C1 com retorno e C3 a C7.

## 13/10/2026: a primeira corrida real ficou parada em "Procurando entregador"

Pedido `PDV-261013-S80`, corrida `776722699`, aberta 18:40:59 UTC. Medido no vivo (banco pela
conexão direta, só leitura; log do `directive-worker`):

- O polling **rodou**: 27 `courier.sync` `done` até 19:08, um por minuto, o primeiro 45 s depois da abertura.
- **Toda** batida caiu em `GET /solicitacaoStatus?id_mch=776722699` → `400 [67] O usuário
  informado não pode realizar essa operação.` O handler só escrevia `WARNING` no log e reagendava:
  `Order.data["courier"]["status"]` ficou `D`, nenhum SSE saiu (nada mudou), nenhum aviso.
- O webhook **não chegou**: nenhuma linha `machine.webhook` no `web-operator` desde 18:35 (o
  passo 1 do roteiro abaixo não tinha sido feito, ou não vingou).
- O mesmo `[67]` já tinha aparecido no ensaio de 01/10 com `id_mch=1` e foi lido como "a corrida 1
  não é nossa". Era a mesma recusa.

O que mudou no código (PR desta frente): a batida lê a corrida pela primeira de três vias que
responder (`/v1/request/{id}`, `/solicitacao?id=`, `/solicitacaoStatus`) e guarda o andamento
inteiro; leitura que falha aparece na tela ("sem notícias da TaOn desde HH:MM") e vira aviso ao
operador na terceira batida. **O `[67]` em si é permissão do usuário de API na TaOn** (painel:
Minha equipe > Usuário > Permissões, seção Integração). Se as três vias recusarem, o aviso diz isso
na tela, e o conserto é no painel da TaOn, não no código.

### Roteiro do dono (console do alpha; nada aqui abre corrida)

`doctl apps console 40b86e35-bafe-4a1a-a1b0-e124d3d9fd0f directive-worker --context shopman-do-app-admin`

1. **Sonda só leitura** (seis `GET`, nenhuma escrita). Mostra qual via a TaOn deixa este usuário
   ler e o formato real dos detalhes:

   ```bash
   python manage.py shell -c '
   import json
   from shopman.shop.adapters import courier_machine as m
   R = "776722699"
   for path, base, params in [("/solicitacaoStatus", None, {"id_mch": R}), ("/solicitacao", None, {"id": R}),
                              (f"/request/{R}", m._details_base(), None), (f"/obterLinkRastreio/{R}", None, None),
                              ("/posicaoCondutor", None, {"id_mch": R}), ("/listarWebhook", None, None)]:
       try:
           print("OK ", path, json.dumps(m._request("GET", path, base=base, params=params), ensure_ascii=False, default=str)[:1500])
       except Exception as exc:
           print("ERR", path, exc)
   '
   ```

   Anote no PR: quais deram `OK`. Se todas derem `[67]`, a permissão de leitura falta ao usuário
   de API no painel da TaOn.
2. **Conferir o aviso (webhook)**, só leitura: `python manage.py machine_register_webhook
   https://api.boulangerie.com.br --list`. O token sai mascarado.
3. **Cadastrar o aviso** (escreve na TaOn, por isso é do dono):
   `python manage.py machine_register_webhook https://api.boulangerie.com.br`. Repetir não duplica
   (o comando lista antes e pula o tipo já cadastrado). Depois, na próxima corrida, o log do
   `web-operator` mostra `machine.webhook kind=status request=<id> code=<letra> ...` a cada mudança.
   O corpo cru não vai mais para o log (ele traz nome, telefone, CPF, chave Pix e foto do
   entregador): a linha é de lista fechada, com `event`, `stop`, `will_reopen`, `size` e
   `sha256` (os 12 primeiros caracteres, para casar com o envio da TaOn).

O contrato endereço a endereço está em
[DELIVERY-EXTERNAL-LOGISTICS-PLAN §2.1](../plans/DELIVERY-EXTERNAL-LOGISTICS-PLAN.md).

**Quem autentica.** A integração usa um **usuário de integração (API) da TaOn** com a permissão
"API - Entrega", por HTTP Basic (`MACHINE_API_USER`/`MACHINE_API_PASSWORD`) mais a `api-key`. Não
depende do login Gestor de uma pessoa no painel: se uma pessoa troca a senha dela, a entrega não
pode parar. No alpha as quatro `MACHINE_*` são `SECRET` no spec (conferido em 13/10/2026 com
`doctl apps spec get ... --context shopman-do-app-admin`: `MACHINE_API_USER`, `MACHINE_API_PASSWORD`,
`MACHINE_API_KEY`, `MACHINE_WEBHOOK_TOKEN` todas `type: SECRET`, e
`SHOPMAN_COURIER_ADAPTER=shopman.shop.adapters.courier_machine`). Valor de `SECRET` não se lê pelo
spec, então **qual usuário está lá se confere no painel da TaOn** (passo 0 da prova), não aqui.

## Corrida de prova em produção

> ⚠️ Corrida de produção chama entregador de verdade e custa a corrida (a cotação de 01/10 deu
> R$ 8,00 para 3,4 km). Só na janela combinada com o dono, com ele presente. Nada aqui muda o spec.

Cerca de 40 min. Precisa: o dono, o Gestor (`orders-nuxt`) aberto, o painel da TaOn aberto
(`cloud.taximachine.com.br`), um destino curto e real (alguém da casa recebe) e um console no
alpha (`doctl apps console 40b86e35-bafe-4a1a-a1b0-e124d3d9fd0f web --context shopman-do-app-admin`).

| # | Passo | O que conferir | Como desfazer |
|---|---|---|---|
| 0 | **Antes.** No painel da TaOn, Usuários: o usuário de `MACHINE_API_USER` é o de integração (API) com "API - Entrega". No Admin, o canal de entrega: `fulfillment.courier` (`auto` chama sozinho no Pronto; `none` só pelo botão). No console: `python manage.py shell -c "from shopman.shop.adapters import courier_machine as m; print(m.is_configured(), m._base_url())"` | `True` e a base `https://api.taximachine.com.br/api/integracao`. Se o usuário for o login de uma pessoa, anote e siga (a troca é decisão do dono) | nada a desfazer |
| 1 | **Registrar o aviso da TaOn** (webhook), no console: `python manage.py machine_register_webhook https://api.boulangerie.com.br` | duas linhas "Webhook 'status'/'posicao' cadastrado". Sem `MACHINE_WEBHOOK_TOKEN` o comando recusa antes de chamar a TaOn. Polling (60 s) segue como rede, então a prova não depende disto | listar `m._request("GET", "/listarWebhook")` e apagar `m._request("DELETE", f"/deletarWebhook/{id}")` |
| 2 | **Pedido A (corrida curta).** Pela loja, um pedido de entrega no destino curto, pagamento **na porta em dinheiro com troco** (prova a observação). Leve até Pronto no Gestor | o card mostra Pronto, cobrança na porta e "troco para" | cancelar o pedido no Gestor (antes do passo 3 não há corrida) |
| 3 | **Chamar entregador** no painel Entregador do pedido A (ou o `auto` chama no Pronto) | em até 1 min o painel mostra a corrida aberta; no painel da TaOn a corrida existe com a observação `Pedido A47 · Cobrar R$ … em dinheiro · troco para R$ …` e o endereço certo | antes da coleta: **Solicitar cancelamento** no Gestor; depois da coleta: ligar para a central da TaOn |
| 4 | **A (aceita)** | o painel mostra o entregador (nome, telefone, placa) e "Acompanhar corrida". **Anote o link de rastreio cru** (`courier.get_block(order)["tracking_url"]` no console): a base fixa dele é a `MACHINE_TRACKING_LINK_BASE` do modelo de WhatsApp com rastreio | idem 3 |
| 5 | **E (coletou)** ao entregar a sacola | o pedido vai sozinho para Despachado (também com cobrança na porta); sai o aviso "saiu para entrega" com o link de rastreio (SMS/e-mail); `order.data["courier"]["door_charge"]` gravado. Anote se veio por webhook (`last_source: webhook`) e o atraso | ligar para a central; o pedido segue o fluxo de entrega |
| 6 | **F (finalizou)** na porta | o pedido vai para Entregue; `final_value_q` gravado. Na volta, **Entregador voltou** fecha o acerto do dinheiro | acerto à mão no pedido, se o valor divergir |
| 6a | **Corrida de 2 paradas (link por parada).** Dois pedidos de entrega Prontos, chamados juntos na seção Entregas. No aceite (A), no console: `m.tracking_links("<id_mch>")` e, em cada pedido, `courier.get_block(order)["tracking_match"]` | anote a resposta crua: lista com uma entrada por parada, ou o objeto único `{"link"}`? A lista vem na ordem das paradas enviadas? Cada entrada traz `parada_id`, `id_externo` ou `numero_pedido`? O `tracking_match` diz como o link casou com o pedido (`id`, `stop` ou `position`); sem casamento provado o link não é gravado, e o cliente fica sem o sufixo no aviso e sem o botão na página (falha fechada). Abra os dois links: cada um mostra só a entrega do próprio cliente? | **Solicitar cancelamento** da corrida, como no passo 7 |
| 7 | **Pedido B (cancelar antes da coleta).** Outro pedido de entrega (pode ser pago online), Pronto, Chamar entregador; assim que aparecer D/G/P ou A, **Cancelar corrida** e confirme (depois do aceite a confirmação pede o motivo) | corrida C no painel da TaOn; no Gestor a corrida volta ao histórico sem aviso de falha (quem cancelou foi o operador); o pedido continua Pronto, pronto para chamar de novo ou ser cancelado. O `motivo_id` sai da fase da corrida, sem configuração (10 antes do aceite; depois do aceite, o motivo que o operador escolhe na confirmação, 12 por padrão). Se a TaOn recusar (erro 102), o Gestor mostra "A TaOn não cancelou a corrida" e abre um aviso crítico: anote a letra da corrida e o motivo enviado (`cancel_attempt` da Directive `courier.cancel`) | se o cancelamento não confirmar, ligar para a central e cancelar lá; depois cancelar o pedido B |
| 8 | **Depois** | anotar no PR desta prova: formato do link de rastreio, atraso do webhook, `motivo_id` aceito, custo final. Decidir com o dono se o polling cai para 0 (`Shop.defaults.delivery.courier_poll_seconds`) | — |

- Homologação: `https://api-vendas.taximachine.com.br/api/integracao` (detalhes em
  `https://api-vendas.taximachine.com.br/api/integracao/v1`).
- Produção: `https://api.taximachine.com.br/api/integracao` (detalhes em `.../api/integracao/v1`).
- A doc diz que a API Key é a mesma nos dois; a de produção NÃO valeu na homologação (01/10). O
  usuário de integração precisa da permissão "API - Entrega".
- Na doc, tudo o que se faz na homologação é simulado e não chega à central de produção.

## Antes de começar (5 min)

1. As quatro credenciais em mãos: `MACHINE_API_USER`, `MACHINE_API_PASSWORD`, `MACHINE_API_KEY`
   e um `MACHINE_WEBHOOK_TOKEN` (qualquer segredo longo; gere com
   `python -c "import secrets; print(secrets.token_urlsafe(32))"`). Nunca entram em arquivo do
   repositório nem em mensagem.
2. Escolha onde o ensaio roda. As duas formas abaixo **não mexem no spec vivo** nem no spec do
   repositório: a env vale só para o processo do ensaio.

### Forma A: da sua máquina (passos 1 a 7)

```bash
cd django-shopman
export MACHINE_API_BASE=https://api-vendas.taximachine.com.br/api/integracao
export MACHINE_DETAILS_BASE=https://api-vendas.taximachine.com.br/api/integracao/v1
export MACHINE_API_USER=...  MACHINE_API_PASSWORD=...  MACHINE_API_KEY=...
export SHOPMAN_MACHINE_ALLOW_IN_DEBUG=true   # em DEBUG o adaptador fica inerte sem isto
.venv/bin/python manage.py shell
```

### Forma B: num console do alpha (passos 1 a 8)

`doctl apps console <app-id> web` abre um shell no contêiner que já está no ar. Ali o prefixo de
env vale só para aquele comando; o `web` que atende a loja continua com o padrão de produção do
`config/settings.py` (e sem `SHOPMAN_COURIER_ADAPTER`, nenhum pedido despacha sozinho):

```bash
MACHINE_API_BASE=https://api-vendas.taximachine.com.br/api/integracao \
MACHINE_DETAILS_BASE=https://api-vendas.taximachine.com.br/api/integracao/v1 \
MACHINE_API_USER=... MACHINE_API_PASSWORD=... MACHINE_API_KEY=... \
python manage.py shell
```

O alpha roda com `DEBUG=False`, então a trava de DEBUG não se aplica. O passo 8 (webhook)
precisa que o `web` do alpha conheça o `MACHINE_WEBHOOK_TOKEN`: isso é segredo no painel, e
quem o põe é o dono. Sem ele, o endpoint recusa tudo (401) e o passo 8 fica para depois.

## O ensaio (cerca de 15 min)

Rode os blocos em sequência no mesmo `manage.py shell`. A coluna "T" é o relógio esperado.

```python
from shopman.shop.adapters import courier_machine as m
from shopman.shop.models import Shop
from django.conf import settings
print(settings.SHOPMAN_MACHINE["base_url"], m.is_configured())
```

Confira: a base impressa é a `api-vendas` e `is_configured()` é `True`. Se não for, pare.

| T | Passo | Comando | O que conferir |
|---|---|---|---|
| 0:00 | 1. Estimar | ver bloco 1 | `CourierEstimate(value_q=..., minutes=..., km=...)` com `value_q > 0`. `CourierError` com `[...]` na mensagem é recusa da Machine: anote o código |
| 0:01 | 2. Abrir | ver bloco 2 | volta `CourierDispatchResult(courier_ref='<id>')`. Guarde o id em `ride` |
| 0:02 | 3. Status | `m.get_status(ride)` | uma letra: `D`, `G` ou `P` logo depois de abrir |
| 0:03 | 4. Detalhes | `m.get_details(ride)` | dicionário sem envelope, com `request_id == ride`; `driver` vazio até alguém aceitar. Erro 404 aqui é base de detalhes errada (`/api/integracao/v1`) |
| 0:04 | 5. Posição | `m.get_position(ride)` | `None` enquanto `D`/`G`/`P` (a doc devolve lat/lng nulos fora de A/S/E) |
| 0:05 | 6. Link de rastreio | `m.tracking_links(ride)` | lista com `link_rastreio`. **Anote o formato cru** (rode também `m._request("GET", f"/obterLinkRastreio/{ride}")`): a doc v1 mostra `{"link": ...}`, a coleção antiga mostrava lista por parada; o adaptador aceita os dois. Anote também a **parte fixa** do link (tudo antes do pedaço que muda por corrida): ela vira `MACHINE_TRACKING_LINK_BASE` e o prefixo do botão do `pedido_saiu_entrega_rastreio` (docs/reference/whatsapp-templates-meta.md) |
| 0:06 | 7. Cancelar | `m.cancel(ride, reason_id=m.cancel_reason_for(m.get_status(ride)))` | `True`; em seguida `m.get_status(ride) == "C"`. O motivo sai da letra da corrida (10 em D/T/P/G; 12 em A/S). Recusa com erro 102: anote a letra e o motivo enviado, e leve à central |
| 0:08 | 8. Webhook (só forma B) | ver bloco 8 | dois "Webhook ... cadastrado"; abra e cancele uma segunda corrida (blocos 2 e 7) e veja o evento chegar no log do `web` |

Bloco 1, estimar (endereço da loja e um destino de teste em Londrina; a API de entregas exige o
endereço completo nos dois pontos):

```python
shop = Shop.load()
pickup = {"lat": str(shop.latitude), "lng": str(shop.longitude),
          "street": f"{shop.route} {shop.street_number}".strip(),
          "neighborhood": shop.neighborhood, "city": shop.city, "state": shop.state_code}
dropoff = {"lat": "-23.3103", "lng": "-51.1628", "street": "Avenida Higienópolis 1000",
           "neighborhood": "Centro", "city": "Londrina", "state": "PR"}
m.estimate(pickup=pickup, dropoff=dropoff)
```

Bloco 2, abrir (o mesmo corpo que `services/courier.build_machine_payload` monta para um pedido):

```python
body = {
    "forma_pagamento": settings.SHOPMAN_MACHINE["forma_pagamento"],
    "retorno": False,
    "partida": {"endereco": pickup["street"], "bairro": pickup["neighborhood"],
                "cidade": pickup["city"], "estado": pickup["state"],
                "lat": pickup["lat"], "lng": pickup["lng"]},
    "paradas": [{"endereco_parada": dropoff["street"], "bairro_parada": dropoff["neighborhood"],
                 "cidade_parada": dropoff["city"], "estado_parada": dropoff["state"],
                 "lat_parada": dropoff["lat"], "lng_parada": dropoff["lng"],
                 "id_externo": "ENSAIO-HOMOLOG-1", "observacao_parada": "Ensaio de homologação",
                 "nome_cliente_parada": "Ensaio", "telefone_cliente_parada": "43999990000"}],
}
ride = m.dispatch(body).courier_ref
ride
```

Bloco 8, webhook (forma B, com o `MACHINE_WEBHOOK_TOKEN` já no `web` do alpha e o mesmo valor
exportado no console):

```bash
MACHINE_API_BASE=https://api-vendas.taximachine.com.br/api/integracao \
MACHINE_API_USER=... MACHINE_API_PASSWORD=... MACHINE_API_KEY=... MACHINE_WEBHOOK_TOKEN=... \
python manage.py machine_register_webhook https://api.boulangerie.com.br
```

O que conferir no log do `web` (`machine.webhook kind=status request=... code=... event=...
stop=... will_reopen=... company=... size=... sha256=...`), contra o payload documentado
(DELIVERY-EXTERNAL-LOGISTICS-PLAN §2.1). O corpo cru não é logado; para ver um corpo
inteiro na homologação, use o painel da TaOn ou um `curl` de ensaio, nunca o log de produção:

- **status**: `request_id` igual ao `ride`, `status_code` com a letra, `event_id` e `links.request`.
  A resposta do nosso endpoint é `kind: unknown_ride` (a corrida de ensaio não tem pedido): está
  certo, o evento foi entendido.
- **posicao**: só chega com corrida aceita (`A`, `S`, `E`), em lote a cada 10 s, com `data[]`.
  Na homologação sem entregador simulado ele pode não chegar; anote se chegou.
- Header `Signature-V2` conferido pelo nosso endpoint (HMAC-SHA-512 do corpo cru com o
  `MACHINE_API_KEY` do `web`, escrito em hexadecimal ou base64: em 19/11 a produção mandou
  letras fora do hexadecimal, e o endpoint recusava). O aceite loga `signature=ok encoding=…`. Resposta `401` com `Signature-V2 não confere` no log, seguida de
  `size=... sha256=... signature=<8 caracteres>... len=<n> alphabet=<hex|base64|…>`: a chave do `web` não é a que a TaOn usa para
  assinar (a homologação pode ter chave própria), ou a conta da Machine difere da documentada.
  Anote qual dos dois (o `sha256` casa a linha com o envio; o corpo não é logado).
- **Token na URL.** A URL cadastrada na TaOn leva `?token=` (é assim que ela autentica o POST).
  O token aparece nos logs de acesso da borda que guardam a query; por isso ele sozinho não
  basta: todo POST precisa também da `Signature-V2`, que não trafega na URL. Rotacionar o
  token = trocar `MACHINE_WEBHOOK_TOKEN` e recadastrar o webhook.
- **Desistência e limite de chamadas** se medem pelas sondas C3 e L7 do roteiro, no topo. O
  que o código aceita hoje, para conferir contra o medido: `will_reopen` na raiz do aviso,
  valendo `true`, `"true"`, `1`, `"1"`, `"S"` ou `"sim"`; depois dela a leitura pode seguir
  trazendo `cancellation[]` e o `accepted_at` de quem saiu (o pedido não os aceita de volta), e
  no Gestor a corrida segue a mesma, em "Procurando outro entregador". No `429` o log mostra
  `courier.rate_limited path=... retry_after=... remaining=... reset=...`.

## Depois do ensaio

- Anote no PR ou no plano: formato real do link de rastreio, `motivo_id` aceito, se o evento de
  status chegou e com que atraso.
- Os webhooks cadastrados na homologação apontam para o alpha. Para limpar, liste com
  `m._request("GET", "/listarWebhook")` e apague cada um com
  `m._request("DELETE", f"/deletarWebhook/{id}")`.
- Ligar no alpha (decisão do dono): credenciais no painel, `SHOPMAN_COURIER_ADAPTER=
  shopman.shop.adapters.courier_machine` no painel e `fulfillment.courier="auto"` no canal de
  entrega. O spec do repositório nunca carrega o interruptor: com ele e sem credenciais, o
  `check --deploy` do job release reprova com `SHOPMAN_E011` e o deploy para.

## Limites que importam no ensaio

Janela deslizante de 60 s por `api-key`; estourar devolve `429` com `Retry-After`. Na v1:
**3 consultas por minuto por solicitação** em `solicitacaoStatus`. Rodar o passo 3 em laço
apertado estoura; espere 20 s entre consultas da mesma corrida.

## Ensaio de 01/10/2026: o que aconteceu

Credenciais do login Gestor da empresa (painel `cloud.taximachine.com.br`, cargo de
administrador, permissões fixas com API Empresa, Entrega e Webhook; em 13/10/2026 o dono afirmou que
já existe um usuário de API da TaOn, e é ele que a integração deve usar, ver "Quem autentica") e a API Key que o dono tinha em
mãos, lidas de um arquivo fora do repositório. Nenhuma corrida foi aberta.

| Chamada | Ambiente | User-Agent | Resposta |
|---|---|---|---|
| `GET /solicitacaoStatus?id_mch=1` | homologação | `python-requests/2.32.3` | **403, página HTML** |
| `GET /solicitacaoStatus?id_mch=1` | homologação | `curl/8` | 400 JSON `"Chave da API inválida."` |
| `GET /solicitacaoStatus?id_mch=1` | produção | `python-requests/2.32.3` | **403, página HTML** |
| `GET /solicitacaoStatus?id_mch=1` | produção | `curl/8` | 400 JSON código 67 (a corrida 1 não é nossa) |
| `estimate()` (cotação, não cria corrida) | produção | `Shopman/1.0` | `CourierEstimate(value_q=800, minutes=11.0, km=3.43)` em 0,40 s |
| `GET /listarWebhook` | produção | `Shopman/1.0` | `{"webhooks": [], "quantidade_webhooks": 0}` em 0,31 s |

O que isso prova:

1. **A borda da Machine recusa o User-Agent padrão do `requests`**, nos dois ambientes. O adaptador
   passou a mandar `courier_machine.USER_AGENT`; sem isso, toda chamada em produção falharia com 403.
2. **A chave de produção não vale na homologação** ("Chave da API inválida."). A frase "a mesma
   API Key vale nos dois" não se confirmou para esta chave. Ensaiar abrir e cancelar exige uma chave
   de homologação (pedir à Machine) ou uma corrida real em produção, que chama entregador de verdade:
   as duas são decisão do dono.
3. **Credencial, cotação e leitura funcionam em produção.** Faltam provar, sem corrida real:
   abrir, status, detalhes, posição, link de rastreio, cancelar e webhook.
