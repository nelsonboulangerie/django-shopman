# Constituição da Suite Shopman

**Status:** Canônico
**Escopo:** toda a suite Shopman
**Origem:** consolidada em 2026-04-11; reformulada como Constituição em 2026-10-16; §0
acrescentada em 2026-12-02 ([ADR-053](decisions/adr-053-emenda-omotenashi-first-e-kaizen-first.md));
§2b acrescentada em 2026-12-29 ([ADR-054](decisions/adr-054-emenda-constituicao-da-concierge.md))

> Esta Constituição contém somente invariantes estáveis. As decisões detalhadas vivem nas
> ADRs; operação e implementação corrente vivem em guias e referências.

## 0. Princípios do produto

Acima de toda cláusula, dois princípios regem cada linha de código, fluxo, dado e tela. Eles
não são tema nem acabamento: são o critério que diz **não** a uma mudança.

- **Omotenashi-first.** Quem está diante do sistema (cliente, operador, gerente, dono)
  entende na hora, sem parar para pensar, sabe o que fazer a seguir e nunca é pego de
  surpresa nem deixado sem saída.
- **Kaizen-first.** Todo gesto deixa um fato que alimenta uma decisão melhor. Nada do que o
  sistema vê se perde; toda regra se calibra pelo que se mediu. O B.I. é o motor; a melhoria
  contínua é o objetivo.

Toda mudança responde, antes de qualquer outra pergunta:

1. A pessoa que está ali, naquele momento, entende na hora, sabe o que fazer e nunca fica
   sem saída?
2. O que este gesto gerou vira fato que alimenta uma decisão melhor, ou se perde?

As invariantes verificáveis (O1 a O6, K1 a K6), com trava, modo de falha e exemplo, estão
em [principios-omotenashi-kaizen.md](reference/principios-omotenashi-kaizen.md); as travas
de máquina, no [mapa de guardas](reference/guard-map.md). Detalhe:
[ADR-053](decisions/adr-053-emenda-omotenashi-first-e-kaizen-first.md).

## 1. Hierarquia normativa

A arquitetura é documentada em três níveis, do mais estável ao mais mutável.

### 1.1 Constituição

Fixa linguagem, fronteiras e cláusulas pétreas. É curta e não descreve implementação,
rollout ou desenho datado. Uma cláusula só muda por ADR que declare explicitamente uma
emenda constitucional e atualize este documento no mesmo PR.

### 1.2 ADRs

Registram uma decisão, contexto, alternativas e consequências. Podem ser emendadas ou
substituídas por outra ADR. A Constituição aponta para a decisão que detalha cada cláusula,
sem copiá-la.

### 1.3 Guias e referências

Descrevem como trabalhar e o estado observável do sistema: comandos, schemas, inventários,
playbooks e exemplos. Não criam lei e precisam acompanhar Constituição e ADRs. A guarda que
trava cada cláusula, e a lista do que ainda não tem guarda, estão no
[mapa de guardas](reference/guard-map.md).

Em caso de conflito: **Constituição > ADR aceita mais recente > guia/referência > código
acidental**. Divergência entre código e lei é dívida explícita, não mudança silenciosa da lei.

## 2. Cláusulas pétreas

### C1. Independência dos kernels

O código de domínio de um kernel não importa outro kernel. Integrações opt-in só podem viver
em bridges nomeadas (`adapters/` ou `contrib/<outro_kernel>/`), com imports lazy e segurança
quando o outro pacote não está instalado. Porto/adapter só nasce para variação real ou retorno
síncrono necessário; anúncio sem retorno usa signal. Detalhe: [ADR-001](decisions/adr-001-protocol-adapter.md).

### C2. Dinheiro é inteiro em unidade mínima

Valores monetários são inteiros em centavos e usam sufixo `_q`; `float` não representa
dinheiro. Detalhe: [ADR-002](decisions/adr-002-centavos.md).

### C3. Identidade cross-domain usa refs textuais

Entidades preservam sua identidade técnica e expõem refs operacionais. Um kernel referencia
entidade externa por `sku`, `ref` ou `*_ref`, nunca por FK ou `pk` de outro kernel. Detalhe:
[ADR-004](decisions/adr-004-string-refs.md).

### C4. O orquestrador é o encontro dos domínios

`shopman/shop` coordena kernels, composição e política cross-domain. Essa densidade é
deliberada; não autoriza espalhar decisão entre mecanismos nem transformá-la em pacote pip.
Detalhe: [ADR-005](decisions/adr-005-orchestrator-as-coordination-center.md).

### C5. Uma decisão tem um dono

A pergunta canônica de um domínio pertence ao seu kernel; política que só existe no encontro
de domínios pertence ao orquestrador. Cada decisão tem um ponto autoritativo de entrada.
Bridges conectam donos sem transferir titularidade. Detalhe:
[ADR-037](decisions/adr-037-decision-ownership.md).

### C6. O ciclo do pedido tem vocabulário único

