# ADR-053 — Emenda constitucional: Omotenashi-first e Kaizen-first são princípios da Suite

**Status:** Aceito
**Decisão:** dono, 2026-12-02
**Data:** 2026-12-02
**Escopo:** toda a suite: `packages/`, `shopman/`, `surfaces/`, configuração e dados
**Compromisso:** DEV-2026-148 (issue #3905)

> **Emenda constitucional.** Esta ADR acrescenta a §0 à [Constituição](../constitution.md),
> acima das cláusulas pétreas, e atualiza o documento no mesmo PR (regra de emenda, §7).

---

## Contexto

O dono declarou em 02/12/2026 os dois princípios norteadores do produto:

> "Precisamos revisar e GARANTIR que o sistema seja, de facto, Omotenashi-first e
> Kaizen-first, não como narrativa, mas como prática presente em absolutamente tudo, a todo
> instante!!!!!!!!!! [...] Não tente aplicar esses dois conceitos como 'roupas' no sistema,
> como máscaras, como capas, como cascas!!!! Eles precisam estar em tudo, em todas as linhas
> de código, entendeu?"

> "BI é o motor e alimenta o sistema Kaizen, que no fim das contas, é o real objetivo."

Omotenashi já era prática, mas espalhada: a régua de copy
([omotenashi-copy.md](../reference/omotenashi-copy.md)), as travas de vocabulário, o dialeto
de erro ([errors.md](../reference/errors.md)), o aviso no topo do `OperatorPageHeader`, a
cerimônia proporcional (ADR-031 a ADR-033). Kaizen era prática sem nome: ledgers imutáveis
(C11), o envelope de fato (ADR-045, aceito e **não implementado**), a guarda do silêncio,
`ShelfOutage`, `PlanCarryNote`, `OperationEpisode`.

Nenhum dos dois estava na Constituição. Por isso nenhum podia dizer **não** a uma mudança:
uma tela sem saída ou um fato sem autor passavam pela esteira inteira, verdes.

## Decisão

1. **A Constituição ganha a §0, "Princípios do produto"**, acima das cláusulas pétreas. Ela
   enuncia os dois princípios em uma frase cada e as duas perguntas que toda mudança
   responde. A §0 não descreve implementação; aponta para as invariantes.
2. **Cada princípio é um punhado de invariantes verificáveis**, mantidas em
   [principios-omotenashi-kaizen.md](../reference/principios-omotenashi-kaizen.md):
   Omotenashi O1 a O6, Kaizen K1 a K6. Cada invariante tem enunciado, trava, modo de falha e
   exemplo do repositório.
3. **Princípio sem trava é narrativa.** Toda invariante checável por máquina ganha guarda no
   [mapa de guardas](../reference/guard-map.md), fail-closed com baseline que só encolhe
   (o mesmo mecanismo das cláusulas C1 a C11). Nesta emenda:
   - **O1:** `scripts/check_refusal_has_detail.py` (AST, em `make constitution-guards`);
   - **O2:** `surfaces/operator-kit/tests/guardrails.alertHasAction.test.ts`;
   - **K1, K4, K5:** o [catálogo de fatos](../reference/fact-catalog.json) e
     `shopman/shop/tests/test_kaizen_fact_catalog.py`. Todo modelo do `shopman.*` declara o
     que guarda (fato, estado, regra, cadastro, derivado, infra, parte); modelo novo sem
     classe reprova; fato sem quem/quando, regra sem história e fato sem leitor reprovam
     contra a dívida declarada, que nomeia o WP que a paga.
   Invariante que a máquina ainda não alcança (O3, O4, parte do K3 e do K6) diz qual é a
   trava humana; a de máquina nasce por fluxo, no WP que conserta o fluxo.
4. **`CLAUDE.md` §1 ganha os dois princípios** como regra de todo agente: a primeira
   pergunta antes de qualquer edit.
5. **O B.I. é o motor; o Kaizen é o objetivo.** Fato que ninguém lê é arquivo, não Kaizen
   (K5). Leitura sem fato confiável por baixo é palpite (C10, ADR-021).

## Alternativas descartadas

- **Princípio só no `CLAUDE.md`.** Vale para agente, não para a esteira: nada reprova.
- **Uma guarda por invariante, já completa, com zero dívida.** Impossível sem consertar o
  sistema inteiro antes de travar; o mecanismo de baseline trava o crescimento hoje e
  obriga cada conserto a apagar a sua linha.
- **Marcador no modelo (atributo de classe) em vez de catálogo.** Tocaria todos os kernels
  (`packages/`) por uma declaração que é da Suite, não do domínio; o catálogo central é o
  mesmo padrão de `operator-component-ledger.json` e de `constitution-baseline.json`.
- **Implementar já o `OperationalContext` da ADR-045 em todos os fatos.** É o conserto do K1
  e tem WP próprio; a emenda trava o princípio, o WP paga a dívida na camada certa.

## Consequências

- Modelo novo nasce classificado e, se for fato, com quem, quando e leitor.
- Resposta de erro nova nasce com `detail` e sem texto de exceção genérica.
- Aviso novo de cor `warning`/`error` nasce com a ação que o resolve, ou declara onde ela está.
- A auditoria inicial e o plano de execução moram em
  [OMOTENASHI-KAIZEN-PLANO.md](../plans/OMOTENASHI-KAIZEN-PLANO.md).
- Revisão das invariantes: quando um WP provar que uma delas não diz não a nada, ou que diz
  não ao que é certo, ela se emenda por ADR.
