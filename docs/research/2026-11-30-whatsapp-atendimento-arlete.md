# WhatsApp, 30/11/2026: por que a Arlete esperou

Pedido do dono: "é necessário investigar a causa do problema!". Investigação só de
leitura, no ManyChat (Caixa de Entrada, histórico das conversas e regra) e no código.
Nada foi alterado, enviado, fechado ou atribuído.

## Conclusão

**A Concierge não causou a espera.** A regra de observação existe desde antes de 23/11,
tem uma única ação (Solicitação externa) e não marca conversa como lida: a conversa da
Maiara recebeu às 17h33 o mesmo Default Reply e a mesma regra e continuou **não lida**.

**A causa provável é humana/operacional:** a Caixa de Entrada ficou sem resposta de
14h11 a 15h40 e de 15h43 a 16h09. Na janela de 15h40, quem atendeu respondeu a Carol
(última mensagem 15h05) e saiu sem responder a Arlete (última mensagem 15h32), que já
esperava desde 15h02. A equipe respondeu depois: "Geralmente vamos abrindo por ordem
de mensagens".

**Grau de certeza:** alto para "não foi a Concierge"; médio para a causa operacional
(o ManyChat não registra quem abriu a conversa nem quando, então a ausência é inferida
pelas respostas enviadas, não medida).

## Linha do tempo medida (histórico da conversa no ManyChat)

| Hora | Evento |
| --- | --- |
| 15h02 | Arlete: "Olá meninas" e "Tem baguete tradicional e fendi?". Default Reply manda o aviso de "grande volume" e abre um atraso inteligente até 01/12 15h02 |
| 15h05 | Carol escreve (outra cliente) |
| 15h32 | Arlete: "Olá tem alguém pra me atender?" |
| 15h40 a 15h43 | Equipe responde a Carol (5 mensagens) |
| 15h44, 15h45 | Arlete: "Olá" e um áudio |
| 15h51 | Arlete: "Por favor, responda quem está abrindo minhas mensagens" |
| **16h09** | **Primeira resposta da equipe à Arlete** ("Acabei de ver aqui, desculpe o transtorno") |
| 16h38, 16h50 | Equipe responde de novo; a automação fica pausada na conversa |

Duas correções ao relato inicial: a espera até a primeira resposta foi de **1h07**
(15h02 a 16h09), não 1h40; e o "Por favor, responda..." foi às **15h51**, não 16h44 (às
16h44 ela mandou um áudio).

Cada mensagem dela disparou o "WhatsApp Default Reply", a troca da tag
`concierge_observe_ingress_v1` e a regra "Concierge · observação · clientes". O áudio
de 15h45 trocou a tag mas não disparou a regra (limite de 30 s por contato,
documentado no guia). Nenhum evento de conversa fechada, atribuição ou leitura aparece.

## Hipóteses

