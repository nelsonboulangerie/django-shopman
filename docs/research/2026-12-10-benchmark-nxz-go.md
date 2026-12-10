# Benchmark: NXZ Go (NXZ One, antiga Nexuz)

Compromisso: DEV-2026-309. Pedido do dono: "Apenas registre para analise (idealmente
engenharia reversa), como um novo benchmark: NXZ Go".

Estado: **registrado, análise não feita.** Esta ficha guarda a fonte e o roteiro; a
engenharia reversa começa quando houver produto para olhar (lançamento anunciado para
janeiro de 2027).

## Fonte

- E-mail de marketing "Seu PDV com IA e implantação zero", de Carol Oliveira (NXZ One),
  recebido em 09/12/2026 na caixa da panificadora. Gmail: thread `1a25b9790522363d`.
- Empresa: NXZ One (antiga Nexuz), Batel, Curitiba (PR). Site: nxz.one.
- Linha de produtos declarada: PDV, cozinha, entrega, operação da loja e relatórios, "do
  balcão à rede inteira". Público: food service (alimentos e bebidas).
- Oferta: implantação gratuita na semana da Cyber Monday via formulário de pré-venda (não
  preenchido; preencher é decisão do dono).

## O que o NXZ Go promete (palavras do e-mail, resumidas)

1. **Pedido falando ou digitando:** o operador do caixa lança o pedido por toque, texto ou
   voz.
2. **Adicionais e combos:** a IA sugere o que combina com cada pedido (venda adicional).
3. **Atendimento personalizado:** na primeira visita guarda o que o cliente pediu; na
   segunda reconhece quem chegou e sugere "o de sempre", o adicional habitual ou o combo.
4. **Copiloto do dia:** pergunta em linguagem natural ("como foi o dia?") e relatórios
   agendados.

## Onde isso encosta no Shopman

| Promessa NXZ Go | Peça nossa que responde | Pergunta para a análise |
|---|---|---|
| Pedido por voz/texto no caixa | `surfaces/pos-nuxt`; `packages/conversational-commerce` (hoje voltado ao cliente, via Concierge) | O motor conversacional serve ao operador no balcão, sem virar segundo produto? |
| Sugestão de adicional/combo | Promoções e regras (`shop/models/`, `RuleConfig`); catálogo (`offerman`) | A sugestão é regra configurada ou aprendida dos fatos de venda? Como medir se converteu? |
| Reconhecer quem volta, "o de sempre" | `guestman` (cliente) + histórico de `orderman` | Como identificam o cliente no balcão (CPF na nota, telefone, rosto)? Qual o consentimento (LGPD)? |
| Copiloto e relatórios agendados | `surfaces/bi-nuxt`, Gestor, catálogo de fatos (K1 a K6) | Respondem sobre fatos registrados ou sobre agregados? Errar número é pior que não responder. |

## Roteiro da engenharia reversa (quando houver acesso)

- Material público: site nxz.one, vídeos de demonstração, páginas de ajuda, lojas de
  aplicativo (permissões pedidas pelo app revelam voz, câmera, localização).
- Demonstração comercial: pedir demo sem contratar; anotar o fluxo de um pedido por voz,
  o tempo até fechar a venda e o que acontece quando a IA entende errado (saída, desfazer).
- Identificação do cliente no balcão: qual dado pede, quando e com que aviso.
- Venda adicional: quantas sugestões por pedido, se dá para recusar sem atrito, se o
  operador vê por que a sugestão apareceu.
- Copiloto: perguntas que responde, de onde vem o número, se mostra a fonte.
- Comparar com os princípios Omotenashi e Kaizen (`docs/reference/principios-omotenashi-kaizen.md`):
  ninguém fica sem saída quando a IA erra (O) e cada gesto vira fato reaproveitável (K).

## Fora do escopo desta ficha

Nenhuma decisão de produto, nenhuma feature nova e nenhum contato com a NXZ. O que a
análise sugerir entra como proposta própria, com decisão do dono.
