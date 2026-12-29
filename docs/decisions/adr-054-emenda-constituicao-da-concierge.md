# ADR-054: Emenda constitucional: o que vale sempre na Concierge

**Status:** Aceito
**Decisão:** dono, 2026-12-29 ("Pode valer")
**Data:** 2026-12-29
**Escopo:** a Concierge e os documentos que a regiam
**Compromisso:** DEV-2026-2048
**Emenda:** as [onze cláusulas de 30/11](../research/2026-11-30-concierge-clausulas-petreas.md) (a 1 e a 7 mudam; as outras são absorvidas), a [ADR-026](adr-026-concierge-lingua-do-modelo-dinheiro-do-codigo.md) (aceita e absorvida: ADR-026) e a [ADR-050](adr-050-autoridade-de-compra-sem-id-de-mensagem.md) (ganha a seção 7: ADR-050)

> **Emenda constitucional.** Esta ADR acrescenta a §2b à
> [Constituição](../constitution.md#2b-concierge-o-que-vale-sempre), depois das cláusulas pétreas,
> e atualiza o documento no mesmo PR (regra de emenda, §7). Nenhuma cláusula de C1 a C11 muda.

---

## Contexto

A Concierge tinha seis planos tratados como vigentes, que somavam 3.276 linhas e se contradiziam.
O `CLAUDE.md` apontava como plano vigente um que dizia "um turno só, o do framework"; o turno que
vai atender não é esse. As onze cláusulas de 30/11 moravam num documento de pesquisa, fora da
Constituição, e por isso não podiam dizer **não** a uma mudança.

O dono decidiu cinco coisas, nesta ordem:

- 28/12, sobre o turno: "não preciso da concierge atual. assim que for possivel meu teste, ligue
  a nova".
- 29/12, sobre quem escreve: "uma vez que a IA esteja obrigada a usar dados canônicos vindos do
  motor do sistema E ainda assim é revisado, porque a IA não poderia gerar as frases?"
- 29/12, sobre os papéis: "A IA é a interface que entende as demandas do cliente, essas demandas
  são reconhecidas, qualificadas e tratadas conforme as ferramentas que o sistema estabelece".
- 29/12, sobre as onze regras, as emendas e o arquivamento dos cinco planos: "Pode valer".
- 29/12, mais tarde, sobre o endereço digitado na conversa, com a recomendação de a IA o ler e a
  loja o validar: "Acato a recomendação em 1".

**Por que uma exceção não basta.** As cláusulas 1 e 7 não ganham um caso à parte: elas passam a
dizer outra coisa. Uma exceção deixaria duas leis para a mesma pergunta (quem decide, quem
escreve), que é o defeito que se quer acabar.

## Decisão

1. **A Constituição ganha a §2b, "Concierge: o que vale sempre"**, com onze artigos. A situação
   de cada um (o que já cumpre, o que falta) não é lei: mora na especificação e no mapa do
   estudo, em `docs/reference/concierge/`.

2. **Quem decide** (cláusula 1 de 30/11). Era o motor do pacote genérico (`engine.turn()`); passa
   a ser a loja: a IA entende e pede, e o orquestrador, o mesmo que atende o site, confere e
   executa. Não há segundo caminho nem queda para o antigo: sem resposta segura, a conversa vai
   para a equipe. Esta ADR fixa o papel, e não o módulo que o cumpre.

3. **Quem escreve** (cláusula 7 de 30/11). A regra antiga proibia a IA de escrever; agora ela
   escreve, com dado da loja, e toda resposta passa pela revisão antes de sair. A loja monta
   quatro blocos: a sacola e o resumo que recebem o sim; o recibo do que foi feito; o código Pix
   e os links; o aviso de alergia.

4. **Ler e escrever é a mesma IA.** O [estudo](../research/INTELIGENCIA-COMERCIO-CONVERSACIONAL-v2.md)
   (§9.2) separa quem lê o cliente de quem escreve. Aqui é a mesma IA, por custo e rapidez,
   porque quem confere e decide é a loja: as ações são uma lista fechada, a loja confere cada
   uma, o sim é lido à parte e a revisão é obrigatória.

5. **As outras nove cláusulas estão nos artigos.** Onde o artigo é mais curto, a cláusula é o
   detalhe dele; onde divergem, vale o artigo.

   | Cláusula de 30/11 | Onde vale agora |
   |---|---|
   | 1. Um lugar só decide, com ordem fixa | emendada: 2b.1; a ordem (proteger antes de vender) está em 2b.6 |
   | 2. A língua só nas bordas | 2b.1 e 2b.4 |
   | 3. Ações fechadas e tipadas | 2b.1 |
   | 4. Restrição de conselheiro | 2b.6 |
   | 5. Substituto como experimento | já superada pela D-043 (30/11): uma alternativa relevante é o padrão, dentro de 2b.6 |
   | 6. Resposta com prova | 2b.2 e 2b.3 |
   | 7. O modelo não redige | emendada: 2b.3 |
   | 8. Juiz automático só depois de medido | 2b.11 |
   | 9. Núcleo agnóstico e enxuto | 2b.10 |
   | 10. A régua antes do motor | 2b.11 |
   | 11. Política da casa é dado | 2b.10 |

6. **A ADR-026 é aceita e absorvida.** O que ela propôs em setembro ("a língua é do modelo, o
   dinheiro é do código") é 2b.1, 2b.2 e 2b.5. Continuam valendo por ela o ManyChat como
   transporte, o modelo como configuração e a frase fixa como copy da casa.

7. **Cinco planos viram história**, em `docs/plans/completed/`, cada um com uma linha no topo:
   [reconstrução](../plans/completed/CONCIERGE-RECONSTRUCAO-PLANO.md),
   [plano de ação](../plans/completed/CONCIERGE-PLANO-DE-ACAO.md),
   [arquitetura-alvo v2](../plans/completed/CONCIERGE-ARQUITETURA-ALVO-V2.md),
   [plano do WhatsApp](../plans/completed/WHATSAPP-CONCIERGE-PLAN.md) e
   [adaptador da Nice](../plans/completed/COMERCIO-CONVERSACIONAL-ADAPTADOR-NICE-PLANO.md). O estudo
   continua sendo a fonte, com o conteúdo intocado.

8. **O que a IA lê** (2b.8). O que a loja guarda de pessoal não chega à IA. O que o próprio cliente
   escreve na conversa ela lê, inclusive o endereço, e a loja valida com a mesma regra do site. O
   custo é dito: o texto que ele digita passa pela empresa da IA, e a página de privacidade precisa
   dizer isso antes de a Concierge atender outros clientes.

## O que fica em aberto

O destino do pacote genérico (`packages/conversational-commerce`), que existe e não é o turno que
vai atender. É decisão do dono e não está tomada. Até lá, a
[ADR-049](adr-049-comercio-conversacional-pacote-puro.md) e o
[plano do framework](../plans/COMERCIO-CONVERSACIONAL-FRAMEWORK-PLANO.md) ficam marcados "em
revisão", e o pacote não muda por causa desta emenda.

## Migração e trava

- **Migração:** nenhuma de dado. O mecanismo novo entra pelos seus próprios PRs, e o código do motor
  antigo sai depois do teste do dono (#6173).
- **Trava que já vale:** a ficha de trabalho cita a Constituição (`scripts/check_frentes.py`);
  com os artigos dentro dela, a tarefa na Concierge pode citar o artigo que toca.
- **Trava que vem no PR seguinte, junto com as especificações:** uma guarda em
  `make constitution-guards` que reprova exigência sem prova e prova que sumiu (2b.11).

## Alternativas descartadas

- **Um documento de lei só da Concierge.** Seria a segunda lei do repositório, sem regra de
  desempate com a primeira.
- **Manter as cláusulas em `docs/research/` com a emenda anotada.** Continuariam sem poder dizer
  não: nenhuma trava lê pesquisa como lei.
- **Apagar os planos antigos.** Perde a razão das decisões; a pasta de concluídos guarda isso sem
  confundir com o que vale.

## Consequências

- Quem mexe na Concierge lê uma página de lei e a especificação da ficha que vai tocar.
- Exigência que pareça regra nova não nasce em especificação: sobe à §2b pela mão do dono, ou sai.
- Os documentos que citavam os planos passam a citar a §2b ou o arquivo em `completed/`.
