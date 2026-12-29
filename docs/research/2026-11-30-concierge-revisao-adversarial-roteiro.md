# Roteiro: revisão adversarial da Concierge (30/11/2026)

Para um agente externo, sem contexto prévio. Leia tudo antes de começar.

## 1. Objetivo do dono

"Um mecanismo inteligente, com alto acerto e baixo custo." Pergunta a responder:
**dá para fazer, e o caminho atual leva até lá?** Se não, qual leva.

## 2. Sintoma que motivou a revisão

Em 48 h o dono teve de decidir à mão casos que um atendente humano resolveria sozinho:

- "baguete" sem contexto é Tradition; com contexto, a variante da conversa;
- brioche, folhado/Chausson, "campagne" no singular;
- item indisponível: só "indisponível", sem motivo e sem oferecer a próxima fornada;
- horário de funcionamento: vinha de FAQ estática, mas é dado vivo (feriado, férias).

Hipótese do dono: cada caso novo exige decisão nova, e a área cinza nunca fecha.

## 3. Arquitetura atual (código em `shopman/storefront/concierge/`)

- **Leitor**: modelo barato (DeepSeek flash) só extrai intenções (`model_reader.py`, `intents.py`).
- **Resposta**: montada por modelos de texto aprovados, nunca pelo modelo (`dialogue.py`).
- **Conferência**: juiz em sombra, não bloqueia (`conference.py`).
- **Regras da casa**: `house_rules.py` (ex.: R2 acima; copy sem travessão).
- **Fatos vivos disponíveis**: catálogo, estoque, calendário da loja, FAQ, sacola.
- **Núcleo genérico**: `packages/conversational-commerce` (Python puro, ADR-049).

Leitura obrigatória: `docs/plans/completed/CONCIERGE-ARQUITETURA-ALVO-V2.md`,
`docs/decisions/adr-026-*.md`, `docs/decisions/adr-049-*.md`,
`docs/coordination/ROUNDS/OBS0310-L-concierge-adversarial.md`.

## 4. Números medidos (produção, 30/11)

| Medida | Resultado |
|---|---|
| Bateria de cenários | 68/68 |
| Cartões | 5/5 |
| Golden set | 220/221 |
| Intenção exata | 60/85 |
| Partes da mensagem | 76/85 |
| FAQ | 23/24 |
| Replay de conversas reais (7 dias) | 6/6 úteis, juiz acusa 2 fora do alvo |
| Custo por rodada de avaliação | US$ 0,02 a 0,09 |

Comandos: `concierge_eval --battery --cards`, `concierge_faq_eval`,
`concierge_conversation_eval --replay [--paid]`.

## 5. Restrições que não se negociam

1. Nunca afirmar algo falso: produto, preço, data e disponibilidade só dos fatos vivos.
2. Responde só o perguntado; nada de oferta não pedida.
3. Dado que muda lê a fonte viva, nunca texto fixo.
4. Copy do dono: sem travessão; "indisponível" sem motivo.
5. Custo baixo por mensagem (dizer quanto).

## 6. O que avaliar

Compare, no mínimo:

- **A. Manter** o motor de modelos aprovados e continuar ajustando caso a caso.
- **B. Geração ancorada**: modelo capaz redige a partir de um pacote de fatos vivos
  + poucos princípios do dono; verificador barato reprova se citar produto, preço
  ou data fora dos fatos, ou se deixar parte da pergunta sem resposta.
- **C. Outra** que você julgue melhor.

Para cada uma: por que acerta ou erra os casos da seção 2, risco de afirmar falso,
custo por mensagem, latência, e **como provar** com as avaliações da seção 4.
Ataque também a premissa do dono: se ela estiver errada, diga.

## 7. Entrega

Um documento curto, em português, sem travessão:

1. veredito em 3 linhas (qual caminho e por quê);
2. tabela A × B × C pelos critérios da seção 6;
3. os 3 maiores riscos do caminho escolhido e como medir cada um;
4. o primeiro passo, pequeno, que prova ou derruba a escolha em até uma semana.

Marque cada afirmação como **[MEDIDO]** (comando ou código citado) ou
**[INFERÊNCIA]**. Estimativa nunca aparece como medida.
