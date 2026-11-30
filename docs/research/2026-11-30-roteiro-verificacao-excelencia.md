# Roteiro: verificação adversarial das rodadas de excelência, app a app

Para o agente externo. Troque só o bloco ALVO.

## Valores do ALVO por app

| App | Superfície | Laudo e plano | Brief da rodada |
|---|---|---|---|
| Produção | `surfaces/production-nuxt` | `docs/plans/EXCELENCIA-PRODUCAO-PLANO.md` | `docs/coordination/ROUNDS/EXCELENCIA-PRODUCAO.md` |
| Gestor | `surfaces/orders-nuxt` | `docs/plans/EXCELENCIA-GESTOR-PLANO.md` | `docs/coordination/ROUNDS/EXCELENCIA-GESTOR.md` |
| PDV | `surfaces/pos-nuxt` | `docs/plans/EXCELENCIA-PDV-PLANO.md` | `docs/coordination/ROUNDS/EXCELENCIA-PDV.md` |
| Loja | `surfaces/storefront-nuxt` | `docs/plans/EXCELENCIA-STOREFRONT-PLANO.md` | `docs/coordination/ROUNDS/EXCELENCIA-STOREFRONT.md` |
| Entregas | `surfaces/orders-nuxt` (entregas) | `docs/reports/2026-11-16-revisao-entregas-taon/relatorio.md` | `decisoes-do-dono.md` e `lacunas-do-critico.md` (mesma pasta) |

Ordem sugerida: Produção primeiro (23 pacotes, mais chance de colisão entre eles), PDV por último.

## O prompt

```text
ALVO
- App: <NOME>
- Superfície: <PASTA>
- Laudo e plano: <PLANO>
- Brief da rodada: <BRIEF>

TAREFA
Revisão adversarial de VERIFICAÇÃO da rodada de excelência do app ALVO, no repositório
nelsonboulangerie/django-shopman, contra o `main` de hoje. Nenhum código de produção.

1. Leia, nesta ordem: docs/coordination/ROUNDS/EXCELENCIA-base.md (objetivo, régua e
   método da rodada), o BRIEF, o PLANO (laudo, salto, WPs, decisões do dono) e o CLAUDE.md.
   O objetivo e a régua da base são a SUA régua; não invente outra.
2. Para CADA achado P0, P1 e P2 do laudo, dê um veredito com prova:
   - CORRIGIDO: prova pela tela ou caminho:linha no main, e o PR que corrigiu;
   - PERSISTE: o defeito ainda acontece (passos para reproduzir);
   - MAL CORRIGIDO: o sintoma sumiu mas a causa ficou, ou a correção quebrou outra coisa;
   - NÃO VERIFICÁVEL: diga por quê.
   WP marcado como mergeado não prova nada: prove pelo comportamento.
3. Procure defeito NOVO introduzido pelos WPs, sobretudo onde dois WPs tocaram a mesma tela.
4. Confira as decisões do dono registradas no plano: cada uma implementada como decidida?
5. Confira "o salto": entregue, entregue pela metade, ou não entregue.

MÉTODO (o mesmo da rodada, obrigatório)
- Teste como operador de verdade: pela UI, com o papel real do brief, nunca superusuário,
  sem atalho de API, Admin ou banco, em 375 px e 1366 px, até o fim do fluxo, cruzando
  abertura, corte, fechamento e virada do dia.
- Cada afirmação marcada como [MEDIDO] (captura, saída de comando ou caminho:linha) ou
  [INFERÊNCIA]. Estimativa nunca aparece como medida.
- Ataque o desenho: se o mesmo defeito aparece em várias telas, aponte a causa no contrato.

ENTREGA
docs/research/<AAAA-MM-DD>-verificacao-excelencia-<app>.md, num PR, em português, sem
travessão:
1. Veredito em 3 linhas: a rodada cumpriu o objetivo neste app? Sim, parcial ou não.
2. Tabela: achado | veredito | prova | PR.
3. Defeitos novos (P0 a P2), com prova e causa.
4. A lista mínima do que falta para cumprir a régua, cada item do tamanho de um PR.
```