1. **A regra ou o Default Reply marca a conversa como lida ou troca a prévia por "...":
   derrubada.**
   - A conversa da Maiara (entrada às 17h33, com Default Reply, troca de tag e regra
     disparados no mesmo segundo) seguia `lc_thread_read=false` no estado da Caixa de
     Entrada, antes e depois desta investigação.
   - A regra tem um gatilho ("Tag aplicada: concierge_observe_ingress_v1") e uma única
     ação ("Solicitação externa" para `api.boulangerie.com.br/.../concierge/...`), sem
     ação de Inbox, atribuição ou mensagem. Print em
     [2026-11-30-whatsapp-atendimento-arlete-regra.jpg](2026-11-30-whatsapp-atendimento-arlete-regra.jpg).
   - A prévia "..." aparece quando a última mensagem é mídia: a da Arlete era uma
     figurinha (16h58), a da Magali uma imagem, a da Lilian um arquivo. Conversas cuja
     última mensagem é texto mostram o texto, com ou sem a regra.
   - Marcar como lida é uma chamada própria da Caixa de Entrada
     (`/im/markThreadAsRead`), separada de carregar mensagens; não há caminho para uma
     regra acioná-la.
   - Isso também cumpre, na produção, o item 5 do ensaio de homologação de
     `docs/guides/concierge-supervised-improvement.md` ("a conversa continua Open e não
     lida"): a da Maiara continuou aberta e não lida depois da regra.

2. **Alguma automação marca as mensagens como lidas no WhatsApp (tiques azuis):
   não provada nem derrubada, e não é da Concierge.** O ManyChat não documenta quando
   envia confirmação de leitura ao WhatsApp. Os candidatos são o Default Reply (que roda
   em toda mensagem desde antes da Concierge, inclusive na conversa da Arlete de 27/11)
   ou a abertura da conversa por alguém da equipe. A regra só faz uma Solicitação
   externa, que não fala com o WhatsApp. Separar os dois exigiria um teste com o celular
   do dono (mensagem, olhar os tiques antes de abrir a Caixa de Entrada), que só se faz
   com a palavra dele.

3. **Ordenação, filtro ou atribuição da Caixa de Entrada: contribui, não explica
   sozinho.**
   - Há 7.506 conversas abertas; 5.660 atribuídas à conta compartilhada "Nelson
     Boulangerie" e 1.806 sem atribuição. Quase nenhuma conversa é fechada (515 de 8.021), então a lista
     "Conversas Abertas" não serve de fila.
   - A Arlete já estava atribuída à conta compartilhada desde atendimentos anteriores.
     Quem trabalha pelo filtro "Não atribuído" não a vê; quem trabalha logado na conta
     compartilhada a vê em "Atribuídas a mim".
   - A escolha das 15h40 (Carol, última mensagem 15h05, antes da Arlete, última mensagem
     15h32) é coerente com "abrir por ordem de mensagens" com a ordenação "mais antigas
     primeiro": quem insiste volta para o fim da fila a cada mensagem nova. Não consegui
     ver qual ordenação a equipe usa (é preferência de cada login).

4. **Volume, sem defeito de sistema: provável, mas era pouco volume.** Primeira
   resposta (do aviso de "grande volume" até a primeira resposta humana), medida nas
   conversas de WhatsApp da semana:

   | Dia | Conversas | Mediana | Maior | ≥ 60 min |
   | --- | --- | --- | --- | --- |
   | 23/11 | 15 | 14 min | 994 min | 4 |
   | 24/11 | 8 | 18 min | 89 min | 1 |
   | 25/11 | 10 | 71 min | 2.753 min | 6 |
   | 26/11 | 17 | 19 min | 905 min | 1 |
   | 27/11 | 12 | 11 min | 46 min | 0 |
   | 28/11 | 11 | 32 min | 2.417 min | 2 |
   | 30/11 | 8 | 34 min | 67 min (Arlete) | 1 |

   A regra de observação disparou todos os dias da semana (33 a 41 vezes por dia útil),
   então ela é constante nos dias bons e nos ruins. Esperas de mais de uma hora são
   recorrentes (14 casos na semana). O dia 30/11 teve pouco volume: 8 conversas novas.
   A espera veio de ninguém olhar a Caixa de Entrada por longos intervalos, não de
   excesso de conversas.

## O que proponho (para o dono decidir)

A causa não está no nosso código, então não há correção de código. O que reduz a
chance de repetir:

1. **Fila pela espera, não pela última mensagem.** Combinar com a equipe uma ordenação
   e um filtro únicos (por exemplo, "Não lidas" + mais antigas primeiro) e responder a
   quem insiste antes, não depois.
2. **Fechar a conversa ao terminar o atendimento** ("Enviar e Fechar"). Com 7.506
   conversas abertas, "Conversas Abertas" não diz quem está esperando; fechada, a
   conversa reabre sozinha quando a cliente escreve, e a fila passa a ser real.
3. **Aviso de espera longa.** Hoje ninguém é avisado quando uma cliente passa de, por
   exemplo, 20 minutos sem resposta. Isso pode ser uma regra do ManyChat (notificar a
   equipe) ou um aviso nosso; é decisão de produto, não foi feito (#3790).
4. **Tiques azuis:** se o dono autorizar, teste com o contato dele para saber se é o
   Default Reply que marca como lida. Se for, a cliente vê "lida" sem ninguém ter lido,
   o que piora a percepção de abandono; aí vale avaliar com o ManyChat (#3789).

A Concierge pode continuar observando: nada aqui pede desligá-la.

## Como foi medido

- Caixa de Entrada do ManyChat (`app.manychat.com/fb486126`), logado no Chrome do
  dono, só leitura: estado da lista de conversas (`lc_thread_read`, último evento,
  atribuição, contadores) e histórico de eventos das conversas pelo mesmo endpoint de
  leitura que a tela usa (`/im/loadMessages`). Nenhuma conversa não lida foi aberta; a
  da Maiara continuou não lida depois das leituras.
- Regra "Concierge · observação · clientes" aberta em modo de visualização, sem salvar.
- Código: do nosso lado só existem `send_text`, o campo de handoff e o `sendFlow` das
  notificações; nada fecha nem marca conversa como lida.
- Limites: o ManyChat não registra quem abriu uma conversa nem a ordenação usada por
  cada login; a ausência da equipe é inferida pelas respostas enviadas. A tabela da
  semana usa só conversas de WhatsApp com atividade desde 23/11 (87 contatos).
