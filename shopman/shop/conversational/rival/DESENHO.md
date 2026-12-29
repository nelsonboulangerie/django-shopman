# Atendimento por conversa: a versão rival

**A ideia.** Um diário e uma função. O diário é uma lista de linhas que só cresce: o que o cliente disse, o que a loja
fez, o que saiu. `fold(diário)` diz o que ainda se deve ao cliente, e `run` avança até não dever nada. Não há sessão,
fase, intenção nem estado de fluxo. Retomar depois de uma queda é chamar `run` de novo.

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
   No texto, quem confere aponta *números*: a que mensagem da casa o cliente respondeu, e com qual mensagem dele.
   O código compara os números. "Sim" a "quer também um café?" aponta para outra mensagem e não fecha nada.
4. **Conversar.** A IA recebe a conversa e a vista raiz. Devolve ofertas para usar (até 6 idas) ou a resposta. Se a
   mudança deu certo e a IA disse que o texto da loja basta (`finish`), não há outra ida nem texto a revisar.
5. **Revisar.** Primeiro o código: número, marcador ou link sem fonte volta para a IA. Depois quem confere, com o mesmo
   material. Recusado, a IA reescreve sabendo por quê. Esgotou: sai a frase da casa, e fica um `stuck` para a equipe.
6. **Sair.** Olha a raiz de novo: a pergunta que vale é a que está de pé agora, e é sempre a última coisa da mensagem.
   Antes dela, o que a loja fez, o texto da IA e os blocos pedidos. Grava no diário e só então envia.

**Turno aberto pela loja.** O pedido ficou pronto, a equipe respondeu: a loja escreve no diário o que fez (`did`, com o
texto dela) e chama `run`. Sai como qualquer recibo, sem IA. Não é um caminho novo: é o mesmo "recibo que falta contar".

Antes de cada mudança e do envio, relê o diário: se o cliente escreveu ou uma pessoa assumiu, o rascunho é jogado fora e
o turno recomeça. O que a loja já fez está no diário e não se repete.

## Onde cada exigência é garantida

| # | Garantia | Onde |
|---|---|---|
| 1 | `Answer` nasce num lugar só; a IA que atende só produz `Call`. Exige a pergunta de pé com o mesmo `id` da última entregue e tempo de ter lido | `_read_consent` |
| 2 | Recibo e pergunta entram sem passar pela IA, do jeito que a loja escreveu; com bloco `sole`, o texto da IA cai | `reply` |
| 3 | Texto da IA só sai com `ok: true`; revisão fora do ar conta como recusa | `_talk`, `_review` |
| 4 | O diário guarda `text` (cliente) e `read` (IA); a IA recebe o nome do fato (`{v0.nome}`), nunca o valor | `_material`, `_transcript` |
| 5 | Intenção gravada antes do ato, e o número dela é a vaga; mensagem gravada antes do envio, e o número dela é a chave | `_act`, `_perform`, `reply` |
| 6 | Só existe o que a loja ofereceu naquela vista; nenhum nome de negócio, nenhuma lista de palavras | `_use` |
| 7 | Um "sim" custa 1 ida à IA; uma mudança simples, 1 ou 2; pergunta respondida pela raiz, 2; com uma consulta, 3 | `run` |

O tempo **não foi medido** (sem IA paga). O que está provado é o número de idas; os 10 s dependem do modelo.

## O que decidi não garantir, e por quê

- **Que a IA leu o sim certo.** O código garante a que pergunta o sim se liga, não que "beleza" era um sim. Lista de
  palavras seria pior. Na dúvida ela aponta 0, e o cliente só precisa confirmar de novo.
- **Que a pessoa leu.** Conta a mensagem que o canal aceitou. Se o canal avisa entrega, o adaptador grava `sent` só aí.
- **Entrega única se a queda cai entre o canal aceitar e o diário gravar.** A mensagem sai de novo com a mesma chave;
  canal que não reconhece a chave repete. Repetir uma mensagem é melhor que calar um recibo.
- **Esperar o cliente terminar de digitar.** Fica com a fila (2 a 3 s de atraso). Sem isso nada quebra, só se gasta IA.
- **O sim cruzado além dos 4 s.** Quem responde ao resumo velho 5 s depois do novo passa pelo relógio. Subir o limite
  recusa quem lê rápido. O número é escolha minha, não medida.
- **Prazo por ida, troca de modelo e retentativa da IA.** São do adaptador da IA. Para o turno, falha é resposta vazia.
  Quem confere tem de pensar antes de responder: sem isso, o treino passou de 2 para 6 a 11 erros graves.

## O que falta para ligar

Uma tabela (`conversa, id, tipo, dados, hora, chave única`) com posse que vence, e a fila que já existe (`Directive`), que chama
`run` a cada entrada, repete enquanto ele devolve `False` ou levanta erro, e na última tentativa passa `last_try=True`.
Quem assume a conversa grava `hold`; quem devolve, `free`. Os `stuck` alimentam o painel da equipe.

## O contrato da loja: o que eu mudaria

`look` e `act` estão certos, e a vaga idempotente e o `Ask` com `id` fechado são o que permite este núcleo ser pequeno.
Cinco ajustes, do mais importante ao menor:

1. **`sole` pode calar uma resposta.** "Tem leite? E abre amanhã?": o aviso sai sozinho e o horário some. Eu trocaria por
   "este bloco é uma mensagem à parte": o aviso continua sem frase da IA em volta, e a outra pergunta é respondida.
2. **`rev` precisa de um juiz.** Entre a minha última leitura e o `act` há uma fresta. Só a loja fecha, recusando `rev`
   velha na mesma transação. O contrato não diz que ela faz isso; deveria.
3. **`missing` tem de ser `Block`.** É o único texto da loja sem `read`; se levar algo pessoal, chega à IA no histórico.
4. **`facts` tem de dizer se o valor é pessoal.** Assumi que todos podem ser, e a IA só vê os nomes: preço que ela precise
   comparar tem de estar em `read`.
5. **`args` não diz o que é obrigatório,** e uma oferta que só abre depois de outra não cabe no mesmo lote.
