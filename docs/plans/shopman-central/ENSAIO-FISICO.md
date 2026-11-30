# Ensaio físico da instalação única "Nelson · Shopman"

**Para quê.** O relatório de 30/11/2026 (§5) põe o ensaio em Android e iPhone físicos
como condição para migrar a instalação atual. A bancada (Playwright, Chromium emulando
desktop e Pixel 7) provou o que dava; este roteiro é o que só um dispositivo de verdade
prova. Issue: #3797. Decisão: [ADR-052](../../decisions/adr-052-suite-numa-instalacao-caminhos-por-app.md).

**Onde.** Num ambiente com `sistema.` de pé ao lado dos subdomínios antigos (pista
dupla, ADR-052 §6). Subir esse ambiente é mudança do ar: só com a palavra do dono.

**Quem e com o quê.** Um Android (Chrome) e um iPhone (Safari), cada um com:
um usuário de **caixa** (só PDV) e um de **gerente** (Central, PDV e Gestor). Para cada
passo, anote na tabela do fim: dispositivo, versão do sistema, navegador, resultado
(passou / falhou / diferente do esperado) e o que se viu.

## 1. Instalar e abrir pelo ícone

| # | Passo | O que conferir |
|---|---|---|
| 1.1 | Abrir `https://sistema.boulangerie.com.br/` e entrar como gerente | Abre a **Central** |
| 1.2 | Android: menu ⋮ › Instalar app. iPhone: Compartilhar › Adicionar à Tela de Início | O nome proposto é **Nelson · Shopman** e o ícone é o **✦ creme sobre grafite** |
| 1.3 | Conferir o ícone na tela inicial | Android: recorte da máscara sem cortar a estrela. iPhone: cantos arredondados pelo sistema, sem borda preta |
| 1.4 | Abrir pelo ícone | Abre em tela cheia (sem barra do navegador) e chega à **Central** |
| 1.5 | Repetir 1.2 estando no **PDV** (`/pdv/`) em vez da Central | O navegador reconhece que **já está instalado** (não oferece um segundo app). Se oferecer, anote: é o achado mais importante do ensaio |
| 1.6 | Escolher um app padrão para este dispositivo (quando existir o gesto) e reabrir pelo ícone | Chega ao app escolhido. *Pendente: o gesto de escolher ainda não existe (ver pergunta ao dono)* |

## 2. Central, link direto e troca de app

| # | Passo | O que conferir |
|---|---|---|
| 2.1 | No app instalado, tocar no tile **PDV** | Abre o PDV **na mesma janela**, sem pedir login |
| 2.2 | Voltar à Central pelo seletor de apps | Volta sem pedir login; a janela continua a mesma |
| 2.3 | Mandar a si mesmo, por WhatsApp, o link `https://sistema.boulangerie.com.br/pdv/` e tocar nele | Android: abre **dentro do app instalado** ou no navegador? iPhone: abre no Safari (esperado no iOS). Anote o que acontecer |
| 2.4 | Abrir `https://sistema.boulangerie.com.br/central` com um padrão diferente escolhido | Abre a Central, nunca o padrão |

## 3. Troca de operador no mesmo dispositivo

| # | Passo | O que conferir |
|---|---|---|
| 3.1 | Sair e entrar como **caixa** | A grade mostra só o que o caixa pode (PDV) |
| 3.2 | Com o padrão do dispositivo num app que o caixa não pode, reabrir pelo ícone | Cai na **Central**, não numa tela de "sem permissão" |
| 3.3 | Como caixa, abrir direto `https://sistema.boulangerie.com.br/gestor/` | O servidor recusa (tela de acesso negado ou login), sem mostrar dado do Gestor |

## 4. Venda com a Central no meio e sem rede

| # | Passo | O que conferir |
|---|---|---|
| 4.1 | No PDV, abrir uma comanda e lançar um item | — |
| 4.2 | Ir à Central e voltar ao PDV | A comanda e o item continuam lá |
| 4.3 | Ligar o **modo avião** | Aparece "O balcão continua vendendo." |
| 4.4 | Fechar a venda em dinheiro | A venda fica guardada: "1 venda esperando envio." |
| 4.5 | Fechar o app instalado e abrir de novo, ainda em modo avião | O PDV abre (casco sem conexão) e a venda guardada continua na lista |
| 4.6 | Desligar o modo avião | "Venda guardada enviada: pedido NB-…"; no Gestor, o pedido aparece **uma vez só** |

## 5. Loja, Rotas e Status

| # | Passo | O que conferir |
|---|---|---|
| 5.1 | Como caixa, procurar o atalho **Loja online** na Central | Está lá (hoje só superusuário vê: mudança da migração) e abre `www.nelsonboulangerie.com.br` com a marca pública |
| 5.2 | Com um celular de entregador já vinculado a uma corrida **emitida antes da migração**, abrir o link antigo | A corrida abre e conclui no domínio antigo |
| 5.3 | Emitir uma corrida nova e abrir o link no mesmo celular | O link novo é do `sistema.`, abre **sem sessão de operador**, e pede o vínculo de novo (a chave do celular é da origem) |
| 5.4 | Instalar Rotas pelo link novo | Nome **Rotas · Nelson**, ícone do trajeto, separado do Shopman |
| 5.5 | Com a operação fora do ar (ou simulada), abrir `status.boulangerie.com.br` | Abre, com o ícone do pulso |

## 6. Migração dos terminais antigos (antes de desativar `pdv.`)

| # | Passo | O que conferir |
|---|---|---|
| 6.1 | Em cada terminal com o PDV antigo instalado, abrir pelo ícone antigo | Lista de vendas guardadas vazia, ou envia o que houver |
| 6.2 | Conferir no servidor que o envio chegou | A coordenação confirma, terminal por terminal |
| 6.3 | Só então instalar o Shopman e remover o ícone antigo | — |

## Registro

| Passo | Dispositivo | Sistema | Navegador | Resultado | Observação |
|---|---|---|---|---|---|
| 1.1 | | | | | |
| … | | | | | |
