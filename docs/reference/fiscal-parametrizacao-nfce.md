# Parametrização fiscal — NFC-e (Nelson, Simples Nacional / SEFA-PR)

> Fonte: orientação do escritório contábil ("PROCEDIMENTO E PARAMETRIZAÇÃO", SEFA-PR) +
> decisões do projeto. Registrado/destilado em 2026-06-29. Referência canônica da configuração
> fiscal; a implementação vive no plano [FISCALMAN-PLAN](../plans/FISCALMAN-PLAN.md) e na persona
> `shopman.fiscalman`. **Validar os NCMs com o contador antes da emissão real.** O caso 5102-vs-5101 está
> decidido (5102, 2026-08-19) — ver [CFOP 5101 × 5102](fiscal-cfop-5101-vs-5102.md).

## 1. Regime

- **Simples Nacional — CRT-01.** Documento emitido: **NFC-e (modelo 65)**, intraestadual (PR).
- NF-e (modelo 55) interestadual: fora de escopo hoje (venda a consumidor de outro estado é rara).

## 2. Perfis fiscais (o perfil responde só: tem ST ou não)

Os parâmetros que dependem da operação vivem em 2 perfis nomeados (`shopman/fiscalman/classification.py`);
por produto guarda-se `profile` + `ncm` + `cest` + `unit` (em `Product.metadata["fiscal"]`).

| Perfil | Aplica a | CSOSN | CFOP interno | CFOP interest. | Origem | PIS CST | COFINS CST |
|---|---|---|---|---|---|---|---|
| `standard` (sem ST) | o que a casa faz (pães, salgados, doces, bebidas preparadas, caixas presente) e a revenda fora da ST do PR (queijo, manteiga, azeite, geleia, picles, presunto cru, chá em folhas) | **102** | **5102** | 6102 | 0 | **99** | **99** |
| `tax_substitution` (com ST) | revenda sujeita a ST no PR: refrigerantes, água, mostarda preparada, cremes de queijo (requeijão e similares) | **500** | **5405** | 6405 | 0 | **99** | **99** |

**O CEST é atributo do produto, não do perfil** (decisão do dono, 24/09/2026). Ele identifica a
mercadoria no catálogo de segmentos do Conv. ICMS 142/2018 e não define tributação — quem define é
o CSOSN/CFOP do perfil. É aceito em qualquer perfil, vai na NFC-e sempre que presente, é
obrigatório só com ST, e o sistema o confere contra o NCM pela tabela do Anexo
(`fiscalman/cest_table.py`) como **aviso**, nunca bloqueio.

**As tabelas são as oficiais, inteiras** (24/12/2026): CEST dos Anexos II a XXVI do Conv. ICMS 142/2018
(CONFAZ) e a nomenclatura do Siscomex, em `packages/fiscalman/shopman/fiscalman/data/`, com fonte, ato, data
da leitura e digest em `sources.json`. Produto novo não pede mudança de código. Quem as grava é
`scripts/build_fiscal_tables.py` (o leitor é `fiscalman/official_sources.py`), a partir da página do
CONFAZ e do JSON do Siscomex; ninguém edita à mão.

- O contador classifica "alimentação em geral, salgados, doces" como **comercialização (5102/102)**,
  não produção própria (5101). Sob Simples o CFOP não altera o imposto (recolhido no DAS).
