# Constituição da casa, rascunho v1 (Nelson Boulangerie)

> **Status: ✏️ rascunho com a resposta do dono à página de aprovação (02/12/2026, 44 itens).**
> Aprovadas como estão: P-05 a P-13 (P-10 na opção "ambas"), M-01 a M-04, M-06, M-09 a M-13,
> M-15, M-17 a M-20 e as quatro necessidades do plano. Pétreas decididas: P-00, P-05 a P-09,
> P-11 e P-12; M-01, M-04, M-10 e M-16. Na segunda rodada (02/12, fim da tarde) aprovou as
> reescritas de P-00 (pétreo), P-02, P-03, P-04, M-05, M-07, M-16 (pétrea) e o acréscimo da M-12,
> e deu à M-14 um nome provisório. **Voltam a ele:** as interseções do P-01, o M-08 mais falado e
> três nomes novos para a M-14 (seção 6).
> Jurisprudência: estados confirmados, com J-07 pendente, J-12 em análise e J-14 no Natal de 2027.
> Compromisso `DEV-2026-147`. Plano-mãe: [DIRETRIZES-NO-BI-PLANO](DIRETRIZES-NO-BI-PLANO.md), seção 4.4
> (a forma das entidades `HouseClause`, `HouseNeed` e `HouseVerdict`).
> Este arquivo é o **rascunho da carga inicial**, não a fonte: aprovada, a versão vira dado da loja
> no sistema (F2a, editada no Admin), e o Notion passa a ser espelho (decisão 4 do plano). Nenhuma
> cláusula da casa mora em código.

## 0. O que é este rascunho, e como ler

**O pedido do dono (02/12/2026):** "Aproveite para aprimorar tudo que tinhamos desenvolvido à
época! Desconstrua tudo sem dó, para reconstruir melhor! A melhor hora é agora! Simples, robusto e
elegante!!! 'Constituição > Princípio > Método > Jurisprudência' parece interessante como
estrutura..."

Então este não é uma cópia do *Conselho Estratégico, Parâmetros de Decisão* (v0.5, Notion, de
24/07/2026, com vereditos até 10/10/2026). É a reconstrução dele, parte por parte, com as vizinhas
de Planejamento Estratégico (a página-mãe, *Kissaten & a Casa de Chás*, *Reestruturação, Mapa de
Decisões* e *Identidade Sonora*). Cada cláusula diz de onde veio e o que aconteceu com ela:

- **ficou**: entra como estava, só com a redação limpa;
- **mudou**: entra diferente, e a linha "Por que assim" diz o porquê pela régua do próprio
  Conselho (Simples, Robusto, Elegante);
- **novo**: não era cláusula; vinha de um veredito, de uma vizinha ou do backlog do Conselho;
- **caiu**: não entra (seção 5), com o motivo.

**A estrutura:** **Constituição > Princípio > Método > Jurisprudência.**

| Parte | Pergunta que responde | Prefixo | Muda como |
|---|---|---|---|
| **Princípio** | O que a casa é, e o que ela nunca faz? | `P-` | Raramente, por versão nova. |
| **Método** | Como a casa decide? | `M-` | Por versão nova, quando uma regra muda de substância. |
| **Jurisprudência** | O que a casa já decidiu, e por quê? | `J-` | Cresce a cada decisão; um veredito só se revisa por fato novo (M-10). |

Em conflito, a parte de cima vence: o princípio vence o método, e nenhum veredito vale contra o
princípio. Dentro de uma parte, a cláusula pétrea vence a comum.

