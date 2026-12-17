> **Estado: pós go-live. Não implementar agora.** Registro para investigação e
> planejamento depois da tag `go-live-v1`; nada aqui é trabalho do ciclo atual.
>
> **Origem:** pedido do dono em 17/12/2026, nas palavras dele: "Preciso que anote para
> investigação futura e planejamento da demanda descrita no doc anexo OK, para pós
> go-live! Importante, ok!" Compromisso `DEV-2026-1409`; issue de retomada #5478.
>
> **Relação com o Concierge:** a parte de aviso de rota e reposição assistida (§2 e §4)
> passa pelo Concierge, que está estacionado até o I11. Qualquer retomada segue o plano
> vigente, [`CONCIERGE-RECONSTRUCAO-PLANO.md`](../plans/CONCIERGE-RECONSTRUCAO-PLANO.md),
> e as [cláusulas pétreas](2026-11-30-concierge-clausulas-petreas.md).
>
> O texto abaixo é o documento anexo, na íntegra e sem edição. A "instrução ao agente
> externo" nele é o pedido original, preservado como dado; o escopo desta etapa é só o
> registro acima.

---

# Shopman — Rotas comerciais e reposição assistida pelo Concierge

**Instrução ao agente externo · 17/12/2026.** Registre a proposta na documentação canônica do [django-shopman](https://github.com/nelsonboulangerie/django-shopman), conforme o AGENTS.md vigente. Confronte-a com a implementação atual e entregue um plano incremental. Nesta etapa, documente e planeje. Deixe a implementação, a ativação de campanhas e o envio de mensagens para outra etapa.

## Objetivo e princípio de operação

A Nelson Boulangerie quer ser o padeiro particular de cada família. Livre escolha de itens, quantidades e frequência, sem cesta fixa ou assinatura obrigatória. A família confirma cada compra. A equipe opera por exceção nas telas atuais. Aplique S.E.R., Omotenashi e Kaizen. Mantenha o núcleo genérico e as regras da Boulan configuráveis.

**Quem define os dias e horários?** O gestor configura condições e aprova a oferta. O Shopman descobre oportunidades, compara janelas, recomenda e aprende. “Toda terça, das 15h às 17h” era apenas exemplo. Nenhum dia, horário, mínimo de famílias ou teto de pedidos foi aprovado.

## 1. Descobrir e aperfeiçoar rotas

- Detectar concentrações de pedidos e manifestações de interesse por acesso, condomínio e vizinhança. Áreas candidatas em Londrina incluem Bela Suíça, Gleba Palhano e Jardim Cláudia. Sem histórico suficiente, perguntar dias e períodos aceitáveis, inclusive “tanto faz”.
- Cruzar demanda e hábitos por produto com calendário, prontidão, capacidade, disponibilidade de transporte, trajeto, custo e margem incremental após descontar vendas deslocadas. Pablo decide as fornadas extras.
- Mostrar ao gestor alternativas com demanda confirmada e estimada separadas, confiança, custo por pedido, contribuição prevista e justificativa. Permitir experimentar, ajustar ou descartar.
- Distinguir **experimental** (teste por prazo definido), **regular** (agenda estável) e **oportunista** (pedidos existentes viabilizam uma visita adicional). Avaliar oportunidades repetidas para possível promoção a rotas regulares. Honrar compromissos assumidos mesmo com baixa adesão. Otimizar datas futuras sem alterar silenciosamente as publicadas.

## 2. Transformar a visita em pedidos

- **Rota** define cobertura e regra de visita. **Saída** é sua ocorrência datada, com corte, janela, capacidade e exceções. Uma saída pode exigir várias **viagens**. Cada família mantém pedido, pagamento, volumes, rastreio e confirmação próprios.
- Reconhecer o destino escolhido por endereço normalizado, coordenadas e acesso confirmado. Perguntar apenas o que faltar. Derivar automaticamente grupos comerciais e vantagens aplicáveis àquele destino. Explicar o benefício e reavaliar ao mudar endereço, data ou carrinho. Preservar os demais vínculos do cliente.
- Proposta comercial **Nelson em Casa**. **Entrega em rota** grátis nas saídas elegíveis. **Agendada** e **rápida** pagas, conforme disponibilidade. Hipótese de piloto sem mínimo individual onde a economia coletiva permitir. Não zerar o frete de todo o bairro ou de toda compra do cliente.
- Compartilhar a mesma decisão entre PDV, loja online e Concierge. Reservar capacidade sem duplicidade, expirar reservas e revalidar no aceite. Em **Encomendas**, reunir por saída, mostrar pendências, consolidar confirmados por produto e separar por pedido. Em **Entregas**, sugerir viagens viáveis e pedir confirmação de despacho.

## 3. Rever o limite fixo de quatro pedidos

Separar a modalidade comercial do serviço contratado, perfil de transporte, entregador e disponibilidade do turno. Permitir vários perfis por serviço e exceções justificadas por pessoa ou viagem. Diferenciar padrão herdado, teto obrigatório, ausência de teto interno, capacidade desconhecida e indisponibilidade.

Contar separadamente pedidos, volumes, paradas físicas, recebimentos e unidades tarifadas. Uma portaria autorizada pode reunir vários pedidos. Mesmo endereço não garante uma parada nem preço único. Validar carga, formato, acessos, prazos, cobrança, retorno, rastreio e restrições reais do prestador. Explicar impedimentos e oferecer divisão ou troca de veículo. Recalcular antes do despacho, preservando preço e prazo aceitos.

## 4. Antecipar sem incomodar

Aprender por família, produto, quantidade e ocasião. Distinguir rotina, presente e compra excepcional. Cruzar provável falta com o corte da última saída que chega a tempo. Oferecer repetir, editar, adiar ou pausar. Usar “sobrou, faltou ou deu certo?” e a abertura do pacote de reserva como sinais opcionais.

Separar elegibilidade comercial, autorização de aviso de rota e autorização de reposição. Revalidar consentimento, pausa, estoque, vaga e compra recente em qualquer canal antes de enviar. Deduplicar contatos. Silêncio encerra a tentativa. Previsão nunca cria pedido, cobrança ou demanda firme de produção.

## 5. Entrega esperada do agente

Partir da [referência analisada](https://github.com/nelsonboulangerie/django-shopman/tree/fabd16cdff06df3aa4cad8ee1bac7ce27b817042) e conferir a versão vigente. Revisar `DeliveryService`, `Courier`, `CourierRate`, `DeliveryCapabilities.multi_stop`, `MAX_RIDE_STOPS`, `ride_plan`, `courier`, `own_fleet`, APIs e Painel. Conferir também `fulfillment_window`, `resolve_delivery_fee_waiver`, grupos, audiências, consentimento e recompra do Concierge. Verificar o limite nos dois adaptadores e a tarifação por pedido. Validar limites contratuais da TaOn separadamente. O código analisado agrupa pedidos prontos para despacho. A descoberta antecipada de demanda é outra decisão.

Entregar mapa de reuso e lacunas com evidências, decisões pendentes, piloto mínimo, etapas com dependências, testes e reversão. Cobrir seis pedidos em uma portaria, duas entradas, veículo trocado, última vaga concorrente, despacho duplicado, entrega parcial e compra antes do aviso. Medir margem incremental por saída, custo real, pontualidade, intervenções da equipe, recompra e pausas. Comparar sugestões em silêncio antes de automatizar contatos.
