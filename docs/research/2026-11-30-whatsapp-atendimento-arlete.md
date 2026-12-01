# WhatsApp, 30/11/2026: por que a Arlete esperou

Pedido do dono: "é necessário investigar a causa do problema!". Investigação só de
leitura, no ManyChat (Caixa de Entrada, histórico das conversas e regra) e no código.
Nada foi alterado, fechado ou atribuído. A única escrita foi o teste dos tiques azuis,
autorizado pelo dono, com duas mensagens do WhatsApp dele (seção "Teste dos tiques
azuis").

## Conclusão

**A Concierge não causou a espera.** A regra de observação existe desde antes de 23/11,
tem uma única ação (Solicitação externa) e não marca conversa como lida: a conversa da
Maiara recebeu às 17h33 o mesmo Default Reply e a mesma regra e continuou **não lida**.

**A causa provável é humana/operacional:** a Caixa de Entrada ficou sem resposta de
14h11 a 15h40 e de 15h43 a 16h09. Na janela de 15h40, quem atendeu respondeu a Carol
(última mensagem 15h05) e saiu sem responder a Arlete (última mensagem 15h32), que já
esperava desde 15h02. A equipe respondeu depois: "Geralmente vamos abrindo por ordem
de mensagens".

**Os tiques azuis que a cliente viu não querem dizer que alguém leu.** Testado com o
WhatsApp do dono: a mensagem fica com tiques azuis em segundos, sem ninguém abrir a
conversa e sem a regra da Concierge rodar, enquanto a Caixa de Entrada do ManyChat
segue mostrando a conversa como não lida. A cliente que espera vê "lida e ignorada"
mesmo quando ninguém viu.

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
   confirmada, e não é a Concierge.** Ver "Teste dos tiques azuis" abaixo. O ManyChat
   manda a confirmação de leitura ao WhatsApp assim que recebe a mensagem (com o
   Default Reply rodando, como roda em toda mensagem desde antes da Concierge). Por
   isso a Arlete viu as mensagens "abertas" às 15h51 sem que ninguém da equipe tivesse
   aberto a conversa. Não dá para separar se é o recebimento em si ou o Default Reply
   sem desligar o Default Reply, o que não foi feito.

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
4. **Tiques azuis (testado):** a cliente vê "lida" sem ninguém ter lido, o que
   piora a percepção de abandono. Não achei opção no ManyChat para não mandar a
   confirmação de leitura; vale perguntar ao suporte do ManyChat (#3790). Enquanto
   isso, o aviso automático de "grande volume" é o que a cliente tem; ele poderia
   dizer que a mensagem chegou e ainda não foi vista pela equipe.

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

## Teste dos tiques azuis (30/11, 18h19 e 18h20, autorizado pelo dono)

Duas mensagens do WhatsApp do dono para o WhatsApp da loja ("Teste técnico do Pablo...
Pode ignorar"). Ao mesmo tempo, leitura do estado da conversa na Caixa de Entrada do
ManyChat pelo mesmo endpoint da tela, sem abrir a conversa.

| | Mensagem 1 (18h19m47s) | Mensagem 2 (18h20m37s) |
| --- | --- | --- |
| Automações no ManyChat | Default Reply, troca de tag, regra da Concierge | só o Default Reply (a regra não disparou) |
| Resposta enviada | sim: a Concierge respondeu ao dono (18h19m53s) e marcou `concierge_handoff=1` | nenhuma |
| Tiques no WhatsApp do dono | azuis | cinza logo após o envio, **azuis em até 10 s** |
| Conversa na Caixa de Entrada | não lida (`lc_thread_read=false`) | não lida (`lc_thread_read=false`), ninguém abriu |

A mensagem 2 é a prova limpa: nada respondeu, a regra da Concierge não rodou, ninguém
abriu a conversa, e os tiques ficaram azuis. A confirmação de leitura sai do lado do
ManyChat no recebimento.

Efeitos do teste que ficaram no ar, todos no contato do dono: a conversa dele aparece
não lida na Caixa de Entrada com as duas mensagens de teste, e o campo
`concierge_handoff` dele ficou em `1` (gravado pelo nosso servidor). A resposta da
Concierge ao dono é coerente com a regra "a Concierge responde só ao dono"; a
coordenação mediu 0 respostas a clientes.

## Aviso de espera de 10 minutos (montado em 30/11, 19h00 a 19h35)

Decisão do dono sobre a #3790: "opção 3, as duas!" (fila por quem espera há mais tempo
e aviso quando alguém passa de 10 minutos), e "Pode montar. De maneira segura!",
confirmado por ele nesta sessão ("Sim, pode").

**Ordenação por espera: o ManyChat não tem.** O "Classificar" da Caixa de Entrada só
oferece "Mais recentes" e "Mais antigos", os dois pela última mensagem; o "+ Filtro"
não tem tempo de espera. O mais próximo é a equipe trabalhar com **"Não lidas" + "Mais
antigos"**, escolha que fica no login de cada um (o login compartilhado da equipe,
não o do dono). Fica na #3805.

**Aviso: montado e testado.** Três peças, sem nenhuma mensagem nova para cliente:

| Peça | O que faz |
| --- | --- |
| Tag técnica `aguardando_equipe_v1` | Marca "chegou mensagem de cliente" |
| WhatsApp Default Reply, blocos "Ações #7" (primeira mensagem) e "Ações #9" (mensagens seguintes) | Além do que já faziam, removem e reaplicam a tag acima. Nada mais mudou no fluxo; a troca de tag da Concierge ficou intacta |
| Regra "Aviso à equipe: espera de 10 min" (nova, ativa) | Tag `aguardando_equipe_v1` aplicada, qualquer número de vezes → inicia a automação abaixo |
| Automação "Aviso à equipe: cliente esperando 10 min" (nova) | Atraso de 10 min → condição "hora atual entre 09:00 e 18:00, seg a sáb" (o mesmo horário do Default Reply) → "Notificar responsáveis" para toda a equipe: "{Nome} está esperando resposta no WhatsApp há 10 minutos.", com o botão "Abrir na Caixa de Entrada" |

Prints: [regra](2026-11-30-whatsapp-aviso-10min-regra.jpg),
[automação](2026-11-30-whatsapp-aviso-10min-fluxo.jpg). O estado anterior do Default
Reply está descrito nas notas da coordenação (`default-reply-antes-30-11.md`) e no
"Histórico de versões" do próprio ManyChat.

**Testes no contato do dono** (ele autorizou; a tag foi aplicada à mão, porque o contato
dele segue o ramo próprio do Default Reply e não o de clientes):

| Teste | O que se fez | Resultado |
| --- | --- | --- |
| A, sem resposta | tag aplicada às 19h03m50s | 19h13m50s: evento `notify_admin_lc` na conversa ("🔔 Pablo Valentini está esperando resposta no WhatsApp há 10 minutos.") e e-mail "Manychat Admin Notify" no Gmail do dono |
| B, com resposta | tag reaplicada às 19h14m36s, resposta da equipe pela Caixa de Entrada às 19h14m46s | o ManyChat pausou as automações da conversa (`seq_paused_temporarily`) e **nenhum aviso saiu** às 19h24m36s; nenhum e-mail novo |

O teste B mostra que a resposta da equipe cancela o aviso: a pausa de 30 minutos que o
ManyChat aplica quando um agente responde também descarta o passo atrasado.

**O que não foi provado:** o caminho completo com uma cliente real (mensagem → Default
Reply → tag → regra → aviso). A publicação foi às 19h33, fora do horário, então o
primeiro aviso real sai a partir das 9h de 01/12 (conferência na #3806). Também não foi provado se o push no
app do ManyChat chega aos celulares da equipe: a configuração "Ação Notificar
responsáveis" tem push ligado, mas só o e-mail foi conferido. Se o aviso atrapalhar, ele
se desliga num gesto: desligar a regra "Aviso à equipe: espera de 10 min".

Limite conhecido: a cliente que manda várias mensagens antes de ser atendida gera um
aviso por mensagem (o Default Reply roda a cada uma). Pela regra da casa (limite de 30 s
por contato), mensagens em sequência curta contam uma vez só.