**O vocabulário** (a pergunta do dono: "Esqueci de 'clausula'... ela seria um principio, metodo
ou o que?"):

- **Cláusula** não é um quarto andar: é a **unidade** em que o Princípio e o Método se escrevem,
  como o artigo numa constituição. Cada cláusula é numerada (`P-01`, `M-05`) e tem enunciado,
  alcance, teste, modo de falha e exemplos.
- **Tipo da cláusula** (`kind`): **valor** (`value`) e **objetivo maior** (`major_objective`)
  moram no Princípio; **critério de decisão** (`decision_criterion`) mora no Método.
- **Cláusula pétrea** (`entrenched`) não é um tipo, é uma **propriedade**: a cláusula que não muda
  na revisão normal. A cláusula comum muda por versão nova aprovada pelo dono; a pétrea só por
  **emenda declarada** do dono (um ato à parte, com o motivo escrito), e a Anaïs nunca propõe
  mudá-la (pode só apontar uma tensão). O dono decidiu as pétreas em 02/12/2026, nas duas
  partes: no Princípio, P-05 a P-09, P-11 e P-12 (a missão, Bom Bonito e Justo, o jogo longo, o
  sabor que não falha, nunca genérico, Apenas ser, Comida de verdade); no Método, M-01, M-04 e
  M-10 (dizer não, calibração antes, Fato Novo). Na segunda rodada, o P-00 (Omotenashi e Kaizen)
  e a M-16 (Crescer para durar) também viraram pétreas. As demais são comuns. É o que a literatura também diz: as cláusulas pétreas da
  Constituição de 1988 (art. 60, § 4º) incluem regras de estrutura e de procedimento, como a
  separação dos Poderes e o voto direto, e não só valores. Lá, nem emenda pode aboli-las; aqui, o
  dono é o poder constituinte, e a emenda declarada é a versão da casa disso.
- **Veredito**: a Jurisprudência é feita de vereditos, não de cláusulas. Cada veredito cita as
  cláusulas que aplicou.
- **Fato novo** revisa **veredito**, nunca cláusula (M-10). Cláusula muda por versão ou por
  emenda.
- **Tensão**: o caso que esbarra numa cláusula que os fatos põem em dúvida. Não se resolve
  passando por cima da cláusula: registra-se, e o dono decide (M-20).

O dono aprovou a pétrea como propriedade, nas duas partes, em 02/12/2026: "fique a vontade! A
hora de modelar bem a coisa toda é agora! Sem dó!!!"

**A forma de cada cláusula** (legível por pessoa e por IA; é a forma da `HouseClause` do plano):

- cabeçalho: `ref` · nome · `kind` (`value`, `major_objective`, `decision_criterion`) e, quando
  for o caso, **pétrea** · alcance (`applies_to`; vazio é a casa inteira) · origem;
- **Enunciado**: o que a cláusula diz, curto, entendível sem explicação;
- **Testes**: como se confere, o que a faz dizer não;
- **Falha**: os modos de falha, dos dois lados quando houver;
- **Cumpre / Viola**: exemplos que são testes (de casos reais da casa, quando existem);
- **Regra tipada**: a tradução que o código confere, quando há. Sem ela, a cláusula orienta a
  análise (da Anaïs, do dono), mas não barra nada sozinha;
- **Por que assim**: o que mudou em relação ao Conselho, e por quê.

Fontes e citações: as frases entre aspas são do dono ou dos documentos dele no Notion. Onde um
número aparece, ele traz a origem; onde é estimativa, diz "estimado".

---

## 1. Princípio (o que a casa é)

### Índice do Princípio

| ref | Nome | kind | Origem |
|---|---|---|---|
| P-00 | Omotenashi e Kaizen | `value` · pétrea | o dono (02/12) · novo |
| P-01 | Simples, Robusto, Elegante | `value` | Conselho §0 · reescrita |
| P-02 | Simples | `value` | Conselho §0 · reescrita |
| P-03 | Robusto | `value` | Conselho §0 · reescrita |
| P-04 | Elegante | `value` | Conselho §0 · reescrita |
| P-05 | A missão | `major_objective` · pétrea | Planejamento · ficou |
| P-06 | Bom, Bonito e Justo, sem pressa e sem culpa | `value` · pétrea | Planejamento · ficou |
| P-07 | Shinise: o jogo longo | `major_objective` · pétrea | Conselho F3 + Kissaten · novo |
| P-08 | Excepcionalidade: o sabor não falha | `value` · pétrea | Conselho §1 · mudou |
| P-09 | Legitimidade: autoral ou canônico, nunca genérico | `value` · pétrea | Conselho §1 e F3 · mudou |
| P-10 | A tríade franco-nipo-alsaciana | `value` | Kissaten · novo |
| P-11 | Apenas ser, sem anunciar que é | `value` · pétrea | Kissaten · novo |
| P-12 | Comida de verdade, com prazer | `value` · pétrea | Conselho (emenda de 25/07) · novo |
| P-13 | Para quem a casa é, e para quem não é | `value` | Planejamento · novo |

### P-00 · Omotenashi e Kaizen · `value` · pétrea · casa inteira · o dono (02/12/2026), novo

- **Enunciado:** acima de todas as cláusulas, dois princípios atravessam tudo o que a casa faz:
  o pão, o balcão, o atendimento, a equipe, a compra, o sistema.
  - **Omotenashi.** Quem está diante da casa (o cliente, a equipe, o fornecedor, o próprio dono)
    é cuidado antes de pedir: entende na hora, sabe o que fazer a seguir e nunca fica sem saída.
  - **Kaizen.** Todo gesto deixa um fato, e toda regra se calibra pelo que se mediu. A casa
    melhora um pouco todo dia, sem pressa (P-06), e o B.I. é o motor disso.
- **Testes:** duas perguntas, antes de qualquer outra. (1) A pessoa que está ali, naquele
  momento, entende na hora, sabe o que fazer e nunca fica sem saída? (2) O que este gesto gerou
  vira fato que melhora a próxima decisão, ou se perde?
- **Falha:** o omotenashi como banho (a frase gentil sobre um processo que deixa a pessoa sem
  saída); o kaizen como relatório (medir o que ninguém lê, ou mudar a regra sem medir).
- **Cumpre:** o "restam 3, asse 6" do Folhado infinito: o forneiro é avisado antes de a vitrine
  esvaziar (omotenashi), e a sobra medida revê o número em quatro semanas (kaizen).
- **Viola:** uma diretriz sem leitura do dia: ninguém sabe se ela anda, e ela não melhora nada.
- **Regra tipada:** nenhuma por si. Toda cláusula abaixo é uma das formas dela; e as diretrizes,
  com leitura diária e revisão, são o kaizen em dado.
- **Por que assim:** o dono, 02/12: "o omotenashi não se limita ao dominio da elegancia...
  Omotenashi e Kaizen permeia absolutamente TUDO no projeto." Por isso saem de dentro do P-04 e
  sobem para acima das cláusulas. É o mesmo par que a emenda dos princípios do produto (ADR-053,
  no #3919) põe no topo da Constituição da Suite, com as mesmas duas perguntas: lá vale para o
  sistema, aqui para a casa. **Aprovado pelo dono em 02/12/2026, como pétrea.**

### P-01 · Simples, Robusto, Elegante · `value` · casa inteira · Conselho §0, reescrita

- **Enunciado:** toda decisão, produto e processo da casa é auditado pelos três, e cada um audita
  os outros dois.
  - **Simples** é a experiência de quem usa: o cliente, o operador, o dono. Por trás dela, pode
    dar trabalho providenciar, construir ou oferecer; a experiência não pode ("deve ser
    ridiculamente fácil para o operador"). E simples é também ser, sem querer ser nem parecer
    ser: aí o simples encontra a elegância.
  - **Robusto** é o comportamento sob estresse: falta gente, chove, o forno para, a internet cai,
    e a casa segue.
  - **Elegante** é a ética que se vê na forma e no trato (P-04).
  - A falta de um apodrece o conjunto.
- **Onde os três se encontram** (proposta de 02/12/2026, para o dono aprovar):
  - **Simples e elegante: ser.** Sem querer ser nem parecer ser. O que é, não precisa se
    anunciar (P-11).
  - **Simples e robusto: menos partes, menos falhas.** O que tem poucas peças quebra menos, e
    quando quebra, quem usa entende o que houve e sabe o que fazer, sem manual.
  - **Robusto e elegante: firmeza sem dureza.** No dia ruim, quem está diante da casa não paga
    pela falha dela: a casa avisa antes, oferece a saída e engole o prejuízo sem alarde (P-04).
  - **No centro, os três:** a casa funciona, é fácil e é gentil, inclusive no dia ruim, e
    ninguém precisa reparar nisso.
- **Testes:** quem usa faz sem parar para pensar? Sob estresse, degrada com graça ou colapsa? E
  nenhum dos três foi comprado com a falta de outro (simplicidade que quebra sob estresse não é
  simplicidade; robustez que humilha o cliente não é robustez).
- **Falha:** usar um dos três como desculpa para dispensar os outros; confundir "simples para
  quem usa" com "simples de fazer".
- **Cumpre:** o "restam 3, asse 6" do Folhado infinito: o forneiro entende de relance (simples
  para quem usa), a regra se calibra por item e pelo expediente do dia (robusta), e chega como
  aviso, não como cobrança (elegante). Nas interseções: o "balcão que não para" (J-24) é simples e
  robusto (quem está no caixa nem percebe que a internet caiu); a fornada esgotada que a casa
  anuncia antes, com a alternativa (fila de espera, J-21), é robusta e elegante.
- **Viola:** um cardápio de 166 itens "para não perder venda": barroco para a equipe, frágil sob
  estresse e deselegante com quem não dá conta.
- **Regra tipada:** nenhuma (é o crivo de tudo o mais).
- **Por que assim:** no Conselho, os três eram um parágrafo só. Aqui o princípio fica sozinho, e
  cada um vira cláusula com teste e falha próprios (P-02 a P-04). Reescrita pelo dono, 02/12:
  "nem sempre se é simples de providenciar, construir, oferecer, etc. Mas a experiência DEVE ser
  absoluta e irrevogavelmente simples... 'deve ser ridiculamente fácil para o operador'...
  Simples também tem a ver com ser, não querer ser ou parecer ser... já até linka com a
  elegância." Saiu "o rosto voltado ao outro" ("não é copy boa"); robusto virou "comportamento
  sob estresse". Na segunda rodada (02/12) o dono aprovou com uma mudança: "Achei interessante
  desenhar explicitamente as intersecções entre os 3... daí falta declarar onde a robustez
  encontra a elegância e a simplicidade, que tal? proponha." As interseções acima são essa
  proposta e voltam a ele.

### P-02 · Simples · `value` · casa inteira · Conselho §0, reescrita

- **Enunciado:** simples é a essência destilada, nunca a pobreza: nada mais se tira sem perder
  função. É minimalismo real, genuíno, e não a estética simplória e preguiçosa. A simplicidade é
  uma conquista, do outro lado da complexidade, nunca o atalho que a contorna. **É ser capaz de
  extrair do simples, o sublime.**
- **Testes:** explica-se num fôlego a quem chegou agora; cada parte tem uma função nomeável numa
  frase; aplicar não exige redescobrir peças escondidas (se exige, regrediu: volta para a
  bancada).
- **Falha:** o **simplório** (compressão que amputa: menos caixas escondendo a mesma
  complexidade) e o **barroco** (complexidade mantida por vaidade ou medo de decidir o
  essencial). Simplicidade não é contagem de caixas: dois não é melhor que três se os três forem
  reais.
- **Cumpre:** a linha do creme: uma infusão, uma mãe, os produtos derivados (purin e sorvete
  saem da mesma base).
- **Viola:** fundir purin e "Purin à la mode" num item só para ter menos linhas (o veredito de
  24/07 os separou: um é produto, o outro é acontecimento).
- **Regra tipada:** nenhuma.
- **Por que assim:** é a parte mais madura do Conselho. O dono, 02/12: "perfeito!... minimalismo
  real (não a estética simplória e preguiçosa), genuino" e "É ser capaz de extrair do simples, o
  sublime!", que entra no enunciado. A frase "extrair do simples, o sublime" também está no P-06,
  aprovado como está; lá ela é o lema da casa, aqui é o que o simples alcança.

### P-03 · Robusto · `value` · casa inteira · Conselho §0, reescrita

- **Enunciado:** robusto (a) verga sem quebrar quando muda o cenário, a estação ou quem executa;
  (b) cobre o máximo de necessidades reais com o mínimo de elementos, sem redundância e sem
  lacuna; (c) sobrevive a quem o criou.
- **Testes:** troque meia variável (falta uma pessoa, chove, o forno para): degrada com graça ou
  colapsa? Que necessidade fica sem resposta, e qual tem duas? Se o autor sumir amanhã, alguém
  sabe operar?
- **Falha:** confundir rígido com robusto. A robustez madura é **estrutura fixa com calibração
  móvel** (M-04). E capacidade que só uma cabeça domina é ponto único de falha em forma de ideia.
- **Cumpre:** o "balcão que não para" (J-24): quando a internet cai, o balcão continua vendendo,
  com link redundante e nobreak comprados no mercado (verga sem quebrar). E a ficha técnica de
  cada receita no sistema: a receita sobrevive a quem a criou, e quem chega amanhã a faz igual.
- **Viola:** a receita que só uma pessoa sabe de cabeça; o balcão que para de vender quando cai a
  internet.
- **Regra tipada:** nenhuma por si.
- **Por que assim:** o Conselho dizia "robustez só se prova adversarialmente". Isso é método, não
  princípio, e foi para M-01 (capaz de dizer não), onde vira prática da Anaïs. O exemplo anterior
  (a regra escrita relativa ao horário) "não pareceu muito bom" ao dono, 02/12: era técnica de
  sistema, não caso da casa. Entraram dois casos reais, um para "verga sem quebrar" e outro para
  "sobrevive a quem o criou".

### P-04 · Elegante · `value` · casa inteira · Conselho §0, reescrita

- **Enunciado:** elegância é ética tornada visível, e o único dos três que o cliente sente na
  pele. Força mínima, com respeito. Para o cliente: respeito pela inteligência dele, nunca
  vantagem tirada, e quando preciso, prejuízo engolido sem alarde. Na forma: nome, apresentação e
  curadoria como linguagem ("rosto discreto, voz orgulhosa"). Na decisão: sem drama, sem humilhar
  as alternativas, com a sensação de que não poderia ser de outro jeito.
- **Testes:** a pessoa sai com uma impressão serena de precisão e generosidade, sem jamais
  suspeitar que alguém quis levar vantagem.
- **Falha:** a cobrança "por garantia" contra um prejuízo que não existe; a firmeza onde ela custa
  caro ao cliente e nada à casa.
- **Cumpre:** a fila de espera da fornada do dia não cobra a vaga; a encomenda cobra antes
  ("generosidade onde é barata, firmeza onde é cara", J-21). A soda da casa custa o mesmo que as
  outras da linha: "não se cobra mais pelo mais fácil" (J-17).
- **Viola:** pedir Pix antecipado para segurar um pão da fornada de hoje, que volta para a gôndola
  se a pessoa não vier.
- **Regra tipada:** nenhuma por si; ela aparece traduzida em regras do sistema (a fila de espera,
  a confirmação otimista).
- **Por que assim:** o texto ficou; o nome perdeu "(o omotenashi da casa)". O dono, 02/12: "o
  omotenashi não se limita ao dominio da elegancia". A elegância é uma das formas do omotenashi,
  não o omotenashi inteiro, que subiu para o P-00, acima das cláusulas. A outra pergunta dele
  ("Faltou declarar de alguma forma que 'semântica importa', isso seria aqui?") foi para a M-12:
  ali já mora a regra de como se nomeia, e a casa não escreve a mesma regra em dois lugares (P-03).

### P-05 · A missão · `major_objective` · pétrea · casa inteira · Planejamento, ficou

- **Enunciado:** colocar o autêntico pão artesanal no dia a dia das pessoas, e resgatar a nobreza
  do ofício de padeiro artesão.
- **Testes:** a diretriz ou o produto põe pão de verdade no cotidiano de alguém, ou só no dia
  especial? Honra o ofício, ou o esconde?
- **Falha:** virar casa de ocasião (só o presente, só o fim de semana) e perder o "de cada dia".
- **Cumpre:** a linha de forma fatiada, freezer-ready (J-11): o pão de todo dia que guarda.
- **Viola:** concentrar a energia num item de vitrine que ninguém leva para casa.
- **Regra tipada:** nenhuma.
- **Por que assim:** a página de Planejamento tem a missão; o Conselho não a citava. Sem missão, os
  filtros não sabem para onde a casa vai.

### P-06 · Bom, Bonito e Justo, sem pressa e sem culpa · `value` · pétrea · casa inteira · Planejamento, ficou

- **Enunciado:** o pão (e tudo o que a casa faz) é bom, bonito e justo; feito sem pressa e comido
  sem culpa. "Fazer certo desde o princípio"; "se não está bom para mim, não está bom para o
  outro"; "extrair do simples, o sublime".
- **Testes:** bom (o sabor), bonito (a forma), justo (o preço e o trato) ao mesmo tempo; nenhum
  atalho que o cliente não veja mas a casa saiba.
- **Falha:** a pressa que troca a fermentação longa por melhorador; a culpa vendida como
  "versão leve".
- **Cumpre:** a baguette de tradition 100% levain.
- **Viola:** o pão "de forno rápido" com aditivo para sair na hora do pico.
- **Regra tipada:** nenhuma.
- **Por que assim:** é a filosofia que já estava na página-mãe. Os "Valores" da mesma página
  (paciência, tradição, autenticidade, qualidade sem compromissos) estão **riscados pelo próprio
  dono** e não entram (seção 5).

### P-07 · Shinise: o jogo longo · `major_objective` · pétrea · casa inteira · Conselho F3 + Kissaten, novo

- **Enunciado:** a casa joga o jogo de décadas. Cresce por densidade (mais valor por assento, por
  hora de forno, por minuto de trabalho), não por metragem. É operada por um mestre que quer
  estar atrás do balcão aos 80. "A casa mais antiga vira a mais atual ao se recusar a ter
  pressa."
- **Testes:** "isso ainda faz sentido em 2040?"; o ganho de agora custa a reputação de depois?
- **Falha:** o atalho que rende neste trimestre e compromete a década (a moda no auge, a dívida
  para crescer, a guerra de preço).
- **Cumpre:** os equipamentos próprios que se pagam em uso diário por décadas (J-02).
- **Viola:** abrir filial com dívida para "não perder o momento".
- **Regra tipada:** nenhuma; o que a M-16 recusa é a sua face tipável.
- **Por que assim:** no Conselho, Shinise aparecia só dentro do Filtro 3, como "eixo durável". É
  princípio, não etapa de diligência: virou cláusula própria, e o filtro de aderência
  (M-05.1) passa a ler o Princípio inteiro.

### P-08 · Excepcionalidade: o sabor não falha · `value` · pétrea · `catalog`, `production`, `brand` · Conselho §1, mudou

- **Enunciado:** "muito bom" não basta: cada resposta da casa deixa marca no seu domínio. No
  cardápio, a marca é a **memória gustativa**, e ela não pode falhar (serviço e apresentação podem
  ter um dia ruim; o sabor, nunca). No equipamento, é o uso diário por décadas; no ambiente e no
  som, a atmosfera de que o cliente se lembra. Máximo efeito com o mínimo de meios.
- **Testes:** alguém lembraria deste item sem a foto? Se cinco ingredientes bastam, por que dez?
- **Falha:** o item "correto" que ninguém lembra; o excesso de meios para disfarçar a falta de
  ideia.
- **Cumpre:** o purin de Earl Grey com caramelo escuro, ancorado para não ser comparado ao pudim
  de leite condensado (J-18).
- **Viola:** lançar o purin liso, que perde uma comparação que não pediu.
- **Regra tipada:** nenhuma.
- **Por que assim:** no Conselho, era o terceiro movimento do Mapa de Necessidades (um passo de
  método). Mas é um piso de identidade, que vale antes de qualquer método: subiu para o
  Princípio. O Mapa (M-02) agora só o cita, em vez de repeti-lo.

### P-09 · Legitimidade: autoral ou canônico, nunca genérico · `value` · pétrea · `catalog`, `brand` · Conselho §1 e F3, mudou

- **Enunciado:** cada resposta é legítima por uma de duas vias: **autoral** (a mão da casa:
  ingrediente, técnica, forma própria) ou **clássico-canônica** (fiel ao cânone verdadeiro, não à
  versão popularizada; fidelidade radical quando o mercado inteiro derivou já é distinção).
  Genérico, nem autoral nem fiel, não entra nunca. Julga-se a execução completa, nunca o rótulo.
- **Testes:** qual das duas vias? Se nenhuma, sai. O rótulo engana? (Queijo quente da casa ≠
  "queijo quente".)
- **Falha:** dos dois lados: aceitar o genérico porque vende, ou condenar pelo rótulo sem
  conhecer a execução (o erro original da Coffee Cola, J-05).
- **Cumpre:** croissant no formato canônico; o queijo quente de três queijos, cebola caramelizada
  e shokupan (J-06).
- **Viola:** marasquino fluorescente de supermercado no topo do purin (J-20 trocou por amarena).
- **Regra tipada:** nenhuma.
- **Por que assim:** estava em dois lugares no Conselho: no Mapa (terceiro movimento) e como
  "portão" do Filtro 3. Dois lugares para a mesma regra é a redundância que o próprio P-03 manda
  tirar. Agora mora uma vez, no Princípio, e o Mapa e os filtros a citam.

### P-10 · A tríade franco-nipo-alsaciana · `value` · `catalog`, `brand`, `service` · Kissaten, novo

- **Enunciado:** a casa é brasileira: é no Brasil que ela está, e é a gente daqui que ela
  serve. A forma vem de três polos. **França**, o refinamento (levain, viennoiserie pura
  manteiga, salon de thé). **Japão**, a contenção (shokunin, kissaten, beleza por subtração).
  **Alsácia**, o calor (a mesa farta, o prato que se limpa com pão). E a lente que une os três:
  "doce tradicional japonês é para japoneses; doce ocidental feito pela lente japonesa é a
  maravilha do mundo".
- **Testes:** em que polo isto mora? A perna japonesa está no método e na forma, ou no
  ingrediente-estereótipo?
- **Falha:** a colagem (um pouco de tudo, sem eixo); a perda do calor (casa fria e cerebral).
- **Cumpre:** melon pan, shokupan, purin: formas ocidentais por sensibilidade japonesa.
- **Viola:** wagashi tradicional ou anko na vitrine.
- **Regra tipada:** nenhuma.
- **Por que assim:** o Conselho dizia "franco-nipo-brasileira"; a página do Kissaten (22 e
  23/07) aprofundou para a tríade com a Alsácia e para o "princípio de ouro" da lente. O
  "brasileira" é onde a casa está e quem ela serve; a tríade é de onde vem a forma. **Aprovada
  em 02/12/2026, na opção "ambas"**: o nome fica com a tríade, e "brasileira" entra no texto.

### P-11 · Apenas ser, sem anunciar que é · `value` · pétrea · `brand`, `catalog`, `marketing`, storefront, Concierge · Kissaten, novo

- **Enunciado:** três leis. (1) A influência japonesa e
  francesa aparece no método, na intenção e na contenção, nunca no estereótipo de ingrediente. (2) A casa não entra em moda no auge: se todos
  fazem, deixou de ser distinção. (3) **Apenas ser, não falar que se é**: a casa não anuncia o
  que é; o posicionamento é bússola interna, nunca slogan (declarar é entregar o mapa à
  concorrência).
- **Testes:** o ingrediente está aqui pelo sabor ou pelo símbolo? Isto está no auge agora? Esta
  frase declara o que a casa é?
- **Falha:** o caricato (matcha em tudo); o atraso confundido com recusa da moda; a
  sub-sinalização (o conceito sussurrar tão baixo que ninguém nota; o crítico externo apontou o
  risco, e o dono o aceitou como escolha consciente).
- **Cumpre:** kanten no lugar de gelatina, invisível no marketing.
- **Viola:** "somos um kissaten franco-japonês" no cardápio, na bio ou numa resposta da Concierge.
- **Regra tipada:** candidata para a Concierge e para a copy: uma lista de declarações que a casa
  não faz sobre si mesma, com o seu teste (plano, seção 4.4.10).
- **Por que assim:** é "lei da casa" na página do Kissaten, mas não estava no Conselho. Uma lei
  que vale para a copy, o Storefront e a Concierge tem de morar onde todos a leem. O nome é do
  dono (02/12/2026), pela regra M-12: o anterior não dizia o conceito sem explicação.

### P-12 · Comida de verdade, com prazer · `value` · pétrea · `catalog`, `production`, `purchasing` · Conselho (emenda de 25/07), novo

- **Enunciado:** comida gostosa primeiro, o mais natural possível, sem neura, sem terror
  alimentar e sem chatice fitness. O teste é a despensa: ingrediente que existe numa cozinha de
  verdade passa (leite, ovo, açúcar, manteiga, fruta, chá, sal); aditivo que só existe em fábrica
  reprova (corante industrial, aroma artificial, edulcorante, emulsificante cosmético, pó de
  proteína). Processo de cozinha (caramelizar, fermentar, infusionar, reduzir) é natural por
  definição. **Cláusula anti-fitness:** a casa nunca faz "versão fit", "proteica", "zero" nem
  troca comida por suplemento.
- **Testes:** cada ingrediente da ficha está numa despensa de casa?
- **Falha:** a neura (recusar o caramelo queimado, que é cozinha); a concessão silenciosa (o E150d
  que entrou porque "nada natural dava a cor").
- **Cumpre:** a soda de laranja: fruta, açúcar, cenoura, especiaria.
- **Viola:** caramelo classe IV (E150d) na Coffee Cola, declarado não conforme pelo próprio dono.
  Ela segue só em regime de exceção, por demanda, com a tensão declarada no veredito (J-25, M-20):
  a exceção não muda esta cláusula.
- **Regra tipada:** candidata: uma lista de aditivos proibidos conferida contra os ingredientes das
  fichas técnicas (Craftsman), quando houver consumidor real.
- **Por que assim:** o Conselho a adotou em 25/07 mas a deixou como "proposta: incremento para
  v0.6", nunca promovida. Entra aqui como cláusula, para o dono aprovar. O nome é do dono
  (02/12/2026), pela regra M-12: o anterior não dizia o conceito sem explicação.

### P-13 · Para quem a casa é, e para quem não é · `value` · `brand`, `marketing`, Concierge · Planejamento, novo

- **Enunciado:** a casa serve quem aprecia comida de verdade no dia a dia (o público primário
  declarado: apreciadores de gastronomia, 35 a 65 anos; e, depois, millennials que buscam
  autenticidade, e o visitante que busca o lugar). **Não é** para as "vítimas do FAST"
  (conveniência acima de tudo) nem para as "vítimas do FIT" (neurose alimentar acima de tudo). A
  ressalva do dono vale: dieta restritiva real de saúde não é descrença.
- **Testes:** esta oferta atrai quem a casa quer, ou ensina o cliente a querer o que a casa não é?
- **Falha:** confundir "rápido" com FAST. O Almoço rápido serve quem tem pouco tempo e quer comida
  de verdade; não vende conveniência acima de tudo.
- **Cumpre:** Almoço rápido com cardápio curto da casa e preparo em até 10 minutos.
- **Viola:** "combo econômico" com refrigerante industrial para competir com a lanchonete.
- **Regra tipada:** nenhuma.
- **Por que assim:** os públicos estavam só na página-mãe, como marketing. São critério: dizem a
  quem uma diretriz serve, e a Anaïs precisa saber para quem ela não deve propor.

---

## 2. Método (como a casa decide)

### Índice do Método

| ref | Nome | kind | Origem |
|---|---|---|---|
| M-01 | Capaz de dizer não | `decision_criterion` · pétrea | Conselho (propósito) · mudou |
| M-02 | O objeto é a necessidade (o Mapa) | `decision_criterion` | Conselho §1 · mudou |
| M-03 | O Teste da Ausência | `decision_criterion` | Conselho §1 · ficou |
| M-04 | Estrutura fixa, calibração declarada antes | `decision_criterion` · pétrea | Conselho §2 · ficou |
| M-05 | Os filtros, em ordem (M-05.1 a M-05.6) | `decision_criterion` | Conselho §3 · reescrita |
| M-06 | Investimento de marca a fundo perdido | `decision_criterion` | Conselho F7 · mudou |
| M-07 | Capacidade agregada | `decision_criterion` | Conselho §1 (nota) · reescrita aprovada |
| M-08 | Passos curtos, com corte antes | `decision_criterion` | Conselho §4 (小步快跑) · reescrita |
| M-09 | O Rito de Saída | `decision_criterion` | Conselho §1 · ficou |
| M-10 | A Cláusula do Fato Novo | `decision_criterion` · pétrea | Conselho §5 · mudou |
| M-11 | A forma do veredito | `decision_criterion` | Conselho §5 · mudou |
| M-12 | Clareza vence beleza | `decision_criterion` | Conselho §0 · acréscimo |
| M-13 | A causa antes da consequência | `decision_criterion` | Mapa de Decisões · novo |
| M-14 | Preço por minuto de trabalho e por elasticidade (nome provisório) | `decision_criterion` | Jurisprudência + backlog · nome novo |
| M-15 | O para-levar se desenha antes | `decision_criterion` | Conselho (J-22) · novo |
| M-16 | Crescer para durar | `decision_criterion` · pétrea | Conselho §4 · reescrita aprovada |
| M-17 | Embasamento: história, jogo, sem romantismo | `value` | Conselho (linha editorial) · mudou |
| M-18 | Cadência de revisão | `decision_criterion` | Conselho §6 (backlog) · novo |
| M-19 | A Bússola: bebida > lanche > pão | `decision_criterion` | Conselho §1 + Kissaten · mudou de lugar |
| M-20 | O caminho da tensão | `decision_criterion` | Pergunta do dono (02/12) · novo |

E um anexo que não é cláusula: os **instrumentos de medida** (seção 2.1), que o B.I. calcula e a
Anaïs usa.

### M-01 · Capaz de dizer não · `decision_criterion` · pétrea · casa inteira · Conselho (propósito), mudou

- **Enunciado:** toda avaliação tem de ser capaz de dizer não; um método que só aprova não é
  método. Robustez só se prova adversarialmente: quem propõe tenta derrubar a própria proposta
  antes de mostrá-la. Crítica antes de elogio.
- **Testes:** a proposta traz o argumento mais forte contra ela, o filtro que poderia reprová-la e
  o que a falsificaria? Quantas propostas foram recusadas no último trimestre?
- **Falha:** o "parecer" que só acha razões a favor; a refutação de fachada, fraca de propósito.
- **Cumpre:** o veredito do kouglof, que reprovou a aposta "nível panetone" com 400 anos de
  história como prova, e aprovou o mini-kouglof com limite (J-14).
- **Viola:** uma rodada da Anaïs em que todas as propostas passam, mês após mês.
- **Regra tipada:** toda proposta da Anaïs traz `refutation`; a conferência recusa a que não traz
  (plano, §9). A tela de revisão mostra a taxa de recusa.
- **Por que assim:** no Conselho, a frase estava no propósito, fora das regras. Uma regra que não
  é cláusula não se confere. Agora é cláusula, com medida.

### M-02 · O objeto é a necessidade (o Mapa) · `decision_criterion` · casa inteira · Conselho §1, mudou

- **Enunciado:** o que se decide não é o item nem o projeto: é a **necessidade** que ele responde.
  (1) **Escolher as necessidades**: real é a que tem pessoa e momento nomeáveis ("quem almoça
  rápido em dia de semana, 11h a 14h") e serve à casa em pelo menos um de três papéis: identidade
  (é quem somos), topo de funil (traz quem ainda não quer a âncora), motor econômico (paga as
  contas). Papéis diferentes não criam necessidades diferentes. (2) **Uma resposta por
  necessidade**: duas é redundância (uma sai; o desempate é o tempo do dono), nenhuma é lacuna
  (falta criar). Enxugar é tirar sobreposição, nunca cobertura. (3) Cada resposta passa por P-08 e
  P-09.
- **Testes:** qual é a pessoa e o momento? Que papel? Há outra resposta para a mesma necessidade?
- **Falha:** a necessidade inventada para justificar o item ("para quem quer um croissant
  diferente"); a taxonomia sem gente.
- **Cumpre:** a grade de chás quentes que colapsou para uma resposta; a Tea Jelly reprovada como
  SKU próprio e mantida em vaga rotativa (J-18).
- **Viola:** o croque sem presunto, que criaria a redundância que não existia (J-06).
- **Regra tipada:** o mapa é dado (`HouseNeed`); a diretriz ativa cita a necessidade que serve
  (`Guideline.needs`).
- **Por que assim:** três mudanças, todas de simplicidade e de cobertura. (a) O terceiro movimento
  deixou de repetir Excepcionalidade e Legitimidade, que subiram para o Princípio. (b) "Papéis
  diferentes não criam necessidades diferentes", que era um refinamento de 24/07, entrou na
  regra. (c) O Conselho dizia que o mapa governa o mix permanente, mas generalizava o teste para
  iniciativas; aqui ele vale para o mix **e** para as diretrizes, e deixa de ser ideia para ser
  dado. Isso fecha o item "Nomear o mapa de necessidades da casa" do backlog (o desenho; o
  conteúdo começou: as quatro primeiras necessidades foram aprovadas em 02/12/2026).

### M-03 · O Teste da Ausência · `decision_criterion` · casa inteira · Conselho §1, ficou

- **Enunciado:** "se isto sumir amanhã, alguém sente uma falta que nenhuma outra resposta nossa
  consola?" Sim: é necessidade distinta, fica. Não: é redundância, sai. Para iniciativa e
  diretriz: "que necessidade fica órfã?" Se nenhuma, não deveria existir.
- **Testes:** o próprio enunciado, respondido com gente real, não com categoria.
- **Falha:** responder com o rótulo ("ambos são salgados") em vez da experiência.
- **Cumpre:** queijo quente e croque monsieur ficam os dois: conforto nipo × cânone francês.
- **Viola:** cortar o Ciabatta "porque vende pouco" sem perguntar se o Italiano Rústico consola
  quem o pedia (J-12 mediu: os dois são os mais elásticos; mesma necessidade).
- **Regra tipada:** nenhuma.
- **Por que assim:** ficou. Era um teste dentro do Mapa; virou cláusula porque é citado sozinho
  (pelas diretrizes, pelo corte do mix e pela Anaïs).

### M-04 · Estrutura fixa, calibração declarada antes · `decision_criterion` · pétrea · casa inteira · Conselho §2, ficou

- **Enunciado:** a estrutura (o mapa, os filtros, a forma da decisão) não se negocia. O que se
  modula é a calibração: o corte, a lógica entre critérios (E ou OU), a severidade conforme o
  momento (crise aperta, folga alarga). **A calibração se declara antes de extrair o resultado e
  fica registrada com a decisão.** Ajustar o corte depois de ver quem morre é fabricar o
  resultado.
- **Testes:** a calibração estava escrita antes do número sair? Está no veredito?
- **Falha:** a "revisão técnica" do corte depois de ver o ranking.
- **Cumpre:** o veredito do purin: escopo, papel mínimo, lógica E, corte pelo Teste da Ausência e
  desempate pelo tempo do dono declarados antes da extração (J-18). O Tesouro esquecido: a
  calibração do piloto (o preço da rota e a parte de quem a faz) gravada antes da rota sair
  (plano, seção 4.3).
- **Viola:** baixar a meta do almoço no meio do prazo porque a primeira semana foi fraca.
- **Regra tipada:** sim. A diretriz congela a `calibration` ao ativar; a rodada da Anaïs grava as
  réguas antes do quadro; o veredito grava a calibração (plano, seção 4.4.3).
- **Por que assim:** ficou intacta: é a parte mais forte do Conselho. O que muda é que deixou de
  depender de disciplina, e o sistema a garante por três travas: a leitura do dia vira final
  quando o período fecha e nada a reescreve; meta e calibração ficam só leitura depois de ativas,
  e ativar é permissão só do dono; o histórico registra toda edição (plano, seções 4.1 e 4.2).

### M-05 · Os filtros, em ordem · `decision_criterion` · o que pede investimento, capital ou tempo relevante · Conselho §3, reescrita

- **Enunciado:** depois do Mapa (M-02 e M-03), a resposta que pede investimento estrutural,
  capital ou tempo relevante atravessa **seis** filtros, nesta ordem. Reprovou em um, para ali;
  nota alta depois não compensa. Cada filtro é uma cláusula própria (`M-05.1` a `M-05.6`, com
  `order` de 1 a 6), para que o veredito e a conferência citem o filtro que decidiu.
  1. **M-05.1 · Aderência ao Princípio.** A proposta está no eixo do Princípio inteiro (P-01 a
     P-13), como gradiente, julgada pela execução e nunca pelo rótulo? "Isso ainda faz sentido em 2040?"
     Campanha sazonal não justifica investimento estrutural.
  2. **M-05.2 · Gargalo correto.** O investimento ataca o elo que de fato limita a qualidade ou o
     resultado?
  3. **M-05.3 · Fazer ou comprar.** Internalizar só onde o insumo ou a capacidade define a qualidade
     percebida **e** o mercado não entrega (ou entrega mediocridade cara). Se existe fornecedor
     competente, comprar. "O mercado falha, ou eu só quero fazer?"
  4. **M-05.4 · Operação humana.** Duas perguntas. (a) A equipe real (a que é sustentável contratar,
     treinar e reter) dá conta disto no dia a dia: cabe na carga e na capacidade dela, sem hora
     extra fixa? (b) **Prazer de fazer aos 80** (sustentável por
     décadas): "isto ainda me dará prazer de fazer aos 70–80 anos?" (definição abaixo). Construir
     só o que não existe à venda.
  5. **M-05.5 · Disciplina financeira.** Dívida total e serviço da dívida dentro dos limiares da
     casa (os números moram na carga, no banco, só do dono; acima do limiar mais alto, a casa é
     cativa do credor); o retorno ou o prazo de
     retorno dentro do limiar da categoria (calibração, M-04). A ideia passa aqui se **se paga**,
     ou se é **investimento de marca a fundo perdido**, declarado assim e com limite de dinheiro e
     de horas (M-06). Passou do limite, volta ao dono.
  6. **M-05.6 · Ponto único de falha e conformidade.** Nada depende de uma pessoa só, sem herói: o
     que só uma pessoa sabe está escrito, e mais alguém sabe fazer. E a conformidade: equipamento
     próprio tem laudo antes de energizar?
- **Prazer de fazer aos 80, definido** (fonte: *Kissaten & a Casa de Chás*, Notion, 22 a
  25/07/2026; no Conselho, "Filtro dos 80"). A marca se descreve como "operada por um mestre que
  quer estar atrás do balcão aos 80", e a página propõe a pergunta: "Isto ainda me dará prazer de
  fazer aos 70–80 anos? Se não, é provavelmente industrial disfarçado de artesanal → sai." O dono
  fixou o nome e o sentido em 02/12/2026: "'Sustentável por décadas' ok. 'Prazer de fazer aos 80
  anos' também é bom."
  - **O teste é prazer e peso, para o mestre.** O mestre ainda faria isto com gosto, por décadas,
    sem que pese demais? Trabalho todo dia **não reprova sozinho**: com ajuda, pode passar. Nas
    palavras dele, sobre a máquina de soft serve: "Limpa-la pode precisar de mais ajuda, mas se
    ainda der prazer de fazer e nao for tão pesado, é algo que poderia passar, sim."
  - **Reprova** o que tira o prazer ou pesa demais mesmo com ajuda, e o industrial disfarçado de
    artesanal: o cardápio de 166 itens correndo.
  - **Os quatro baldes** da seção *Nelson aos 80* ajudam a responder, sem decidir sozinhos: **A**,
    o time faz sob o padrão do dono (pães, viennoiserie); **B**, o dono faz em lote, de vez em
    quando (mostarda, bacon, antepastos, purin); **C**, monta-se na hora, leve (lanches, balcão
    doce); **D**, vende-se sozinho (despensa, torneira). O que cai em A como olho, em B como ato
    ocasional, ou em C e D, passa com folga.
  - **Passa com folga:** o purin (lote frio, guarda dias, zero minuto no serviço); o kougelhopf
    (pão de forma, sem laminação); a fatiadora (comprada, poupa o braço).
  - A pergunta (a) olha a equipe; esta olha o mestre. "Reduzir esforço não é economia nem
    preguiça: é a única forma de um padrão alto sobreviver ao tempo" (a mesma página).
- **Testes:** a resposta foi filtro por filtro, na ordem, e parou no primeiro "não"?
- **Falha:** começar pelo filtro em que a proposta brilha; compensar uma reprovação com outra
  nota.
- **Cumpre:** moagem própria reprovada no gargalo (o limite é o grão, não a moagem, J-01);
  servidor local reprovado em fazer ou comprar (o mercado entrega link redundante e nobreak,
  J-24).
- **Viola:** começar pelo retorno ("a margem é boa") e só depois perguntar se a proposta está no
  eixo do Princípio e ataca o gargalo certo.
- **Regra tipada:** o M-05.5 tem limiares numéricos e entra como `typed_rule`. Os demais são
  julgamento; a conferência verifica a forma (todos respondidos, na ordem, parando no primeiro
  "não").
- **Por que assim:** é a reconstrução mais funda, em quatro mudanças.
  (a) **Eram sete; são seis.** O antigo Filtro 7 contradizia a própria regra da ordem: se um
  investimento de marca reprova no filtro financeiro, a regra "para ali" o mataria antes de chegar
  ao 7, que existia justamente para aprová-lo. Não é um filtro; é a segunda forma de passar no
  financeiro: em vez de se pagar, ser investimento de marca a fundo perdido, declarado e com
  limite. Virou M-06.
  (b) **A aderência subiu para primeiro.** É a mais barata de avaliar e a que mais mata cedo, e a
  Constituição já diz que o Princípio vem antes do Método. Ela deixou de repetir a lista do eixo
  (Shinise, voz orgulhosa, franco-nipo-brasileira) e passou a ler o Princípio inteiro: uma fonte
  só.
  (c) **O gargalo veio antes de fazer ou comprar**, porque só depois de saber qual é o elo certo
  faz sentido perguntar se a casa deve fazê-lo. E o antigo Filtro 1 foi **estreitado**: o
  Conselho dizia que ele era "o teste da necessidade real no nível estratégico", mas a
  necessidade já passou pelo Mapa; ficou só a pergunta de internalizar ou comprar (o teste BYD).
  (d) **O Prazer de fazer aos 80 entrou no filtro 4**, como segunda pergunta. Ele já era usado
  ali nos vereditos de julho, com o nome "Filtro dos 80", mas a página do Kissaten deixou a
  promoção "a avaliar".
- **Aprovado em 02/12/2026:** (b) a nova ordem, com a aderência primeiro (decisão 14 do plano);
  (a) o antigo Filtro 7 dentro do financeiro, como investimento de marca a fundo perdido
  (decisão 15, M-06); (d) o Prazer de fazer aos 80 dentro do filtro 4,
  com o teste de prazer e peso (decisão 16).
- **Reescrita de 02/12/2026, aprovada no mesmo dia** ("Ponto único de falha e conformidade diz bem
  também ok. A frase é boa."; antes, a pergunta: "opera isto sem herói?" "não se sobrepõe com
  'Ponto único de falha e conformidade'?"). Sobrepunha. Agora o filtro 4 (a) olha a **carga** (a equipe dá
  conta?), e o filtro 6 olha o **conhecimento concentrado** (depende de uma pessoa só?) e a
  conformidade. O "sem herói" ficou só no 6. Fica comum, não pétrea.

### M-06 · Investimento de marca a fundo perdido · `decision_criterion` · casa inteira · Conselho F7, mudou

- **Enunciado:** uma ideia pode ser aprovada sem se pagar, quando ela vale pela marca da casa. Aí
  ela é **investimento de marca a fundo perdido**: **declarada assim** na decisão, e com **limite**
  de dinheiro e de horas. Passou do limite, volta ao dono. Vale também para item de afeto: o mapa
  manda cortar, e mantê-lo é permitido, declarado assim e com limite. "Autoengano é o inimigo."
- **Testes:** a decisão diz que é investimento de marca a fundo perdido? Tem limite de dinheiro e
  de horas? O limite foi respeitado?
- **Falha:** o investimento de marca disfarçado de investimento que se paga ("vai se pagar com o
  tempo").
- **Cumpre:** a Identidade Sonora, aprovada como investimento de marca a fundo perdido, sem
  receita orçada e com limite de horas (J-03); o corte das bebidas prontas, declarado assim
  (J-23).
- **Viola:** justificar a Identidade Sonora pela receita de streaming.
- **Regra tipada:** a diretriz declarada assim (`brand_investment`) exige o limite
  (`brand_limit`); o limite em dinheiro só o dono vê. Os relatórios mostram, à parte, o que a casa
  investe a fundo perdido e quanto do limite já usou.
- **Por que assim:** era o Filtro 7 do Conselho, que reprovava e parava a análise como os outros.
  Aprovado pelo dono em 02/12/2026 (decisão 15): a ideia não é mais um filtro; é a segunda forma de
  passar no filtro financeiro (M-05.5). O nome também é do dono (02/12/2026), pela regra M-12:
  o anterior não dizia o conceito sem explicação.
- **Não é exceção.** A M-06 é a forma de uma ideia passar no filtro financeiro sem se pagar. A
  **exceção declarada** (M-20, saída 3) é outra coisa: o caso que fica fora de uma cláusula, com
  campos próprios. Uma não serve de nome para a outra.

### M-07 · Capacidade agregada · `decision_criterion` · casa inteira · Conselho §1 (nota), reescrita

- **Enunciado:** cada diretriz se aprova sozinha, com o seu veredito (Almoço rápido, Folhado
  infinito, Sal da terra e Tesouro esquecido são quatro aprovações). Mas o mapa, o cardápio e o
  conjunto das diretrizes ativas também se conferem como sistema: a cada ativação, a **soma** do
  que está ativo tem de caber na equipe real. "O mapa soma; a equipe
  não." A válvula preferida é a **rotação em vaga fixa**, que multiplica variedade sem multiplicar
  carga.
- **Testes:** com esta proposta, a soma da carga por área cabe? Quantas metas de melhorar estão
  ativas ao mesmo tempo?
- **Falha:** aprovar quatro boas ideias de uma vez num time de cinco.
- **Cumpre:** os bichinhos em vaga rotativa (J-07); o kegerator com duas vagas, que impõe a
  rotação pela física (J-17).
- **Viola:** ativar Almoço rápido, Folhado infinito, Sal da terra e Tesouro esquecido como metas de
  melhorar, todas na Produção, no mesmo mês.
- **Regra tipada:** limite de metas de melhorar ativas ao mesmo tempo: **1 por área, no máximo 3 na
  casa**. É a calibração inicial, aprovada pelo dono em 02/12/2026 ("avaliar depois"), e se revê
  na primeira releitura trimestral (M-18) com a carga medida. A soma de `load_minutes_day` por
  área aparece na ativação (estimada até existir a tabela SKU × minutos).
- **Por que assim:** no Conselho era uma nota de escopo, nascida em 17/07 de um furo real ("nada
  auditava a carga agregada"). Uma regra que já evitou um erro não pode morar em nota de rodapé.
  A pergunta do dono, 02/12 ("Almoço rápido, Folhado infinito, Sal da terra e Tesouro esquecido
  seriam aprovadas separadamente, confere?"), virou a primeira frase do enunciado: sim, cada uma
  sozinha; a M-07 confere a soma. **Aprovada como está na segunda rodada (02/12/2026).**

### M-08 · Passos curtos, com corte antes · `decision_criterion` · lançamentos, metas de melhorar · Conselho §4 (小步快跑), reescrita

- **Enunciado:** todo lançamento tem um prazo de teste e um número de corte, escritos antes.
  Vendeu, fica; não vendeu, sai pelo Rito (M-09).
- **Testes:** qual é o prazo? Qual é o número? Estavam escritos antes de começar?
- **Falha:** o teste sem data; o número escolhido depois de ver a venda.
- **Cumpre:** Almoço rápido: +5 por dia até 31/01/2027. Bateu, vem o passo seguinte (+10 até
  31/03/2027); não bateu, sai.
- **Viola:** "vamos ver como vai".
- **Regra tipada:** a meta de melhorar tem data e número de corte.
- **Por que assim:** o dono, 02/12: "parece super burocrático! tem como deixar algo mais pé no
  chão??" Ficou em duas frases, na língua do balcão. O que o texto anterior detalhava (a tiragem
  limitada, o protocolo) continua valendo pelo sistema: a diretriz guarda a data e o número.
- **Proposta nova do enunciado** (o dono, segunda rodada: "Agora ficou muito seco"; o meio-termo
  entre o texto antigo e a frase única, para o visto dele): "Todo lançamento começa com duas
  coisas escritas antes: até quando vai o teste e quanto ele precisa vender. Chegou a data,
  olha-se o número: vendeu, fica; não vendeu, sai pelo Rito, com aviso e uma última fornada digna.
  Esticar o prazo é decisão nova, escrita com o motivo, nunca o teste que segue porque ninguém
  olhou. Da casa: a forma fatiada (J-11) entrou com o corte escrito, menos de 80% vendido em 3
  semanas e sai."

### M-09 · O Rito de Saída · `decision_criterion` · catálogo, diretrizes · Conselho §1, ficou

- **Enunciado:** a entrada tem métrica; a saída tem rito. O que sai (um item, uma diretriz) tem
  data anunciada, a última fornada digna, e a falta de quem o amava honrada, não ignorada: quem
  amava o item removido é dos clientes mais fiéis. "A elegância é mais testada na morte de um item
  do que no lançamento."
- **Testes:** há data? Quem é avisado, e como? O que acontece com o que dependia dele?
- **Falha:** o item que some da vitrine sem aviso; a diretriz que para de ser medida sem ninguém
  dizer.
- **Cumpre:** o Porquinho dos bichinhos, que "já morreu de fato" (30 unidades por ano), sai com
  rito (J-13).
- **Viola:** tirar um SKU do Storefront numa segunda sem nota.
- **Regra tipada:** a diretriz passa por `ending` com o `exit` preenchido antes de `ended`.
- **Por que assim:** ficou, e passou a valer também para a diretriz.

### M-10 · A Cláusula do Fato Novo · `decision_criterion` · pétrea · toda a jurisprudência · Conselho §5, mudou

- **Enunciado:** todo veredito se revisa mediante fato novo sobre execução ou dado, e **somente**
  mediante fato novo. Vale para veredito, não para cláusula: cláusula muda por versão nova
  aprovada pelo dono, e a pétrea só por emenda declarada. Insistência, pressão ou humor não movem veredito. A regra mata o dogmatismo
  (o veredito que ignora a informação nova) e a pendulação (o que oscila com o último argumento).
- **Testes:** qual é o fato novo, e por que não existia na data do veredito?
- **Falha:** chamar de fato novo um argumento velho dito com mais força.
- **Cumpre:** a Coffee Cola, condenada pelo rótulo e revertida quando a execução foi conhecida
  (J-05); a diligência do Purin à la mode reaberta quando o dono lembrou que a casa já usa sorvete
  no frappé (J-19).
- **Viola:** a Anaïs repropor o canelé um mês depois do "não" por saturação de moda, sem número
  novo.
- **Regra tipada:** a conferência recusa proposta **da Anaïs** que casa com um veredito recusado
  ou estacionado sem `new_fact`. Quando é o **dono** quem revê um veredito, o sistema pede o fato
  novo por escrito e **não impede** a revisão sem ele: registra, e o histórico mostra "revisto sem
  fato novo" (decisão 12, 02/12/2026). A palavra é de quem decide; a memória é do sistema.
- **Por que assim:** no Conselho morava na Jurisprudência. Mas é a regra de **como** se revisa, e
  isso é método. A Jurisprudência só a cumpre.

### M-11 · A forma do veredito · `decision_criterion` · toda decisão · Conselho §5, mudou

- **Enunciado:** todo veredito registra: o que se decidiu (aprovado, aprovado com condições,
  reprovado, mantido, estacionado), a **razão dominante** numa frase, a **calibração usada**, as
  **condições**, o que o **falsificaria** (que é também o fato novo que o **reverteria**) e os
  precedentes que pesaram.
- **Testes:** os seis campos estão lá?
- **Falha:** o veredito longo sem razão dominante; o veredito sem "o que reverteria", que vira
  dogma.
- **Cumpre:** o servidor local (J-24), com a reversão escrita: "fibra e 4G caindo juntos com
  frequência, mesmo com o failover".
- **Viola:** "aprovado, ótima ideia".
- **Regra tipada:** é a forma do `HouseVerdict` (plano, seção 4.4.6).
- **Por que assim:** o Conselho pedia três campos (veredito, razão dominante, calibração). Os
  vereditos de agosto a outubro, sozinhos, passaram a escrever "falsificável por" e "o que
  reverteria". A prática melhorou a regra; a regra agora alcança a prática. As duas perguntas
  olham o mesmo fato (o que, se acontecer, derruba o veredito), e por isso são um campo só
  (`falsifiable_by`).

### M-12 · Clareza vence beleza · `decision_criterion` · nomes de item, de cláusula, de diretriz · Conselho §0, acréscimo

- **Enunciado:** **semântica importa**: a palavra certa é parte da decisão e do trato. O nome
  entrega o conceito sem explicação. Clareza vence beleza, e beleza só
  desempata. Jargão vale quando é o termo que melhor entrega.
- **Testes:** quem chegou agora entende o nome sem a nota?
- **Falha:** o nome poético que engana ("Linhagem"); o nome técnico que ninguém da equipe usa.
- **Cumpre:** "Teste da Ausência" (o teste não remove nada; examina a ausência); "topo de funil",
  mantido depois de testar as alternativas.
- **Viola:** chamar de "panetone" o que não é (J-14 condicionou o nome).
- **Regra tipada:** nenhuma.
- **Por que assim:** ficou. Este rascunho a aplicou a si mesmo: "alavancagem", nos recusados, virou
  "dívida para capacidade especulativa" (M-16), porque o Almanaque do Naval usa "alavancagem" no sentido
  oposto (código e conteúdo, que se multiplicam sem pedir licença) e o mesmo nome com dois
  sentidos é exatamente o que a regra proíbe. **Acréscimo de 02/12/2026**, a pedido do dono
  ("Faltou declarar de alguma forma que 'semântica importa', isso seria aqui?"): "semântica
  importa" abre o enunciado. Mora aqui, e não no P-04, porque esta é a cláusula que julga nomes e
  palavras; nos dois lugares, seria a mesma regra duas vezes. O resto da cláusula foi aprovado
  como está.

### M-13 · A causa antes da consequência · `decision_criterion` · reestruturações, decisões encadeadas · Mapa de Decisões, novo

- **Enunciado:** em decisões encadeadas, decide-se a causa antes da consequência, e a ordem se
  escreve antes de começar. Uma emergência corre num trilho próprio, que não espera o plano, sem
  virar o plano. A decisão que espera um dado espera o dado, não um palpite.
- **Testes:** esta decisão é causa ou consequência de outra? Há um trilho de emergência separado?
  Que dado a destrava?
- **Falha:** começar pela consequência porque é a mais urgente de anunciar.
- **Cumpre:** "corte de mix primeiro, equipe menor como consequência" (o veredito da equipe 8 em
  5x2, J-10, e o Mapa de Decisões da Reestruturação).
- **Viola:** reduzir a equipe antes de o cardápio caber nela.
- **Regra tipada:** nenhuma.
- **Por que assim:** é o método que o Mapa de Decisões da Reestruturação usou em agosto e que não
  estava no Conselho. Funcionou; vira regra.

### M-14 · Preço por minuto de trabalho e por elasticidade (nome provisório) · `decision_criterion` · `pricing` · Jurisprudência + backlog, nome novo

- **Enunciado:** (1) Quando o insumo é uma fração pequena do preço (o veredito das sodas mediu
  abaixo de 5%), o preço se defende por minutos de mão de obra e por forma, nunca por volume
  servido; ataca-se o preço reduzindo minutos, não aumentando a etiqueta. Nesse caso, subir a
  qualidade do insumo é a alavanca de excepcionalidade mais barata da casa. (2) Não se cobra mais
  pelo mais fácil: itens da mesma linha têm o mesmo preço (P-04). (3) O apelo se mede pela
  **elasticidade**, não pela venda bruta, que é viciada pela exposição ("vendemos o que
  ofertamos"). (4) Preço nunca testado é hipótese, não fato: o café parado em 9% há três anos pode
  ser preço.
- **Testes:** qual fração do preço é insumo? Qual é a elasticidade medida? O preço já foi testado?
- **Falha:** precificar por custo mais margem fixa num item em que o custo não importa; subir o
  preço do item elástico.
- **Cumpre:** o croissant e o pain au chocolat com elasticidade positiva (+12% a 15% de preço com
  mais volume, J-09).
- **Viola:** subir o Caranguejo 17% e perder 69% do volume sem métrica antes (J-13 mandou decidir
  conscientemente).
- **Regra tipada:** nenhuma; a elasticidade e a margem por minuto são instrumentos (seção 2.1).
- **Por que assim:** o backlog do Conselho dizia "princípios de precificação: o framework não os
  contempla". Eles existiam, espalhados em três vereditos (sodas, seis heróis, casting dos
  individuais). Juntá-los é reconstruir com o que já foi decidido, sem inventar. O dono aprova se
  viram regra (lote 5). **Aprovado em 02/12/2026** ("blz, vamos ver"): vira regra, e a primeira
  releitura trimestral (M-18) confere se ela decidiu bem.
- **O nome** (o dono, 02/12: "não diz bem o que está descrito"). Na segunda rodada ele escolheu,
  provisório, **Preço por minuto de trabalho e por elasticidade**: "Vou escolher um, mas não
  considero o ideal ainda". Três nomes novos voltam a ele, pela M-12 (a palavra certa, sem jargão
  que peça explicação):
  1. **Preço pelo trabalho, confirmado pelo cliente** (recomendado): "trabalho" diz minutos e
     forma; "confirmado pelo cliente" diz a elasticidade e o "preço nunca testado é hipótese" sem
     a palavra técnica.
  2. **O minuto faz o preço, a venda confere**: curto e de balcão, mas "a venda confere" lembra a
     venda bruta, que a própria cláusula diz ser viciada pela exposição.
  3. **Cobrar o trabalho, não o tamanho**: forte na primeira regra, mas perde o teste do preço.

### M-15 · O para-levar se desenha antes · `decision_criterion` · `catalog` · Conselho (J-22), novo

- **Enunciado:** todo item novo nasce com a versão para levar pensada desde a concepção, não
  anexada depois. Embalagem improvisada é a costura aparente que denuncia o improviso.
- **Testes:** como este item viaja? Em que recipiente? Com que validade?
- **Falha:** o item que só existe no salão porque ninguém pensou na rua.
- **Cumpre:** o purin coalhado no vidro de venda: um processo serve salão e rua.
- **Viola:** cortar a bebida pronta da geladeira antes de a soda da casa ter formato para levar
  (J-23 condicionou o corte exatamente a isso).
- **Regra tipada:** nenhuma.
- **Por que assim:** o Conselho a chamou de "lei da casa" em 24/07 e a deixou "candidata a nota de
  escopo do §1". Uma lei que já decidiu um caso (o corte das bebidas) é cláusula.

### M-16 · Crescer para durar · `decision_criterion` · pétrea · casa inteira · Conselho §4, reescrita

- **Enunciado:** a casa precisa crescer e criar riqueza, porque ficar parada também ameaça a
  durabilidade: o custo e a concorrência andam. Ela prefere durar a crescer a qualquer custo, e
  por isso escolhe como cresce.
  - **Riqueza antes de dinheiro e de status:** o que vale é o que rende sem depender da hora do
    dono (a receita que se repete, a marca, a equipe que opera sem ele, o sistema).
  - **Jogos longos, com gente de longo prazo** (cliente, equipe, fornecedor), onde o ganho se
    compõe com o tempo.
  - **A alavancagem que não pede licença** (código, mídia, receita, marca) antes da que pede
    (capital e trabalho alheio).
  - **O que a casa recusa**, por ameaçar a durabilidade: (1) **dívida para capacidade
    especulativa**; dívida só para ativo que se paga com folga, mesmo com a Selic do Brasil, e
    dentro dos limiares do M-05.5; (2) **escala-ou-morte**: crescer porque parar seria morrer;
    (3) **guerra de preço** deflacionária.
- **Testes:** isto cria riqueza (rende sem a hora do dono) ou só o dinheiro do mês? O ganho se
  compõe com o tempo? A dívida paga um ativo que se paga com folga na Selic de hoje? A proposta
  depende de crescer para sobreviver, ou de baixar preço para tomar mercado? E se a casa não
  fizer nada: ela dura?
- **Falha:** dos dois lados. O atalho (a dívida "pequena e temporária" para capacidade, o
  desconto permanente) e a imobilidade (recusar todo crescimento em nome da tradição, como se a
  casa não estivesse no Brasil).
- **Cumpre:** crescer por densidade (mais valor por assento-hora, por minuto); os equipamentos
  próprios que se pagam em uso diário por décadas (J-02); o próprio Shopman, sistema que trabalha
  sem a hora do dono.
- **Viola:** desconto permanente para "competir com a padaria do bairro"; financiar uma segunda
  loja para "não perder o momento".
- **Regra tipada:** a conferência da Anaïs recusa proposta cuja medida dependa de um dos três
  recusados (plano, §9). O M-05.5 confere os limiares de dívida.
- **Por que assim:** o dono, 02/12: "Nome ruim... Não queremos crescer a qualquer custo,
  preferimos durar... Mas sim, precisamos criar riqueza/valor... Não estamos no Japão! Estamos no
  Brasil!!! Com os dois pés no chão. Isso pode sim ameaçar a propria durância do negócio...
  Reconsidere, reescreva... Depois disso, pode virar pétrea." Ele pediu para rever com as ideias
  do Almanaque do Naval; elas entram com palavras da casa (riqueza acima de dinheiro e status;
  jogos longos com gente de longo prazo; alavancagem sem permissão), por decisão dele, e o livro
  continua sendo embasamento dele, não regra (M-17). O antigo "O que a casa recusa" virou a
  última parte do enunciado: a recusa agora tem o porquê (a durabilidade) e o outro lado (não
  crescer também ameaça). **Aprovada pelo dono em 02/12/2026, na segunda rodada, e virou pétrea.**

### M-17 · Embasamento: história, jogo, sem romantismo · `value` · análise estratégica · Conselho (linha editorial), mudou

- **Enunciado:** a análise da casa usa **história preditiva** (a taxa-base do passado antes do
  caso: o que costuma acontecer com coisas assim?), **teoria dos jogos** (qual é a jogada do outro:
  o concorrente, o fornecedor, o cliente?) e nenhum romantismo (número sem fonte não entra; a
  vontade de que dê certo não é argumento). Os mecanismos importados entram onde servem:
  integração seletiva (BYD) no filtro de fazer ou comprar; operação orientada a dados (Luckin) no
  B.I. e na Anaïs; passos curtos (小步快跑) em M-08; relação de longo prazo com dois ou três
  fornecedores-âncora (guanxi) nas compras.
- **Testes:** qual é a taxa-base? Qual é a resposta provável do outro? De onde vem cada número?
- **Falha:** a analogia bonita sem taxa-base; o plano que supõe que o concorrente não reage.
- **Cumpre:** o kouglof: 400 anos de disponibilidade na França sem sair da Alsácia é freio
  intrínseco, não acaso (história preditiva, J-14). Os equipamentos próprios: "o concorrente
  copia o cardápio em semanas, não copia o forno que não está à venda" (teoria dos jogos, J-02).
- **Viola:** "o purin vai ser o novo cinnamon roll" sem olhar onde ele está no ciclo de moda.
- **Regra tipada:** a linhagem dos números da Anaïs (todo número aponta para o quadro) é a face
  tipada do "sem romantismo".
- **Por que assim:** o Conselho tinha a linha editorial numa frase do propósito, sem dizer como
  se usa. Aqui ela vira o que se pergunta. A tabela de mecanismos deixou de ser uma lista à parte:
  cada mecanismo mora na cláusula que alimenta (simples: uma fonte por regra).
  **O Almanaque do Naval** entra como embasamento **do dono**, não da casa: é a referência que a
  Anaïs usa na conversa com ele (julgamento acima de esforço; conhecimento específico, que não se
  ensina e vem da curiosidade genuína; alavancagem de código e de conteúdo, que se multiplica sem
  pedir licença; jogos longos com gente de longo prazo; responder pelo próprio nome). Nunca é regra
  para a equipe e nunca aparece numa diretriz. Várias ideias dele já moram aqui com outro nome
  (o jogo longo é P-07; o guanxi é o "gente de longo prazo"; o próprio Shopman é alavancagem de
  código), e por isso ele enriquece o dono sem duplicar a Constituição.

### M-18 · Cadência de revisão · `decision_criterion` · o mapa, a Constituição, a jurisprudência · Conselho §6 (backlog), novo

- **Enunciado:** o mapa e a Constituição se releem num ritmo combinado, não quando alguém lembra.
  Proposta: a cada estação (trimestral), numa sessão do dono com a Anaïs, que traz as lacunas e
  redundâncias do mapa, as cláusulas sem diretriz, os vereditos com condição vencida e a taxa de
  recusa (M-01).
- **Testes:** quando foi a última releitura? O que ela mudou?
- **Falha:** a Constituição que envelhece sem que ninguém perceba.
- **Cumpre:** (nenhum caso ainda; a cadência é nova.) A releitura não toca as pétreas.
- **Viola:** um veredito com "falsificável por: 3 semanas" que ninguém conferiu em 3 meses.
- **Regra tipada:** a releitura gera um lembrete pelo bus do `OperatorAlert`, só ao dono.
- **Por que assim:** era item aberto do backlog do Conselho ("o mapa é relido em ritmo definido,
  não ad hoc"). **Aprovado em 02/12/2026:** trimestral, numa sessão do dono com a Anaïs. A
  releitura também traz as tensões abertas (M-20).

### M-19 · A Bússola: bebida > lanche > pão · `decision_criterion` · `catalog`, `production`, `pricing` · Conselho §1 + Kissaten, mudou de lugar

- **Enunciado:** as respostas se projetam, se precificam e recebem o tempo do dono nesta ordem:
  bebida, depois lanche, depois pão. Ordem por margem e por esforço, nunca por receita por
  unidade. O pão continua a âncora de identidade e de fluxo; a ordem não muda quem a casa é.
- **Testes:** a decisão começou pelo elo de melhor resultado por minuto, ou pelo hábito?
- **Falha:** ler a Bússola como corte de custo ou "preguiça" (o próprio dono: "é a arquitetura
  que faz um padrão alto sobreviver ao tempo").
- **Cumpre:** a linha de sodas: a melhor margem por minuto de mão de obra da casa (J-17, estimada
  no veredito; o número, no B.I. do dono).
- **Viola:** desenhar o cardápio novo a partir da lista de pães de sempre e encaixar a bebida
  depois.
- **Regra tipada:** nenhuma.
- **Por que assim:** ficou na substância. Aparecia no Conselho e no Kissaten, e o próprio dono a
  chama de "princípio-mestre do novo cardápio"; mas o que ela faz é ordenar decisões (o que se
  projeta, se precifica e recebe tempo primeiro), e critério de decisão mora no Método. A
  identidade que ela protege (o pão como âncora) segue no Princípio (P-05, P-06).

### M-20 · O caminho da tensão · `decision_criterion` · toda a Constituição · pergunta do dono (02/12), novo

- **Enunciado:** quando um caso atravessa o método e esbarra numa cláusula que os fatos põem em
  dúvida, ninguém passa por cima da cláusula: a **tensão se registra, e o dono decide**. Há quatro
  saídas, e só o dono escolhe entre elas.
  1. **Versão nova**, se a cláusula é comum. A Anaïs propõe a redação nova em rascunho, com o
     caso que a motivou.
  2. **Emenda declarada**, se a cláusula é pétrea. A Anaïs não propõe a mudança; só aponta a
     tensão e os fatos.
  3. **Exceção declarada**, com a cláusula intacta. O veredito escreve a exceção em campos
     próprios: o **escopo** (o que fica de fora da regra), o **limite** (até onde) e a **data de
     revisão** (quando volta ao dono), e cita a cláusula em tensão. Não é a M-06: aquela é a forma
     de passar no filtro financeiro sem se pagar; esta é o caso que fica fora de uma cláusula.
     Exceção não é precedente: uma proposta que a cita para abrir outra não passa na
     conferência.
  4. **O caso se ajusta**: muda a execução para caber na cláusula, ou sai pelo Rito (M-09).
- **Toda tensão aberta volta** na releitura trimestral (M-18) até ter uma das quatro saídas.
- **Testes:**
  - Qual cláusula está em tensão, e qual fato a põe em dúvida?
  - É comum ou pétrea?
  - A exceção tem escopo, limite e data de revisão escritos?
- **Falha:**
  - A exceção silenciosa: o item fica, ninguém escreve por quê, e a cláusula perde força sem que
    ninguém a tenha mudado.
  - O lado oposto: reescrever a cláusula para caber um caso só.
- **Cumpre:** a Coffee Cola (J-25). Ela leva caramelo classe IV (E150d), e a P-12, pétrea,
  reprova aditivo de fábrica. O dono decidiu: "pode continuar em regime de exceção, por demanda,
  sem alterar nada na constituição". É a saída 3: a P-12 fica intacta; a Coffee Cola fica fora
  dela em exceção declarada (escopo: só sob pedido, sem lote programado; limite e data de revisão
  escritos no veredito), e a tensão volta a cada releitura.
  - Caminho para fechar a tensão, quando o dono quiser: o caramelo feito na casa. Caramelizar é
    processo de cozinha, e a própria P-12 o declara natural; é a saída 4.
- **Viola:**
  - Manter a Coffee Cola sem registro.
  - Ou propor "abrir uma exceção de aditivo para bebidas autorais" citando a Coffee Cola como
    precedente.
- **Regra tipada:** o veredito tem `tensions` (as cláusulas em tensão, cada uma com a saída
  escolhida) e, na exceção, os campos próprios (`exception`: `scope`, `limit`, `review_on`); a conferência recusa proposta que cita uma exceção como precedente; a releitura
  lista as tensões abertas.
- **Por que assim:** a pergunta do dono, 02/12: "Eventualmente teriam casos que correriam o
  percurso 'todo' ao ponto de eventualmente sugerir reavaliação de uma clausula
  superior/anterior?" Sim. Sem um caminho escrito, sobram dois erros: a cláusula que ninguém
  questiona, mesmo quando os fatos mudaram (dogma), e a cláusula que cede, caso a caso, sem
  ninguém a mudar (erosão). O caminho mantém o que M-10 já diz (fato novo revisa veredito, não
  cláusula) e dá ao fato que põe uma cláusula em dúvida um lugar para ir: a tensão, e dela a
  versão, a emenda, a exceção ou o ajuste.

### 2.1 Anexo: os instrumentos de medida (não são cláusulas)

São as réguas que a casa já usou nos vereditos e que o B.I. calcula para a Anaïs. Não decidem
nada sozinhas; dão número às cláusulas.

| Instrumento | O que mede | Onde já foi usado | De onde o B.I. tira |
|---|---|---|---|
| **Margem por minuto de mão de obra** | margem por minuto ativo de trabalho | sodas (o número, estimado no veredito, no B.I. do dono), purin, linha de forma | ficha técnica + tabela SKU × minutos (pendente, só o dono faz) |
| **RevPASH** | faturamento por assento-hora | métrica-mãe da cafeteria (Mapa de Decisões, 17/08) | venda por hora ÷ (24 assentos × horas) |
| **Elasticidade** | variação de volume pela de preço | núcleo inelástico (−4,9% de volume para +14,8% de preço), heróis, Ciabatta × Italiano | histórico de preço e venda (Yooga até 20/07, depois Shopman) |
| **Efeito-cesta (attach)** | o que um item leva junto, e o tíquete | linha de forma (+27% no tíquete), Madeleine como par nº 1 | itens por venda |
| **Perfil de viralidade (6 traços)** | individual, tíquete baixo, contraste de textura, gratificação numa mordida, forma fotogênica, e a posição no ciclo de moda | kouglof, purin, canelé | julgamento, com a taxa-base (M-17) |
| **Densidade** | valor por m², por hora de forno, por assento-hora | Shinise (P-07) e o filtro financeiro | combinação das acima, com linha de base a medir |

Estas réguas fecham, como desenho, três itens do backlog do Conselho ("métrica padrão de
densidade com baseline", "medir a fatia real das bebidas prontas", "frappé é o primeiro item a
provar número"). Os números em si esperam a F0 do plano (a importação do Yooga de volta).

---

## 3. Jurisprudência (o que a casa já decidiu)

Os vereditos do Conselho entram **como foram decididos**: não se reaprova o que o dono já decidiu
(decisão 8 do plano). Cada veredito cita as cláusulas desta reconstrução que ele aplica (a coluna
"Cláusulas aplicadas": as decisões de julho a outubro usaram as regras com outro nome, e a
coluna diz qual cláusula de hoje carrega cada uma). Cada um ganha um `ref` estável e o **estado de hoje**, que é a única coisa
que o dono confere neste lote: vigente, cumprido, superado (por qual) ou parado.

| ref | Data | Assunto | Veredito | Razão dominante | O que o reverteria | Cláusulas aplicadas | Estado hoje (o dono confirmou em 02/12/2026) |
|---|---|---|---|---|---|---|---|
| J-01 | 07/2026 | Moagem própria | Reprovada como suprimento; sobrevive só como nicho integral, depois dos equipamentos | Gargalo errado: o limite é o grão, não a moagem | Equipamentos próprios provados | M-05.2 | vigente |
| J-02 | 07/2026 | Equipamentos próprios (Síntese Shokunin) | Aprovados com condições (documentação, laudo, só o que não existe à venda) | Mercado ausente; moat físico | – | M-05.3, P-07 | vigente |
| J-03 | 07/2026 | Identidade Sonora | Aprovada como investimento de marca a fundo perdido, com limite; receita reprovada como justificativa | Vale pela marca, não pela receita | Clareza no litígio sobre IA musical (publicação congelada) | M-06 | vigente |
| J-04 | 17/07 | Enxugamento do mix | "Maximizar necessidades por item"; "parece rede" reprovado como critério | Julgava rótulo, não execução | – | M-02, M-03 | vigente (virou M-02) |
| J-05 | 17/07 | Coffee Cola | Aprovada como assinatura autoral | Caso BYD aplicado a bebida; origem do Fato Novo | – | P-09, M-10 | revisto pelo J-25 (02/12/2026) |
| J-06 | 17/07 | Queijo quente | Mantido; croque sem presunto rejeitado | Anti-rótulo; Teste da Ausência passa | – | P-09, M-03 | vigente |
| J-07 | 17/07 | Catálogo de pães 40 → ~28–30 | Colapso de formato e rotação em vaga fixa | Redundância real | Testes da Ausência no balcão | M-02, M-07 | **pendente**: os cinco Testes da Ausência no balcão |
| J-08 | 17/07 | Princípio da equipe real | Emenda ao Filtro 4 + capacidade agregada | Nada auditava a carga agregada | – | M-07, M-05.4 | cumprido (M-07) |
| J-09 | 21/07 | Redução por trabalho × apelo; seis heróis | Aprovada com condições; heróis por necessidade, nunca por facilidade | Elasticidade como medida anti-circular | – | M-14, M-02 | vigente (virou M-14) |
| J-10 | 21/07 | Equipe 8 + escala 5x2 | Aprovada como direção, com sequência obrigatória | Corte de mix primeiro; equipe como consequência | Shopman alpha (reavaliar) | M-13, M-05.4 | **em execução**: o horário novo (ter a sáb, 9h às 17h, desde 15/12/2026) é a virada deste veredito; ver a nota abaixo |
| J-11 | 21/07 | Linha de forma fatiada | Aprovada com condições (premium, ≤ 5 min/pão) | Demanda real, efeito-cesta | > 8 min/pão; sell-through < 80% em 3 semanas | M-08, P-05 | vigente |
| J-12 | 21/07 | Ciabatta × Italiano Rústico | Mesma necessidade; colapsar em um | Os dois mais elásticos do cardápio | – | M-03, M-14 | **em análise, com fato novo do dono** (nota abaixo) |
| J-13 | 22/07 | Casting dos individuais | Melon Pan herói doce; Hot Dog Vienna herói salgado condicionado; Porquinho sai com rito; Caranguejo decide-se | Elasticidade + necessidade | – | M-14, M-09 | vigente (o Hot Dog Vienna é obrigatório no Sal da terra) |
| J-14 | 23/07 | Kouglof | Reprovado como aposta nível panetone; mini-kouglof e híbrido natalino aprovados com condições | 400 anos sem sair da Alsácia (história preditiva) | Blind test e sell-through dez/2026 | M-17, M-12 | **fica para o Natal de 2027** |
| J-15 | 24/07 | Linha do creme (escopo) | Earl Grey só em purin e sorvete; o resto estacionado | Simples é conquista; capacidade agregada | – | P-02, M-07 | vigente |
| J-16 | 24/07 | Cereja | Amarena Fabbri; marasquino fluorescente reprovado | Legitimidade | – | P-09 | vigente |
| J-17 | 24/07 | Linha de sodas | Um preço por 200 ml, o mesmo na linha (o valor, no B.I. do dono) | Melhor margem por minuto medida; não se cobra mais pelo mais fácil | – | M-14, M-19 | vigente (virou M-14) |
| J-18 | 24/07 | Purin; Tea Jelly | Purin aprovado com condições; Tea Jelly só em vaga rotativa | Excepcionalidade; uma resposta por necessidade | Sell-through < 80% em 3 semanas; > 3 min/un | P-08, M-02 | vigente |
| J-19 | 24/07 | Sorvete; soft serve; à la mode | Uma baunilha, sem grade; soft serve reprovado como acessório; à la mode estacionado | Perde tecnicamente nas três posições (colapsa na cream soda, derrete sobre o purin) e é acessório, sem volume próprio; o gargalo é conservar | Soft serve virar resposta com volume próprio | M-05.2, M-02 | vigente (a razão não é mais o Prazer de fazer aos 80: com ajuda na limpeza, o dono diz que ele poderia passar nesse teste) |
| J-20 | 24/07 | Dois refinamentos | "Papéis diferentes não criam necessidades diferentes"; "gordura é o veículo do aroma" | Ferramenta | – | M-02 | cumprido (o primeiro virou M-02) |
| J-21 | 28/08 | Fila de espera | Encomenda cobra antes; fornada do dia não cobra a vaga | "Generosidade onde é barata, firmeza onde é cara" | Fornada dimensionada pela fila | P-04, M-06 | vigente **e no código** (#392 e #390, mergeados em 08/2026) |
| J-22 | 24/07 | Regra do para-levar | Lei da casa | Delivery estagnado; costura aparente | – | M-15 | cumprido (virou M-15) |
| J-23 | 17/08 | Corte das bebidas prontas | Corte total reprovado; corte estreito com condições, declarado investimento de marca a fundo perdido | Comida de verdade (P-12); o delivery reprova o corte total | Soda da casa com formato para levar | P-12, M-06, M-15 | vigente |
| J-24 | 10/10 | Servidor local | Reprovado; viável só como "balcão que não para" | Fazer ou comprar: o mercado entrega link e nobreak | Fibra e 4G caindo juntos, com failover | M-05.3, M-11 | vigente |
| J-25 | 02/12/2026 | Coffee Cola (revisa o J-05) | Mantida em regime de exceção, por demanda: exceção declarada (escopo: só sob pedido, sem lote programado; limite e data de revisão no veredito); a Constituição não muda | Fato novo: produção esporádica (J-17) e o E150d, não conforme à P-12. Tensão declarada com a P-12, pétrea; saída 3 de M-20 | O caramelo feito na casa no lugar do E150d (fecha a tensão), ou a demanda sumir (Rito, M-09) | P-12, M-10, M-20 | vigente, com a tensão aberta |

**Uma nota sobre J-12, o fato novo do dono (02/12/2026).** "A procura é alta pelo italiano, mas
fazemos pouco... elasticidade do preço... Ciabatta tem identidade... difere muito da
concorrência. Italiano aproxima um pouco mais da comparação. Ciabatta, estratégico. Italiano,
pragmático. Dúvida cruel!" O colapso em um item fica em análise: a coordenação mede no B.I. a
procura e a elasticidade dos dois e leva ao dono.

**Uma nota sobre J-10 e o horário novo** (estado confirmado pelo dono em 02/12/2026). O dono decidiu a virada única (fechar a segunda e
cortar a última hora de uma vez) para **terça, 15/12/2026**: "Vamos virar oficialmente dia 15 de
dezembro (prazo legal é dia 16)". O horário está decidido. O Mapa de Decisões de agosto listava
condições para essa virada; o dono não as reconhece como condição, e elas não entram aqui. Fica uma
medida, não uma precondição: a fatia do faturamento entre 17h e 18h por dia da semana, e a da
segunda-feira, saem do histórico do Yooga (até 20/07) como **linha de base**, para a Anaïs, ou o
B.I. antes dela, comparar o antes e o depois da virada.

---

## 4. O backlog de refinamento do Conselho, item por item

| Item do backlog (Conselho §6) | Destino nesta reconstrução |
|---|---|
| Medir a fatia real das bebidas prontas | Instrumento (seção 2.1); número na F0 |
| Nomear o mapa de necessidades da casa | Desenho fechado (M-02, `HouseNeed`); as quatro primeiras necessidades aprovadas em 02/12/2026 |
| Rodar os cinco Testes da Ausência no balcão | Segue aberto, operacional (J-07) |
| Lista SKU a SKU do catálogo enxuto | Segue aberto, operacional (J-07) |
| Frappé é o primeiro item a provar número | Instrumento (seção 2.1); número na F0 |
| Shortlist "fenomenais" e o 6º traço | O perfil de viralidade virou instrumento (seção 2.1); kouign-amann e a cadeia pão-plataforma seguem como diligência |
| Curadoria da baunilha | Segue aberto, operacional (J-19) |
| Tarte au fromage blanc (Käskueche) | Segue aberto, diligência própria |
| Promover a Regra do para-levar | Feito: M-15 |
| Princípios de precificação | Feito: M-14 (aprovado em 02/12/2026) |
| Cadência de revisão do mapa | Feito: M-18, trimestral (aprovado em 02/12/2026) |
| Thresholds de ROI/payback por categoria | Vira calibração do filtro 5 (M-05); a Anaïs propõe os números pelos dados, o dono fixa |
| Métrica padrão de densidade com baseline | Instrumento (seção 2.1); linha de base na F0 |
| Contratos-âncora (guanxi) no Buyman | Segue aberto (M-17 diz onde o guanxi mora) |
| Protocolo de passos curtos | Feito: M-08 + `Guideline.calibration` |
| Revisar seções romantizadas | Esta reconstrução é a revisão do próprio Conselho; os outros documentos seguem |
| Custo e exposição ECAD | Segue aberto, operacional (J-03) |
| A cláusula da despensa natural, proposta para a v0.6 | Feito: P-12 |

## 5. O que caiu, e por quê

| O que | Por que não entra |
|---|---|
| Os "Valores" da página de Planejamento (paciência, tradição, autenticidade, qualidade sem compromissos) | Riscados pelo próprio dono na página. O que eles diziam está em P-06 e P-07 com teste. |
| "Primeira padaria de fermentação natural do Brasil" | Riscado pelo dono na lista de USPs. Afirmação sem fonte não entra (M-17). |
| USPs, SWOT e indicadores de reputação | São diagnóstico e marketing de uma data, não lei. Viram **entrada do quadro** da Anaïs (o que ela lê), não cláusula. |
| A tabela de "mecanismos aprovados" como seção à parte | Cada mecanismo foi morar na cláusula que alimenta (M-17). Uma fonte por regra. |
| "Franco-nipo-brasileira" repetida no Filtro 3 | O filtro de aderência agora lê o Princípio inteiro (M-05.1). |
| Excepcionalidade e Legitimidade dentro do Mapa | Subiram para o Princípio (P-08, P-09); o Mapa só as cita. |
| O Filtro 7 como filtro | Virou a segunda forma de passar no filtro financeiro: investimento de marca a fundo perdido, declarado e com limite (M-06). Como filtro, contradizia a regra da ordem. |
| O "Filtro dos 80" como filtro próprio | Entra como segunda pergunta do filtro de operação humana (M-05.4), onde já era usado, com o nome Prazer de fazer aos 80 (aprovado em 02/12/2026). |
| "Alavancagem" como nome | Virou "dívida para capacidade especulativa" (M-12, M-16); "alavancagem" fica só no sentido do código e da marca. |
| Técnica de cozinha nos vereditos (fórmulas, temperaturas, "gordura é o veículo do aroma") | É conhecimento de ofício, valioso, mas não decide estratégia: fica na ficha técnica (Craftsman) e na jurisprudência como registro, não como cláusula. |

## 6. O que o dono aprovou, e o que volta a ele

O dono respondeu a página de aprovação inteira em 02/12/2026 (44 itens).

| Parte | Aprovado como está | Pétrea | Volta a ele, reescrito |
|---|---|---|---|
| **Princípio** | P-05 a P-13 (P-10 na opção "ambas": o nome fica com a tríade, "brasileira" entra no texto); na segunda rodada, **P-00**, **P-02**, **P-03** e **P-04** reescritos | P-00, P-05, P-06, P-07, P-08, P-09, P-11, P-12; P-10 e P-13 são comuns | **P-01**: aprovado com uma mudança, as interseções entre os três, que voltam como proposta |
| **Método** | M-01 a M-04, M-06, M-09 a M-11, M-13, M-15, M-17 a M-20; na segunda rodada, **M-05** (filtros 4 e 6 separados), **M-07** (a soma), **M-12** (com "semântica importa") e **M-16** (Crescer para durar) | M-01, M-04, M-10, M-16; M-05 comum; as demais, comuns | **M-08** ("ficou muito seco": proposta com duas ou três frases e um exemplo) e **M-14** (nome provisório escolhido; três nomes novos) |
| **Mapa** | as quatro necessidades do plano (seção 4.4.2 dele) | | |
| **Jurisprudência** | os estados de hoje, confirmados | | J-07 pendente; J-12 em análise, com fato novo do dono; J-14 no Natal de 2027 |

A segunda rodada (02/12/2026, fim da tarde) aprovou o P-00 como pétreo, as reescritas de P-02,
P-03, P-04, M-05 e M-07, a M-16 como pétrea, e "semântica importa" na M-12. Na M-14 o dono
escolheu um nome provisório ("não considero o ideal ainda").

## 7. Fontes

- Notion, *Conselho Estratégico, Parâmetros de Decisão* (v0.5, 24/07/2026; vereditos até
  10/10/2026), lido inteiro em 02/12/2026.
- Notion, Planejamento Estratégico: a página-mãe (missão, sistema de crenças, públicos,
  descrentes, SWOT); *Kissaten & a Casa de Chás, Norte Conceitual* (Bússola, as três leis de Apenas ser, sem anunciar que é,
  tríade, Nelson aos 80, cardápio 2027); *Reestruturação, Mapa de Decisões* (13 a 17/08/2026);
  *Identidade Sonora, Framework v0.2* (a Constituição Sonora como base fixa). Lidas em 02/12/2026.
- O dono, 02/12/2026, pela coordenação (as falas na seção 0 e no plano).
- *O Almanaque de Naval Ravikant* (Eric Jorgenson, 2020): citado pelos princípios, com palavras
  próprias, sem copiar o texto; o PDF do dono não foi lido.
- Interno: [DIRETRIZES-NO-BI-PLANO](DIRETRIZES-NO-BI-PLANO.md) (seções 4.3.1, 4.4 e 9).
