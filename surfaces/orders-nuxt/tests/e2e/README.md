# E2E do Gestor (Playwright)

Backend-independentes: mock backend leve (`mockBackend.mjs`, sessão autenticada **e
autorizada** + uma fila + o detalhe de cada pedido dela) + o app (build de produção em
`baseURL '/'`). `npm run test:e2e`; roda no `surfaces-gate.yml` (job `orders-nuxt`).
Portas: `ORDERS_E2E_PORT` (app, padrão 3004) e `MOCK_PORT` (mock, padrão 8796).

A sessão do mock precisa de `authorized: true`: sem ele o app abre em "Seu acesso não
inclui o Gestor de pedidos" e nenhum teste daqui alcança o Gestor (o `board.spec.ts`
confere que a recusa NÃO aparece).

## Coberto

- **`board.spec.ts`** — o mock devolve sessão de operador autenticada (sem lock) + uma
  fila com um card; o Gestor passa dos gates (login/lock) e renderiza o card com cliente,
  itens e total.
- **`overlap.spec.ts`**: a trava da sobreposição (dono, 07/11/2026). Todas as telas do
  Gestor, e o detalhe do pedido aberto da fila (com anterior e próximo), em 1440, 1360,
  1280, 1024, 768 e 390 px: nada visível se desenha por cima de outra coisa visível
  (`expectNoOperatorOverlap` do kit). Os refs do mock têm a forma real (`WEB-20260625-0008`,
  `IFOOD-260914-1515`): o "BLOCKED" de antes passava da coluna de 80 px da fila.
- **`clippedText.spec.ts`**: a sonda de texto cortado (#2377). Nas telas da trava da sobreposição e no
  detalhe de dois pedidos, mede cada tela em 375 e 1024 px com `findClippedText` e a régua da casa (`violatesHouseRule`, do kit): aviso e
  título nunca se cortam, coluna esmagada nunca passa, e o resto só passa cortado com o texto inteiro
  no `title`. Texto cortado que ninguém declarou reprova; o que corta hoje fica em `KNOWN`, com a issue
  que o conserta, e a entrada que deixou de cortar reprova até sair da lista. Para levantar os achados
  com o recorte de cada um: `CLIPPED_TEXT_EVIDENCE=<pasta>` (não reprova).
- **`phoneJourneys.spec.ts`**: as jornadas do Gestor no celular (#3825), em 375 px com toque, pelos
  controles do celular (o menu do operador, a barra de seções, a lupa, o detalhe e a barra de baixo),
  no cenário `mockJourneys.mjs` (cookie `e2e_journey=on`). W1 anda a fila do lote de hoje até a vaga
  paga, etapa por etapa (`POST /e2e/journey/w1?stage=` é o que acontece fora do Gestor); J2 recusa pelo
  detalhe lendo o destino do dinheiro; N7 busca pela lupa o Pix recolhido; J7 acha no Histórico o pedido
  de ontem ampliando o período; Postos cria o posto pelo formulário. O cenário segue a projeção de hoje
  do servidor, inclusive no que ela erra: o que quebra fica em `KNOWN`, com a issue e a prova de que a
  quebra vista é a declarada, e a entrada que deixou de quebrar reprova até sair da lista. A quebra do
  servidor (#5185) não esconde outra: o passo roda de novo com o cenário consertado
  (`POST /e2e/journey/server?queued_awaits_pix=false`) e tem de passar. Para ler cada
  passo como o leitor de tela lê: `JOURNEY_ARIA_DIR=<pasta>` (não reprova).
- **`resilience.spec.ts`** — `<OfflineBanner>` (kit) aparece ao cair a rede e some ao voltar.
- **`promiseResolve.spec.ts`**: o diálogo "Resolver" da promessa em risco (WP-G08). O
  cookie `e2e_promise=risk` põe na fila do mock um pedido com a promessa em risco
  (`promise.actions` com a ação `resolve`) e liga a leitura do diálogo
  (`orders/<ref>/promise-resolution/`, as quatro famílias de escolha), a prévia e a
  gravação da edição. Abre pelo cartão, pela Fila e pelo detalhe; marca cada escolha e
  confere a mensagem e o botão que conclui; tira o item, cancela, recebe o 409; e, em
  375 px, confere que nada passa da largura e que o botão que conclui fica à vista.
- **`courierCall.spec.ts`**: o cartão Pronto e o detalhe do pedido abrem o MESMO sheet
  de chamar das Entregas (#2876). O cookie `e2e_call=on` põe A47 e C03 prontos na Saída
  (a contagem leve diz que dá para chamar os dois) e o painel do entregador no detalhe
  de A47; `GET/DELETE /e2e/call/` devolvem e zeram as chamadas recebidas. Confere a
  faixa "Aguardando entregador" em "A coletar", o companheiro da sugestão marcado, a
  chamada da corrida com os dois, o "Chamar só A47", o `#courier-call` e o Voltar.

## Fora daqui (Django real — reviewer local)

Com Django de verdade, login, PIN e pedido nascido pela loja: a suíte de operador,
`tests/operator/` (`npm run test:operator`; como subir a pilha em `tests/operator/README.md`).


- **Login efetivo** + sessão cross-subdomínio `.boulangerie`.
- **Trava do operador** — PIN/crachá na antessala de uma estação provisionada.
- **Ações** (confirmar/avançar/recusar/atribuir) + SSE realtime + catálogo/expositores.
