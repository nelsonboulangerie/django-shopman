# Concierge | Revisão adversarial de 30/11/2026

**[INFERÊNCIA] Recomendo testar C em sombra. Alto acerto a baixo custo é viável se o modelo interpretar o pedido e o código vincular cada resposta ao fato vivo.**

**[MEDIDO] A já resolve produtos e feriados. Ainda pode oferecer a próxima fornada sem pedido, comportamento que o placar recompensa.** Execução (`shopman/storefront/concierge/intents.py`, apagado no corte O7) · [Placar](../../shopman/storefront/concierge/conversation_eval.py).

**[INFERÊNCIA] A casa decide uma vez que “baguete” significa Tradition por padrão. Outra grafia, uma variante em contexto ou um feriado cadastrado dispensam nova decisão do dono.**

## A × B × C

| Critério | A · Ajustar os moldes atuais | B · Modelo redige com fatos vivos | C · Modelo interpreta, código compõe |
|---|---|---|---|
| Baguete, brioche, campagne e Chausson | **[MEDIDO]** Há testes para baguete com e sem contexto, brioche distinto de Burger Bun, Campagne no singular e Chausson fora de venda.¹ | **[INFERÊNCIA]** Pode entender “folhado de maçã” e perguntas duplas se receber a convenção da casa e também os itens fora de venda. | **[INFERÊNCIA]** Nome ou atributos identificam Chausson e Campagne. Para o nome curto, contexto inequívoco precede padrão da casa. Restando dois brioches, perguntar qual. Só então consultar disponibilidade. |
| Indisponibilidade e horário | **[MEDIDO]** O calendário já trata feriado e férias. A consulta pode sugerir substituto ao Chausson e a sacola pode oferecer a fornada seguinte.¹ | **[INFERÊNCIA]** Com o calendário da data, pode acertar o feriado. A redação ainda pode inverter “fechado” ou oferecer algo que ninguém pediu. | **[INFERÊNCIA]** Para “tem?”, estoque negativo produz só “Indisponível.” Para “abre?”, o calendário da data fornece fechamento ou horário. |
| Risco factual | **[INFERÊNCIA]** Uma frase aprovada pode descrever o SKU errado. | **[INFERÊNCIA]** Um verificador pode aprovar dois preços presentes na fonte mesmo que tenham sido trocados entre produtos. | **[INFERÊNCIA]** Validar trecho, SKU, atributo, canal e data juntos. Referência ambígua pede esclarecimento. Fato ausente pede verificação pela equipe. |
| IA por mensagem e latência² | **[INFERÊNCIA]** US$ 0,00044. Uma leitura Flash e uma conferência Jev. | **[INFERÊNCIA]** US$ 0,00216. Acrescenta uma redação Pro em série antes da conferência. | **[INFERÊNCIA]** US$ 0,00078 se 20% exigirem segunda leitura Pro. Nos demais, C mantém as chamadas de A. Escalar só quando outro trecho ou candidato puder desfazer a dúvida. |
| Como distinguir acerto de coincidência | **[INFERÊNCIA]** Repetir bateria e cartões com uma família nova. | **[INFERÊNCIA]** Na FAQ e no replay, inverter aberto/fechado, trocar preços e omitir a segunda pergunta. Contar falhas aceitas. | **[INFERÊNCIA]** Nos mesmos casos, trocar só o contexto, a data ou o estoque. Exigir que apenas a parte correspondente mude. |

**[MEDIDO]** ¹ Na revisão `9d3147b86`, `pytest -q shopman/storefront/tests/test_concierge_{baguete_contexto,bateria_paga_30_11,fora_de_venda,horario_vivo}.py` retornou `48 passed`. A FAQ já admite redação por IA. No teste local de `faq_answer.inventions`, “Domingo a loja está aberta” passou com a fonte “Domingo a loja está fechada”. Há ainda conferência pelo Jev quando disponível. No replay, `has_next_step("Indisponível.")` deu falso. Acrescentar “Volta amanhã.” deu verdadeiro. FAQ (`shopman/storefront/concierge/faq_answer.py`, apagado no corte O7) · [Placar](../../shopman/storefront/concierge/conversation_eval.py).

