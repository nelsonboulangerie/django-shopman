# Quando algo cair: o que a equipe faz

Para quem está no balcão, na Cozinha ou no Gestor. Uma folha: imprima e deixe perto do caixa.
Enquanto só o balcão vende, pule as linhas de loja online, iFood e WhatsApp.

**Quem chamar:** Pablo. Se ele não atender: ______________________ (telefone: ______________).

## Três regras que valem sempre

1. **Atenda o cliente que está na frente.** Dinheiro e maquininha funcionam sem o sistema.
2. **Não refaça uma venda na dúvida.** Primeiro procure por ela nas últimas vendas, pelo valor e pela hora.
3. **Anote a hora e o que apareceu na tela.** Uma foto do dispositivo basta.

## O que fazer agora

| O que você vê | Faça já | Não faça | Quando voltar |
|---|---|---|---|
| **"Sem conexão"** no PDV | Ligue o dispositivo na internet do celular. Sem internet nenhuma, venda no papel (abaixo) | Não prometa nota na hora | Lance cada venda do papel no PDV, uma vez só, e confira a gaveta |
| **Todas as telas com erro** | Espere 2 minutos: quase sempre volta sozinho. Não voltou: papel, e chame | Não fique repetindo a venda | Procure cada venda duvidosa antes de lançar de novo |
| **Telas lentas ou que não mudam sozinhas** | Atualize a página e continue vendendo. Confira no Gestor as encomendas de agora | Não saia da sua conta: entrar de novo pode falhar | Nada a fazer |
| **O Pix não aparece para o cliente** | Receba em dinheiro ou na maquininha, no mesmo pedido | Não peça Pix para outra chave: o sistema não vê esse dinheiro | Nada a fazer |
| **O cliente pagou o Pix e a tela não muda** | Espere 1 minuto. Confira a entrada no aplicativo do banco da casa. Entrou: entregue, e chame com o número do pedido | Não peça para pagar de novo. O comprovante no celular do cliente não basta | Confira se o pedido ficou como pago |
| **"A resposta demorou demais" ao fechar a venda** | Procure a venda nas últimas vendas. Está lá: entregue e siga | Não feche a mesma venda outra vez | A nota sai sozinha em até 1 hora |
| **A nota não saiu** | Venda normalmente. Diga ao cliente que a nota sai em seguida | Não cancele a venda por causa da nota | Depois de 1 hora, abra o pedido e toque em **Reprocessar NFC-e**. Falhou de novo: chame |
| **A Cozinha não recebeu uma encomenda de hoje** | No Gestor, abra o pedido e toque em **Iniciar preparo**. Confirme com a Cozinha que chegou | Não crie outro pedido | Nada a fazer |
| **Não chega pedido do iFood** | Aceite pelo Portal do Parceiro em até 8 minutos e faça pelo papel. Chame | Não ignore o Gestor: o mesmo pedido pode entrar depois | Confira pedido por pedido, para não produzir em dobro |
| **O WhatsApp não envia** | Ligue para quem tem pedido pronto. O telefone está no pedido | Não reenvie sem conferir | No Gestor, veja os avisos que não foram enviados |

## Sem internet na loja, a rua continua pedindo

Loja online, iFood e WhatsApp seguem recebendo pedidos mesmo com a loja sem internet. Pelo celular, abra o Gestor, vá em
**Canais** e pause os três. O iFood também pode ser pausado no Portal do Parceiro. Reabra quando a internet voltar.

## Venda no papel

Para cada venda, uma linha: **hora, itens e quantidades, valor, forma de pagamento, nome de quem vendeu**.
Se o cliente quiser nota, anote também o CPF e o e-mail. O dinheiro vai para a gaveta como sempre.

## Todo dia, antes de abrir

No Gestor, olhe a lista de encomendas do dia e confira com a Cozinha se todas estão lá.

---

Para quem cuida do sistema: a causa e o conserto de cada queda estão em
[Redis fora](redis-fora.md), [banco lento ou fora](postgres-lento.md), [worker parado](directive-worker-parado.md),
[nota fiscal](ativar-focus-nfe.md) e [pedido remoto preso](pedido-remoto-preso.md). A sequência da virada está em
[go-live-cutover](go-live-cutover.md).