Os estados e transições de `Order` pertencem ao Orderman. Orquestrador, read-side e
superfícies consomem essa semântica; não inventam ciclos paralelos. Detalhe:
[ADR-006](decisions/adr-006-order-status-semantics.md).

### C7. Lifecycle é funcional e config-driven

O orquestrador despacha fases explícitas e pequenas, dirigidas pela configuração do canal.
Não há subclasses de lifecycle nem decisão específica de instância escondida em código.
Detalhe: [ADR-007](decisions/adr-007-lifecycle-dispatch-functional.md).

### C8. Superfícies são headless e não decidem

Superfícies consomem Projection com Actions. Projection transporta dado semântico já
resolvido; presentation possui copy, formatação e interação. Command ingress valida a borda e
delega. Superfície não importa kernel nem recalcula política. Detalhes:
[ADR-012](decisions/adr-012-headless-surface-contract.md) e
[ADR-014](decisions/adr-014-surface-data-presentation-cut.md).

### C9. Produção ativa expand-contract

Quando existir a tag `go-live-v1`, migrations são append-only e mudanças de contratos, nomes
ou dados persistidos seguem expansão, migração e contração explícitas. Antes da tag, vale o
regime pré-produção documentado. Detalhe:
[ADR-015](decisions/adr-015-backward-compat-policy-post-prod.md).

### C10. Read-side não é fonte do fato

Projections e B.I. leem e podem materializar derivados recomputáveis; não escrevem nos
ledgers dos kernels nem passam a possuir o fato observado. Fato novo nasce no seu dono.
Detalhe: [ADR-021](decisions/adr-021-bi-cross-suite-read-layer.md).

### C11. Ledger pertence ao domínio do fato

História imutável, estado atual e política computada são conceitos distintos. Um ledger mora
no kernel que possui o fato; correção é novo lançamento, nunca reescrita da história. O
Cashman é o precedente explícito. Detalhe: [ADR-022](decisions/adr-022-cashman-ledger.md).

## 2b. Concierge: o que vale sempre

É a primeira coisa que se lê antes de mexer na Concierge. Só o dono muda, pela regra de emenda
(§7). Detalhe e o que esta seção mudou:
[ADR-054](decisions/adr-054-emenda-constituicao-da-concierge.md).

> "A IA só pode responder baseado nos dados canônicos respondidos pelo sistema E sua resposta
> DEVE ser submetida a um sistema inteligente de revisão. Simples, Robusto e Elegante [...]"
> (o dono, 29/12/2026)

### 2b.1 Um lugar só decide

A IA entende o cliente e pede; a loja decide se acontece. Não há segundo caminho: sem resposta
segura, a conversa vai para a equipe.

### 2b.2 A verdade é da loja

Preço, estoque, prazo, saúde e situação do pedido vêm das mesmas leituras que o site usa,
conferidas a cada mensagem. O que a loja não sabe, a Concierge diz que não sabe ou pergunta à
equipe.

### 2b.3 A IA escreve, e toda resposta passa pela revisão

A loja monta só quatro blocos: a sacola e o resumo que recebem o sim; o recibo do que foi feito;
o código Pix e os links; o aviso de alergia. O resto a IA escreve, com dados da loja. O que a
revisão não consegue conferir não sai.

### 2b.4 Só o completo segue adiante

Cada coisa da conversa tem sua ficha: Compra, Pedido feito, Pendência, Saúde, Cliente e Loja. Só
a loja diz que um campo está certo. Nada do que o cliente disse some, e nada que estava certo
muda sem aviso.

### 2b.5 O sim vale para o que ele viu

Registrar, mudar e cancelar só acontecem depois do sim ao texto que a loja mostrou, e enquanto
esse texto for o mesmo. Quem lê o sim não é quem age.

### 2b.6 Proteger vem antes de vender

Saúde e problema primeiro. No máximo uma sugestão por compra; nenhuma depois de um não, nem com
problema aberto. Em cada resposta, dizer tudo o que deve e pedir uma coisa só.

### 2b.7 Promessa tem dono e prazo

"Vou verificar" só existe com registro na equipe. A casa só escreve primeiro para cumprir o que
prometeu, nunca para cobrar uma compra parada.

### 2b.8 O que a loja guarda de pessoal não chega à IA

O cadastro (nome, telefone, documento, endereço), a senha e o cartão ficam com a loja. O que o
próprio cliente escreve na conversa, inclusive o endereço, a IA lê para atendê-lo, e quem valida é
a loja. O que a casa sabe do cliente só sugere, como pergunta. Saúde só fica guardada a pedido
dele; de outra pessoa, nunca.

### 2b.9 Uma pessoa está sempre a uma frase

Quem pede uma pessoa é atendido, sem precisar explicar. Erro nosso não vira silêncio: o cliente
sabe o que foi feito, e a equipe assume.

### 2b.10 A casa é dado; o motor serve a qualquer loja

Frases, cardápio, regras e prazos são da casa. O motor não conhece padaria nem depende do
WhatsApp.

