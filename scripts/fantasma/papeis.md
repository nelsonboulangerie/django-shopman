# Papéis do cliente fantasma (fase 1: só a loja)

## A ordem do explorador

1. Entre na loja como a pessoa do papel, com o aparelho dele. Não conheça o código nem o seed.
2. Procure o que **confunde**, o que **trava** e o que **deixa sem saída** (princípios O1 a O6 de
   `docs/reference/principios-omotenashi-kaizen.md`). Pergunte em cada tela: a pessoa entende
   na hora? sabe o que fazer? tem saída?
3. Registre **só o que viu**, com passo a passo que outra pessoa reproduz do zero e a captura da
   tela. Sem hipótese de causa, sem sugestão de código, sem corrigir nada.
4. Dado novo gerado por você (pedido, telefone) é descartável: a pilha some no fim.
5. Perguntou-se "isso está errado?" e não deu para responder com o que a tela diz: não é achado.
   Confira o resto da tela antes de registrar (ex.: o histórico do pedido mostra a hora do
   registro, não a da retirada).

Gravidade: `quebra` (não dá para seguir ou o resultado está errado), `confunde` (dá para seguir,
mas a pessoa hesita ou entende errado), `detalhe` (arestas). `principio`: `O1` a `O6` ou vazio.

## Os seis papéis

1. **Cliente com pressa no celular quer retirar hoje.** 375 px. Objetivo: do cardápio ao pedido
   com Pix, retirada ainda hoje, no menor número de toques. Observar: se o item pronto agora se
   distingue do que só fica pronto mais tarde; entrada (WhatsApp ou SMS); horários de retirada;
   o que a tela de pagamento promete e o prazo.
2. **Encomenda para amanhã de manhã.** 1366 px. Objetivo: pedir para retirar amanhã cedo um item
   marcado "Disponível amanhã" ou "Encomendar para amanhã". Observar: o aviso de que não é para
   hoje, a escolha de data e horário, o resumo antes de enviar.
3. **Erra o CEP e tenta entrega.** 375 px. Objetivo: escolher entrega com CEP errado, incompleto
   e fora da área, e depois corrigir. Observar: a mensagem de erro diz o que fazer? sobra saída
   para retirada? a taxa aparece antes do pagamento?
4. **Volta à sacola depois de entrar.** 375 px. Objetivo: montar a sacola sem conta, entrar no
   meio do caminho, sair e voltar mais tarde. Observar: a sacola sobrevive à entrada? os
   valores e promoções batem nas duas telas? o prazo de guarda é claro?
5. **Procura algo que não existe.** 1366 px. Objetivo: buscar um produto fora do cardápio, um
   com erro de digitação e um indisponível. Observar: a busca vazia deixa saída (limpar,
   sugestão, falar com a loja)? "Não disponível agora" oferece alternativa ou "Me avise"?

6. **Chega com a loja fechada.** 1366 px. Objetivo: tentar pedir para agora fora do horário (ou
   no domingo ou feriado) e seguir até onde der. Observar: a tela diz quando a loja abre? oferece
   encomendar para a próxima abertura? o que já está no carrinho sobrevive? Se a loja estiver
   aberta no momento da volta, registre isso e explore o que só aparece com ela aberta.

A pilha usa o horário real da loja: o que a tela mostra depende da hora. Anote em cada achado a
**hora local** em que viu, no primeiro item de `passos`.

Toda volta usa **um** papel por vez, com tempo máximo combinado na tarefa (a rodada de prova
usou 10 minutos).

## Os papéis da fase 2 (dentro do alpha, sem tela; DEV-2026-280)

7. **Operador no balcão.** Abre o caixa, vende um item no PDV com dinheiro e retirada, confirma e leva o
   pedido até pronto pelo Gestor. Conferência `operador_venda_balcao`.
8. **Evento do Watchman.** Um webhook de mentira calado há 30 dias tem de abrir o aviso e fechar com o 2xx
   (`watchman_webhook_calado`); com o relógio adiantado, o `maintenance_worker` parado tem de abrir o aviso
   (`watchman_worker_parado`).

Os dois rodam pelo comando `fantasma_alpha`, numa transação desfeita (README, "Fase 2").