**[INFERÊNCIA]** ² Cenário para uma consulta, com 1.000 tokens de entrada e 100 de saída por chamada Flash ou Pro, mais 500 tokens Jev por conferência. Valores de IA pela tabela do projeto, sem cache, repetição, FAQ adicional ou tarifa do canal. **[MEDIDO]** Em 20/11, porteiro e leitura Flash custaram US$ 0,00009 por mensagem, com p95 de 1,22 s e notas Jev gravadas. A latência total dos três caminhos ainda precisa ser medida. [Preços](../../shopman/shop/services/ai_pricing.py) · [Medidor](../../shopman/storefront/concierge/metrics.py) · [Ensaio](../reports/concierge-ensaio.md).

**[MEDIDO]** O roteiro de produção de 30/11 registra 68/68 cenários, 5/5 cartões, 220/221 destinos, 60/85 intenções exatas, 76/85 partes e 23/24 FAQs. No replay de sete dias, seis turnos úteis pela régua e dois fora do alvo pelo juiz. US$ 0,02 a 0,09 foi o gasto por rodada. No SQLite local migrado, `concierge_reply_eval` e `--plural` deram 217/221 destinos, 60/85 intenções e 77/85 partes. [Roteiro de produção](https://github.com/nelsonboulangerie/django-shopman/blob/b0dafa967/docs/research/2026-11-30-concierge-revisao-adversarial-roteiro.md).

**[MEDIDO]** O núcleo já verifica validade dos fatos e recibos de ações. A V2 prevê compor por partes. [Verificador](../../packages/conversational-commerce/conversational_commerce/reply/verify.py) · [V2, §9](../plans/completed/CONCIERGE-ARQUITETURA-ALVO-V2.md) · [ADR-026, proposta](../decisions/adr-026-concierge-lingua-do-modelo-dinheiro-do-codigo.md) · [ADR-049, aceita](../decisions/adr-049-comercio-conversacional-pacote-puro.md).

## Três riscos de C

1. **[INFERÊNCIA] Acertar o preço do pão errado.** Contar SKUs errados e esclarecimentos dispensáveis por família. Contar novas decisões do dono por 100 turnos, distinguindo política inédita de política mal aplicada.
2. **[INFERÊNCIA] Responder só metade ou oferecer demais.** Uma pessoa marca cada pedido no texto original antes de ler a resposta. Medir turnos integralmente atendidos, omissões, ofertas, motivos não pedidos e travessões. Revisar às cegas os dois alertas do juiz.
3. **[INFERÊNCIA] Pagar mais para resolver menos.** Medir uso do Pro, verificações evitáveis, custo total de IA por mensagem e p95 do recebimento à resposta pronta, incluindo falhas e repetições. **[MEDIDO]** Em outubro, 11 de 39 mensagens dependentes de contexto exigiam uma fala da equipe que o sistema não tinha como ler. [OBS0310-L](../coordination/ROUNDS/OBS0310-L-concierge-adversarial.md).

## Prova em sete dias

**[INFERÊNCIA]** Nos dias 1 e 2, congelar 60 turnos de consulta, com os seis do replay, pares que diferem em um único fato e uma família reservada fora dos ajustes. Fixar histórico, fatos e resposta aceitável antes da comparação. Nos dias 3 a 6, rodar A, B e C em sombra, sem envio nem efeito na sacola, nos mesmos turnos e fatos. Usar `concierge_eval --battery --cards`, `concierge_reply_eval` com e sem `--plural`, `concierge_faq_eval` e `concierge_conversation_eval --replay --paid` como controles. Repetir C sem a segunda leitura para isolar o ganho do Pro.

**[INFERÊNCIA]** No dia 7, aprovar um piloto se C resolver ao menos 54/60 turnos completos, ganhar seis acertos líquidos sobre A, ficar no máximo dois atrás de B, zerar falsidades e violações de copy ou oferta, custar até US$ 0,001 de IA por mensagem e ficar abaixo de 10 s no p95. Em empate com C sem Pro, dispensar a segunda leitura. Se C falhar, manter A e corrigir a régua. O ensaio decide o piloto. A taxa em produção continua por medir.