### 2b.11 Cada regra tem prova, e a dívida só diminui

Toda regra aponta o teste ou a conversa que a sustenta. Se a prova sumir, a mudança não entra.

## 3. Mapa semântico mínimo

| Parte | Pergunta ou responsabilidade |
|---|---|
| Offerman | O que é vendável e qual é seu preço de lista ou faixa de oferta? |
| Stockman | O que pode ser prometido, para quando e em qual quantidade? |
| Craftsman | O que deve ser produzido e qual foi o resultado? |
| Orderman | Qual compromisso comercial foi assumido e qual seu progresso? |
| Payman | Qual obrigação financeira existe e o que aconteceu com ela? |
| Guestman | Quem é o cliente e quais são seus contatos e vínculos comerciais? |
| Doorman | Como autenticar o sujeito e estabelecer confiança para o contexto? |
| Cashman | Quem responde pelo caixa e quais fatos alteraram a gaveta? |
| Buyman | Como comprar e receber insumos de fornecedores? |
| Fiscalman | Como classificar produtos e contratar a emissão fiscal sem o gateway definir o domínio? |
| Watchman | Como observar a saúde operacional sem tomar posse do domínio observado? |
| Utils/Refs | Quais primitivas estritamente transversais evitam duplicação sem ganhar regra de negócio? |
| Orquestrador | Como compor decisões e aplicar política que cruza domínios? |
| Query/read-side | Como expor estado e decisões já resolvidas? |
| Command ingress | Como receber intenção, validar a borda e delegar ao dono? |
| Superfícies | Como cada persona percebe e opera o sistema? |
| Instância | Quais dados, configuração e marca parametrizam a aplicação? |

O inventário físico e a topologia completa pertencem à documentação de arquitetura, não à
Constituição. O vocabulário curado de perguntas, verbos, estados, sinais e eventos de cada
pacote vive no [mapa semântico](reference/semantic-map.md).

## 4. Cortes semânticos que não podem regredir

### 4.1 Preço

Offerman possui preço de lista, faixas e estrutura comercial da oferta. Ele expõe um porto
para preço contextual. Promoção e cálculo que dependam também de cliente, canal,
fulfillment ou pedido são política cross-domain e pertencem ao orquestrador. O resultado
explica os ajustes aplicados; uma superfície não recalcula preço. Decisão de titularidade:
[ADR-019](decisions/adr-019-promotion-belongs-to-the-orchestrator.md).

### 4.2 Promessa

Elegibilidade comercial não é disponibilidade operacional. Stockman é o único dono da
decisão de promessa; saldo bruto, produção planejada e política de demanda são insumos dessa
decisão. O orquestrador pode bloquear ou sequenciar o fluxo com o resultado, mas não repetir
o cálculo. Orderman só confirma compromisso sustentado pela decisão canônica.

### 4.3 Identidade e acesso

Guestman possui identidade comercial, contatos e relacionamento. Doorman possui desafios,
credenciais, autenticação, confiança e retomada de sessão. Múltiplos handles e sua
verificação atravessam um contrato explícito; nenhum service de domínio importa models ou
services do outro kernel. Bridges opt-in continuam permitidas somente nos termos da ADR-001.

## 5. Regras de modelagem

- Estado representa posição atual; evento representa mutação auditável; snapshot representa
  compromisso congelado; `data`/`metadata` são extensão, nunca contrato principal oculto.
- Defaults de uma instância não contaminam kernel ou algoritmo genérico. Código define schema
  e validação; configuração e DB caracterizam a operação.
- Integração externa adapta a linguagem do terceiro na borda; não redefine a semântica interna.
- Novo pacote de kernel exige dois ou mais consumidores reais. Novo estado ou porto exige
  necessidade demonstrada. Conveniência futura não é prova.
- Antes de mover arquivos: definir dono, contrato, transição e teste que impeça a duplicação.

## 6. Critério de conformidade

Uma mudança está em conformidade quando:

0. responde às duas perguntas da §0 e não cria lacuna nova nas invariantes O1 a O6 e K1 a K6;
1. identifica a decisão e seu único dono;
2. preserva as setas de dependência e as exceções nomeadas;
3. não cria segunda implementação em API, projection, superfície ou orquestrador;
4. mantém fatos e ledgers no domínio correto;
5. trata política da instância como dado declarativo;
6. aplica a ADR-015 quando o regime de produção estiver ativo;
7. atualiza ADR ou guia correspondente sem duplicar lei em vários documentos.

## 7. Emendas

Uma proposta que contrarie qualquer cláusula pétrea deve:

- declarar no título e no corpo da ADR que é emenda constitucional;
- citar a cláusula afetada e justificar por que a exceção não basta;
- atualizar esta Constituição no mesmo PR;
- fornecer migração e enforcement proporcionais ao risco.

Sem esses quatro itens, a proposta é incompatível com a arquitetura, ainda que os testes de
runtime estejam verdes.
