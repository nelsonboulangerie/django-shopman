# Atendimento por conversa: a versão rival

**A ideia.** Um diário e uma função. O diário é uma lista de linhas que só cresce: o que o cliente disse, o que a loja
fez, o que saiu. `fold(diário)` diz o que ainda se deve ao cliente, e `run` avança até não dever nada. Não há estado de
fluxo. Retomar depois de uma queda é chamar `run` de novo.

**Dois papéis de IA.** Quem **atende** vê, muda e escreve. Quem **confere** lê o sim e revisa o texto, e não tem como
mudar nada. Os dois são a mesma função `(instrução, material, forma) -> JSON`: serve qualquer modelo, sem depender de
chamada de ferramenta. Podem ser o mesmo modelo ou um maior e um menor.

## O turno

1. **Tomar a conversa.** Um turno por vez. Quem acha ocupado sai; quem solta relê o diário, então nada se perde.
2. **Pagar o que ficou.** Mudança sem desfecho é repetida na mesma vaga, e enquanto não houver desfecho nenhuma outra
   começa: poderia ser a mesma. Mensagem não entregue é reenviada.
3. **Ler o sim**, só se há pergunta da loja de pé e ela é a última que o cliente recebeu. O que foi digitado menos de
   4 s depois dela foi escrito sem lê-la, e não responde. Botão (traz o `id`) e dado lacrado, como uma localização (traz
   o tipo), dispensam o relógio e a IA.
   No texto, quem confere aponta *números*: qual mensagem da casa foi respondida, e por qual do cliente. O código os
   compara: "sim" a "quer também um café?" aponta para outra mensagem e não fecha nada.
4. **Conversar.** A IA recebe a conversa e a vista raiz. Numa ida só ela muda o que o cliente pediu e escreve o resto
   (a resposta a "que horas fecha?"). Mudança feita encerra: não há segunda ida para comentar o que a casa já conta.
   Chamada sem todos os argumentos nem chega à loja; volta para a IA com o que falta. Até 5 idas.
5. **Revisar**, só se há texto. Primeiro o código: número, marcador ou link sem fonte. Depois quem confere, que vê
   também o que VAI JUNTO: sabe que o sim ainda não foi dado e que o recibo já conta a mudança. Recusado, só o texto se
   reescreve; a mudança não se repete. Esgotou: sai a frase da casa, e fica um `stuck` para a equipe.
6. **Sair.** Olha a raiz de novo e monta: o que a casa diz, o texto da IA, a pergunta de pé por último.

**O que a casa diz sozinha** (`_house`), sem depender de a IA lembrar:
- o recibo do que foi feito, menos quando um resumo novo vai junto: ele já conta a mudança, e cada fato sai uma vez;
- o bloco que a mudança pôs na raiz: aviso (`sole`), sempre; depois do sim, sem outra pergunta de pé, todos. É assim que
  sai o código para pagar. A raiz de antes fica gravada com a intenção, então nem uma queda o perde;
- a recusa de uma chamada não sai: a IA a lê e explica com o texto dela, revisado. A recusa de um sim sai.

**Turno aberto pela loja** (ficou pronto, a equipe respondeu). Ela escreve no diário o que fez (`did`, com o texto dela) e
chama `run`. Sai como qualquer recibo, sem IA e sem caminho novo.

Antes de cada mudança e do envio, relê o diário: se o cliente escreveu ou uma pessoa assumiu, o rascunho é jogado fora e
o turno recomeça. O que a loja já fez está no diário e não se repete.

## Onde cada exigência é garantida

| # | Garantia | Onde |
|---|---|---|
| 1 | `Answer` nasce num lugar só; a IA que atende só produz `Call`. Exige a pergunta de pé com o mesmo `id` da última entregue e tempo de ter lido | `_read_consent` |
| 2 | Recibo, aviso, código e pergunta entram sem passar pela IA, como a loja escreveu; com bloco `sole`, o texto da IA cai | `_house`, `advance` |
| 3 | Texto da IA só sai com `ok: true`; revisão fora do ar conta como recusa | `_talk`, `_review` |
| 4 | O diário guarda `text` (cliente) e `read` (IA); a IA recebe o nome do fato (`{v0.nome}`), nunca o valor | `_material`, `_transcript` |
| 5 | Intenção gravada antes do ato, e o número dela é a vaga; mensagem gravada antes do envio, e o número dela é a chave | `_act`, `_perform`, `send` |
| 6 | Só existe o que a loja ofereceu naquela vista; nenhum nome de negócio, nenhuma lista de palavras | `_use` |
| 7 | Sim: 1 ida. Mudança: 1. Mudança e pergunta juntas, ou pergunta sozinha: 2. Uma consulta soma 1 | `run` |

Tempo e acerto desta versão **não foram medidos**. Toda resposta da IA começa por `why`, para pensar um pouco: hipótese.

## O que decidi não garantir, e por quê

- **Que a IA leu o sim certo.** O código garante a que pergunta o sim se liga, não que "beleza" era um sim.
- **Entrega única se a queda cai entre o canal aceitar e o diário gravar.** A mensagem sai de novo com a mesma chave;
  canal que não reconhece a chave repete. Repetir uma mensagem é melhor que calar um recibo.
- **O sim cruzado além dos 4 s.** Quem responde ao resumo velho 5 s depois do novo passa. O número é escolha minha.
- **Recibo que o resumo novo não cobre.** Se a mesma ida pergunta algo à equipe, "perguntei à equipe" não sai.
- **Prazo por ida, troca de modelo e retentativa** são do adaptador da IA; esperar o cliente terminar de digitar, da fila.

## O que falta para ligar

Uma tabela (`conversa, id, tipo, dados, hora, chave única`) com posse que vence, e a fila que já existe (`Directive`), que chama
`run` a cada entrada, repete enquanto ele devolve `False` ou levanta erro, e na última tentativa passa `last_try=True`.
Quem assume a conversa grava `hold`; quem devolve, `free`. Os `stuck` alimentam o painel. Aviso e código têm de ser blocos da raiz, o aviso com `sole`.

## O contrato da loja: o que eu mudaria

A vaga idempotente e o `Ask` com `id` fechado são o que permite este núcleo ser pequeno. Ajustes, do maior ao menor:

1. **Recibo e resumo se repetem, e é a loja que escreve os dois.** O recibo deveria dizer se o resumo já o cobre.
2. **`sole` pode calar uma resposta.** "Tem leite? E abre amanhã?": o aviso sai sozinho e o horário some. Eu trocaria por
   "este bloco é uma mensagem à parte": o aviso continua sem frase da IA em volta, e a outra pergunta é respondida.
3. **`rev` precisa de um juiz.** Entre a minha última leitura e o `act` há uma fresta. Só a loja fecha, recusando `rev`
   velha na mesma transação. O contrato não diz que ela faz isso; deveria.
4. **`missing` tem de ser `Block`,** com `read`; e `facts`, dizer se o valor é pessoal (assumi que sempre pode ser).
5. **Uma oferta que só abre depois de outra** não cabe no mesmo lote.