- Revenda: usar o **NCM da nota fiscal de compra** do produto. CEST obrigatório (7 dígitos) por item.
- **CEST na revenda sem ST (24/09/2026).** O Conv. ICMS 142/2018 (cl. 20ª, I; cl. 3ª estende ao
  Simples) manda informar o CEST do item listado nos Anexos II a XXVI "ainda que a operação não
  esteja sujeita ao regime de substituição tributária"
  ([CV142_18](https://www.confaz.fazenda.gov.br/legislacao/convenios/2018/CV142_18)); o RICMS/PR
  repete no Anexo X, art. 1º, §§ 1º e 5º. A SEFAZ não rejeita CSOSN 102 sem CEST (a rejeição 806 é
  só para CST/CSOSN de ST), mas a obrigação existe — daí o CEST valer em qualquer perfil.
- **O que está na ST do PR** (RICMS/PR, Anexo IX, art. 118): mostarda preparada 2103.30.21
  (17.038.00), condimentos 2103.90.21/.91 (17.035.00), requeijão e similares (17.023.00). Saíram em
  1º/11/2019 (Decreto 2.673/2019): azeite, geleias/doces (2007), picles (2001). Fora: queijos 0406,
  manteiga, presunto cru.
- **Decidido pela prática da casa (dono, 24/09/2026)** — a planilha de produtos do Yooga mostra o que
  o contador já aplicava: mostardas e cremes Pomerode com ST (500/5405), creme de queijo 17.023.00.
  Berinjela e churrasquinho: a casa usava 2103.90.99 + 17.092.00, incoerente com o Anexo; fica a
  correção (churrasquinho 2005.99.00; a berinjela segue a nota, abaixo). O que sobrar, **a próxima
  NF-e de compra confirma**: o recebimento compara NCM/CEST/ST do fornecedor com o cadastro e avisa.
- **Produção própria:** 1905.90.90 → 17.062.00 só para o que é pão (inclui pão doce e recheado); folhado, madeleine,
  sanduíche e sobremesa montada → 17.062.01, "Outros bolos industrializados e produtos de panificação não
  especificados anteriormente, incluindo as pizzas" (24/12/2026, lista em `apply_fiscal_ncm.BAKERY_NOT_BREAD`),
  1905.90.10 → 17.060.00 só para o pão de forma de verdade (Shokupan), 2005.99.00 → 17.092.00.
  O 1905.90.20 não serve a nenhum item (é biscoito "cream cracker"/"água e sal", 17.056.00).
- **Bebida industrializada de revenda com ST** (água mineral, refrigerante): `tax_substitution`
  com o CEST do Anexo IV — água em garrafa plástica descartável 03.005.04; adicionada de sais,
  03.005.05; copo plástico, 03.005.00; vidro descartável, 03.003.00 (o 03.001.00 foi revogado em 01/06/2021). Bebida
  preparada no balcão (2202.99.00) segue sem CEST: o Anexo descreve o industrializado pronto para
  beber, e não é isso que a casa vende. Tabela em `apply_fiscal_ncm.HOUSE_CEST_BY_NCM`.
- A tabela por item mora em `config/management/commands/apply_grocery_catalog.py` (`GROCERY`,
  `SEED_RESALE_FISCAL`, `FISCAL_NOTES`).

## 3. NCM, CEST, origem e perfil por produto (estado de 24/09/2026)

> Decidido pelo dono por bom senso e pela prática da casa (a planilha de produtos do Yooga mostra o
> que o contador já aplicava). O que ainda pede confirmação está marcado ⚠️ e **se confirma na
> próxima NF-e de compra** (o recebimento compara NCM, CEST, ST e origem do fornecedor com o
> cadastro e avisa) **ou com o contador**. Tabelas vivas: `config/management/commands/apply_fiscal_ncm.py`
> (produção própria, bebidas preparadas, correções) e `apply_grocery_catalog.py` (revenda).

### O que a casa faz — perfil `standard` (102/5102), origem 0

| Grupo | NCM | CEST | Itens |
|---|---|---|---|
| Pão de forma | `1905.90.10` | 17.060.00 | Shokupan (`FORMA`) — o único pão de forma |
| Pães | `1905.90.90` | 17.062.00 | baguetes, ciabatta, campagne, focaccias, brioches (com o Pain aux Raisins, de massa de brioche), pães de hambúrguer e hot dog, pães doces e recheados. Fendu, Tabatière e Mini Baguete não são o "pão francês até 200g" (17.062.03): levam levain |
| Folhados e madeleine | `1905.90.90` | 17.062.01 | croissants, pain au chocolat, bichon, chausson, maçã, folhados de frango, madeleine |
| Sanduíches sem embutido predominante e sobremesas montadas | `1905.90.90` | 17.062.01 | croques, queijo-quente, Melon Iced Sando, pain perdu — ⚠️ o croque fica no Cap. 19 enquanto o presunto não passar de **20% do peso** (Nota 2 do Cap. 16); a ficha do croque carrega esse limite |
| Hot dog (inteiro e mini) | `1601.00.00` | — | salsicha acima de 20% do peso → Cap. 16 (Cosit 98.067/2024, embutido predominante). Sem CEST: o 17.076.00 exclui salsicha, o 17.077.00 é a salsicha pura |
| Jambon-beurre | `1602.41.00` | 17.079.04 | presunto cozido (pernil) acima de 20% do peso |
| Caixas presente | `1905.90.90` ⚠️ | 17.062.00 | DIJON, LILLE, MIMO, NICE — composição ainda indefinida (confirmar com o contador) |
| Despensa da casa | `2005.99.00` / `2005.70.00` | 17.092.00 | Ratatouille (`RTAT`) / Tapenade (`TPND`, azeitona preparada) |
| Bebidas preparadas no balcão | `2202.99.00` | — | cafés, chás de bule, chocolate, Coffee Cola ([revisão](ncm-bebidas-preparadas.md)) |
| Soda da torneira | `2202.10.00` | — | Soda de Laranja: água com gás e xarope |

### Revenda — NCM da nota do fornecedor

| Item | NCM | CEST | Perfil | Origem |
|---|---|---|---|---|
| Água Mineral Prata 310ml, sem gás e com gás (2 SKUs) | `2201.10.00` | 03.005.04 | `tax_substitution` (500/5405) | 0 |
| Refrigerantes e tônicas Wewi 255ml (6 SKUs) | `2202.10.00` | 03.010.00 | `tax_substitution` | 0 |
| Mostardas Maille (Dijon, Mel, à l'Ancienne) | `2103.30.21` | 17.038.00 | `tax_substitution` | 2 |
| Cremes de queijo Pomerode (Gorgonzola, Parmesão, Brie) | `0406.30.00` | 17.023.00 | `tax_substitution` | 0 |
| Queijos: Camembert, Mini Brie Ile de France | `0406.90.30` | 17.024.00 | `standard` | 2 |
| Queijo Vale do Testo Pomerode (a quilo) | `0406.90.20` | 17.024.00 | `standard` | 0 |
| Manteiga Président | `0405.10.00` | 17.025.00 | `standard` | 0 |
| Geleias St. Dalfour (6 × 284 g, 2 × 28 g) | `2007.99.10` / `2007.91.00` (cítricos) | 17.094.00 | `standard` | 2 |
| Azeites Mirante | `1509.20.00` ⚠️ | 17.067.00 | `standard` | 0 |
| Relish de abobrinha e de cebola, Berinjela Duga | `2001.90.00` | 17.090.00 | `standard` | 0 |
| Relish de pepino Duga | `2001.10.00` | 17.090.00 | `standard` | 0 |
| Churrasquinho de Pimenta Mirante | `2005.99.00` | 17.092.00 | `standard` | 0 |
| Presunto cru Vito Bauducci | `0210.19.00` | 17.087.01 | `standard` | 0 |
| Chás Kãnfa (latas e pouches) | `0902.10.00` ⚠️ | 17.097.00 | `standard` | 0 |
| Sucos Éssere 300ml: uva, maçã | `2009.61.00` / `2009.71.00` | 17.010.00 | `standard` | 0 |
| Sucos Éssere 300ml: laranja, abacaxi (Brix até 20, não congelado) | `2009.12.00` / `2009.41.00` | 17.010.00 | `standard` | 0 |
| Sucos Éssere 300ml: maracujá, goiaba | `2009.89.13` / `2009.89.90` | 17.010.00 | `standard` | 0 |

### ⚠️ Confirmar na próxima NF-e / com o contador

- **Chás Kãnfa:** fica o NCM que o fabricante declara na nota (0902.10.00, chá verde). Um chai de chá
  preto seria 0902.30.00 — confirmar com o contador; a próxima NF-e da Kãnfa é comparada.
- **Churrasquinho de Pimenta:** decidido (24/09) — pimenta em conserva em óleo, 2005.99.00 + 17.092.00,
  sem ST. A próxima NF de compra confere.
- **Salsicha do hot dog:** comprada da Defumados Strass como **1602.41.00**, sem ST retida (CFOP 5101 do
  fornecedor); o cadastro de compra guarda esse NCM. O NOSSO hot dog segue 1601.00.00 — se o contador
  preferir alinhar ao fornecedor (1602.49/1602.41), não muda imposto no Simples. Embutido na ST do PR
  não é pendência: ninguém retém ST sobre essa salsicha.
- **Duga:** decidido (24/12) pelas NF-e da IZZI 10605 (29/10/2026) e 8774 (16/08/2023): pepino 2001.10.00;
  abobrinha, cebola e berinjela 2001.90.00; CEST 17.090.00, sem ST.
- **Caixas presente:** são KIT — cada componente sai na nota com a própria tributação (PR do kit).
- **Azeite:** 1509.20 (extravirgem) × 1509.90 (outros) — a nota do fornecedor decide.
- **Água Prata:** decidido (24/12): garrafa de plástico, 03.005.04, "em demais embalagens descartáveis" (Conv. ICMS
  142/2018, Anexo IV, item 5.4). O 03.005.00, usado até então, é só o copo plástico desde 01/06/2021.
- **GTIN estrangeiro em homologação:** na NFC-e de teste 710 (24/09, homologação, autorizada) o
  sistema ENVIOU o GTIN da geleia St. Dalfour (084380959042) e da Mostarda Maille (3036810201280),
  mas o XML autorizado saiu com "SEM GTIN" nos dois — a troca foi feita pela Focus/SEFAZ de
  homologação (provável: GTIN de prefixo estrangeiro fora do Cadastro Centralizado). O da Água Prata
  (789…) passou. Em produção, se a SEFAZ rejeitar por GTIN, a nota é reemitida com "SEM GTIN" e o
  produto marcado (`gtin_nf_rejected`, #1101) — a venda nunca trava por GTIN.
- **Teste do caminho com e sem ST (NFC-e 710, homologação, cStat 100):** pão 5102/102 CEST 17.062.00;
  Água 5405/500 CEST 03.005.00 (o cadastro da época; hoje 03.005.04); geleia 5102/102 CEST 17.094.00 origem 2; Maille 5405/500 CEST
  17.038.00 origem 2.

## 4. Setup de conta / SEFAZ (obrigatório p/ go-live — **não é código nosso**)

Vive no painel do **Focus NFe** e/ou na **SEFA-PR**, configurado por Pablo/contador:

- [ ] **Credenciamento** como emissor NFC-e (mod. 65) na SEFA-PR — NPF.101/2014 (conf. NPF.063/2012).
- [ ] **CSC** (Código de Segurança do Contribuinte) gerado na SEFA-PR — homologação **e** produção.
      No Focus NFe vive na conta, não no nosso payload. Credencial de go-live além de `FOCUS_NFE_TOKEN`/CNPJ.
- [ ] **CRT-01** (Simples) configurado na conta Focus NFe (por CNPJ).
- [ ] **Imposto aproximado** (Lei 12.741/12, IBPT "De Olho no Imposto") habilitado na conta Focus NFe —
      ele preenche automaticamente por NCM. Obrigatório na NFC-e.

## 5. Obrigações operacionais (rotina do usuário/contábil)

- **Cancelamento:** só dentro de **24h** da autorização **e** se a mercadoria não circulou (PR).
- **SPED Fiscal mensal (XML):** entregar ao escritório contábil após a última nota do mês, com
  compras, vendas e estoque + documentos.
- Manter **estoque** e **compras** alimentados no sistema (entrada de mercadorias ao receber).

## 6. Pendências de validação com o contador

- [ ] NCMs da tabela (esp. salgados/tartines `19059090` vs `21069090`; café `2101.x`).
- [x] CFOP `5102`: **decidido pelo dono em 2026-08-19** e já valendo no código (a Nelson
      fabrica o que vende mas não é registrada como **indústria**, e sob Simples o CFOP não
      altera o DAS). Falta só a **ratificação** do contador — nada espera por ela para emitir.
      Razão, vozes alinhadas e o que muda se ele discordar:
      [CFOP 5101 × 5102](fiscal-cfop-5101-vs-5102.md).
- [ ] Quais itens de revenda (ST) entram, e seus NCM/CEST.
