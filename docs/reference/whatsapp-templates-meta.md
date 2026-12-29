# WhatsApp — Pacote de templates Meta

> ## ✅ Copy reconciliada — estado externo precisa ser conferido antes de submeter
>
> O dono revisou todas as frases de uma vez em 25/09/2026. Os corpos abaixo são a coluna
> WhatsApp daquela revisão e estão reconciliados com o código e as migrações atuais.
>
> Isto **não prova o estado atual do catálogo Meta/ManyChat**. Antes de criar, reenviar ou
> mapear qualquer template, rode `manage.py manychat_flows --check` no staging e confira no
> painel nome, idioma, categoria, corpo, botões, aprovação e namespace. O ambiente local
> não possui o token nem o banco de staging e, portanto, não autoriza uma submissão.
>
> O `anuncio_novidade` continua bloqueado por uma decisão de Marketing sobre o destino do
> botão `Ver novidade`. Os outros 27 têm copy de referência, não uma autorização automática.
>
> Antes desta revisão a redação mudou duas vezes em 24 horas. Se mudar de novo, **pare de
> submeter antes de continuar**: template aprovado com texto errado não se edita, reaprova,
> e a fila da Meta leva 24-48h por rodada.

> ## Catálogo lido no ManyChat em 01/10/2026
>
> Configurações > WhatsApp > Modelos de Mensagem, leitura da tela (sem API). São 20 modelos:
> 19 aprovados, o `OTP` recusado (não faz falta: o código vai por SMS) e nenhum pendente.
>
> - **Aprovados deste pacote (14):** `pedido_recebido`, `pedido_recebido_fora_horario`,
>   `pedido_confirmado`, `pedido_pronto_retirada`, `pedido_pronto_entrega`,
>   `pedido_saiu_entrega`, `pedido_entregue` (⚠️ reclassificado como Marketing),
>   `nota_fiscal_disponivel`, `pedido_cancelado`, `pedido_nao_confirmado`,
>   `pedido_agendado_lembrete`, `pedido_nova_data`, `pedido_atualizado`, `pagamento_solicitado`.
> - **Aprovado depois desta leitura (1):** `pedido_encomenda_confirmada`, aprovado pela
>   Meta em 20/10/2026 (Utility), flow `content20261020201824_274658`, ligado no
>   `MANYCHAT_FLOW_MAP` como `order_accepted_preorder`.
> - **Aprovados fora deste pacote (5):** `AutoReply`, `LateResponse`, `OrderConfirmation`,
>   `product_available_alert`, `Unsold Bread` (os dois últimos Marketing).
> - **Faltam submeter, texto já revisado pelo dono em 25/09 (11):** `pagamento_confirmado`,
>   `pedido_em_preparo`, `link_pagamento_enviado`, `pagamento_lembrete`, ~~`pagamento_expirado`~~ (aposentado 14/10, ver abaixo),
>   `pagamento_falhou`, ~~`fila_vaga_disponivel`~~, ~~`fila_vaga_liberada`~~ (aprovados, ver
>   a leitura de 20/11 abaixo), `produto_chegou`, `reembolso_processado`, `pontos_fidelidade`.
> - **Aprovados pela Meta em 21/11/2026 (WP-G07, 3, Utility, pt_BR):** `pedido_atrasado`,
>   `pedido_item_em_falta`, `pedido_remarcar`, submetidos em 20/11 com o texto aprovado pelo
>   dono. Os flows foram criados e publicados no ManyChat em 21/11. Ver a seção "Os três
>   avisos do Avisar o cliente".
> - **Fora do go-live (Marketing) ou sem revisão de voz:** `ficou_pronto`, `anuncio_novidade`,
>   `pedido_compra` (fornecedor).
>
> No ManyChat a variável do corpo é um campo personalizado: `customer_name` é `cuf_14859629`,
> `order_ref_short` é `cuf_15003507`, `status_note` é `cuf_15003511` (lidos nos aprovados).

> ## Leitura do ManyChat em 20/11/2026 (pela coordenação)
>
> - **Aprovados:** `fila_vaga_disponivel`, `fila_vaga_disponivel_v2` e `fila_vaga_liberada`.
>   Este documento os dava como não submetidos; estavam aprovados.
> - **Recusado:** o `OTP`, como em 01/10. Não faz falta: o código vai por SMS (ver "OTP").
> - **Em revisão:** `pedido_atrasado`, `pedido_item_em_falta`, `pedido_remarcar`,
>   submetidos em 20/11 por volta das 16h. Aprovados em 21/11 (leitura da coordenação no
>   ManyChat: "Aprovado", Utility, PT-BR).

> Textos pt-BR dos templates transacionais da Nelson, **estruturados para maximizar aprovação**
> da Meta. Não é "burlar regra" — é **conformar ao formato** que a Meta exige.
> Pesquisa de regras: Meta + BSPs, jun/2026. Medição contra o código: 02/09/2026;
> voz e domínio remedidos em 25/09/2026.

**Submissão é pelo ManyChat.** O número da padaria é controlado por ele e continua sendo.
Meta Cloud API direta, WhatsApp Flows e segundo número estão **descartados**: a burocracia
da Meta (verificação, template aprovado, janela de 24h) é idêntica nos dois caminhos, então
o caminho direto não compra nada e custa uma migração.

---

## ⛔ ANTES DE SUBMETER — resolvido em 02/09

Três templates têm botão de URL e os três apontavam para lugar nenhum. O que se descobriu
ao medir contra o código, e o que ficou decidido:

**1. A base da loja é `https://www.nelsonboulangerie.com.br`.** Conferido no spec **vivo**
do `shopman-nelson` em 24/09/2026: `SHOPMAN_STOREFRONT_BASE_URL` e `SHOPMAN_DOMAIN` dizem
os dois `https://www.nelsonboulangerie.com.br`, e `.do/app.alpha-subdomains.yaml` no repo
acompanha. **Todo template novo nasce com `www.`.**

> ⚠️ O doc escreveu `menu.` até 24/09, e por duas vezes: o apex antes do corte de 01/09, o
> `menu.` depois dele. O site passou para `www.` em 17/09 e o parágrafo não acompanhou —
> ficou uma nota de rodapé dizendo `www.` por cima de um item dizendo `menu.`. Como o
> prefixo é **fixo dentro do template aprovado**, errá-lo não é edição de uma linha: é um
> ciclo de re-submissão à Meta, vezes cada template cujo botão usa o prefixo fixo (desde
> 02/10/2026 o `link_pagamento_enviado` também usa). Antes
> de submeter o primeiro botão, confira o spec vivo — não este parágrafo:
>
> ```
> doctl apps spec get 40b86e35-bafe-4a1a-a1b0-e124d3d9fd0f | grep -A2 STOREFRONT_BASE_URL
> ```
>
> `alpha.*` continua aposentado. Quando este trecho foi escrito não havia template aprovado
> com `menu.`; confirme o catálogo atual antes de usar essa afirmação operacionalmente.

**2. `/pedido/{ref}/pagar` não existe.** O único caminho é `/pedido/{ref}`
(`storefront_links.path_order_tracking`). Acompanhar e pagar são a MESMA tela: o Pix e o
cartão vivem inline no acompanhamento (PAYMENT-TRACKING-MERGE). Não há tela de pagamento.

**3. O aviso de pedido não leva credencial de login nem de conta.** Desde a decisão D5 do
dono (23/11/2026, OC-01), em todo canal: mensagem se encaminha, e um link que entrasse na
conta entregaria a conta a quem recebesse o encaminhamento.

**Atualização de 25/11/2026 (DEV-2026-093).** O link comum (`/pedido/{ref}`) abria no
navegador embutido do WhatsApp, que não tem a sessão do site, e o cliente que acabara de
entrar pelo WhatsApp tinha de entrar de novo. O dono: "Tem que ter uma forma de resolver
isso!!!". A Coordenação decidiu por ele: o aviso leva a **capacidade do pedido**,
`/pedido/{ref}~{selo}` (`shop/services/order_view_link.py`), um HMAC do `SECRET_KEY` sobre o
ref e a revisão do link (`Order.data.view_link_rev`). Ela abre AQUELE pedido e nada mais: não
loga, não abre conta, sacola, histórico nem tempo real; paga, fala com a loja e confirma o
recebimento; cancelar, avaliar e pedir de novo pedem a entrada; o endereço sai abreviado.
Vale com o pedido aberto e mais 7 dias depois de concluído ou cancelado, e revogar é trocar a
revisão. `tracking_url` e `payment_url` levam o link com o selo; `reorder_url` é
`/conta/pedidos`, sem nada.

A trava do ManyChat continua por desenho: `notification_manychat._safe_field_value` recusa
gravar link de acesso pessoal (qualquer valor com `?t=`, como `/a?t=`) como campo
personalizado; a capacidade do pedido não é link de acesso e passa, porque o
token passaria a viver em texto claro no perfil do cliente dentro de uma ferramenta SaaS de
marketing. Hoje só o `action_url` de campanha carrega link pessoal, e a gêmea pública
`<nome>_public` informada pelo emissor é o que sai no lugar dele.

### Decisão: o botão leva a REF, não o link

Todos os botões de URL usam **um só prefixo fixo**, com a ref no fim:

```
https://www.nelsonboulangerie.com.br/pedido/{{1}}
```

A variável `{{1}}` do botão mapeia para o campo personalizado **`order_ref`** — não para
`tracking_url`. Assim nenhuma URL precisa virar campo personalizado.

**Desde 25/11/2026 (DEV-2026-093) o VALOR que o adapter grava em `order_ref` é
`{ref}~{selo}`** (a chave `order_link_ref` do contexto, ver
`notification_manychat._shareable_context`). O prefixo do botão aprovado na Meta não muda,
então **nenhum modelo precisa ser re-submetido**: `https://www.nelsonboulangerie.com.br/pedido/{{1}}`
vira `/pedido/WEB-261125-A17~<selo>`, e a página troca o selo pelo acesso àquele pedido
(`POST /api/v1/tracking/{ref}/access/`) e limpa a URL. O campo `order_ref` só vai em botão,
nunca no corpo, então nenhum texto muda.

Quem abre `/pedido/{ref}` SEM selo e sem sessão continua vendo "Ele pode estar em outra
conta ou em outro aparelho, entre com seu telefone" e o botão **Entrar** que volta para o
mesmo pedido (`storefront-nuxt/app/presentation/orderAccess.ts`).

SMS e e-mail levam o mesmo link com o selo. Nenhum canal recebe link de entrada (`/a?t=`)
em aviso de pedido desde a OC-01; a trava é
`storefront/tests/security/test_aviso_de_pedido_sem_credencial.py`.

---

## Regras de ouro (por que cada template abaixo passa)

1. **Categoria certa.** Status de pedido/pagamento = **Utility**. Anúncio e fornada = **Marketing**.
   Categoria errada é a causa nº 1 de reprovação — a Meta avalia a intenção antes do conteúdo.
2. **Nunca placeholder no início ou no fim** do corpo. `{{1}}` no começo/fim = reprovação
   automática. Todo corpo abaixo **começa e termina com texto literal**.
3. **Sample values em toda variável** na submissão (acelera e evita reprovação).
4. **Utility = transacional puro.** Sem desconto, oferta, upsell, "aproveite", CTA persuasivo —
   senão vira Marketing (reprova como Utility e custa mais).
5. **Links viram BOTÃO de URL**, prefixo fixo + variável no FIM. Nunca URL solta no fim do texto.
6. **Corpo majoritariamente literal.** Template que é quase só variável reprova: a Meta precisa
   ver o que a mensagem diz. Vale para o `anuncio_novidade`, o mais arriscado do pacote.
7. Sem pedir dado sensível no corpo (cartão, CPF) — reprovação automática.
8. **Um corpo por evento, sem variantes.** `NotificationTemplate.event` é `unique=True` e o
   adapter busca um flow por evento (`_load_db_flow_ns`). Não existe "a versão com nome e a
   versão sem" da mesma mensagem: a frase escolhida tem de funcionar em **todos** os casos
   daquele evento. A única exceção é decidida e escolhida no código, não na copy: o
   `order_dispatched` com link do entregador sai pelo `pedido_saiu_entrega_rastreio`
   (evento-variante `order_dispatched_courier`), porque um botão não pode ficar vazio.
9. **Nada auto-suprimível atravessa.** A Meta não aceita parâmetro vazio, então todo pedaço
   que o código apaga sozinho quando não há dado **não pode virar variável**: `{eta_note}`,
   `{courier_tracking_suffix}`, `{reserve_note}`, `{deadline_note}`, `{waitlist_deadline_note}`, `{pix_suffix}`,
   `{reason_note}`, `{tracking_suffix}`, `{reorder_suffix}`, `{commitment_suffix}`, `{cancellation_reason_suffix}`. Eles continuam saindo inteiros
   por SMS e e-mail, que interpolam na hora. No template, ou a informação é fixa no texto,
   ou fica de fora.

> ### 📝 Para quem for reescrever as frases
>
> As sete primeiras regras são sobre o formato que a Meta exige. As duas últimas são as que
> pegam quem escreve copy boa e descobre tarde que ela não vira template — vale lê-las
> **antes** de redigir, não depois.
>
> Duas armadilhas a mais, que não são regra da Meta e sim do nosso caminho:
>
> - **Variável que pode chegar vazia quebra a frase em volta.** `customer_name` é o caso
>   vivo: o checkout da loja o exige, mas pedido anotado no PDV e ingestão do iFood não. Uma
>   frase com vírgula fixa (`Oi, {{1}}!`) não tem como se recompor sem o nome. Ou o dado é
>   garantido, ou a frase se vira sem ele.
> - **Link não vira texto, vira botão** (regra 5), e o botão tem numeração própria. Uma frase
>   que termina com "acesse o link abaixo" está pedindo um botão, não uma variável.

### Sample values do pacote

| Variável | Sample |
|---|---|
| Nome do cliente | `Ana` |
| Pedido, no corpo (final do ref) | `A17` |
| Ref do pedido, no botão | `NB-260902-A17` |
| Total | `R$ 38,00` |

> ⚠️ A ref **não** é `NB-1042`. O formato real é `{PREFIXO}-{AAMMDD}-{L##}`
> (`orderman/ids.py::generate_order_ref`), com o prefixo `NB` vindo de `order_ref_prefix`
> na config do canal. Sample com formato irreal atrapalha a revisão do botão.
>
> ⚠️ **No CORPO o pedido é chamado só pelo final** ("seu pedido A17"), decisão do dono de
> 25/09/2026: é o que o balcão fala e o que o card mostra em destaque, e é único no dia
> entre todos os canais (`generate_order_ref` sorteia de novo quando o final já foi dado).
> A variável do corpo liga ao campo `order_ref_short`; a do **botão** continua em
> `order_ref`, porque a URL precisa do ref completo.

---

## OTP — não existe neste pacote

O ManyChat **não tem a categoria Authentication** (só Marketing e Utility), então WhatsApp-OTP
é impossível por ali. **O código de verificação vai por SMS (Comtele)** — decidido, não é
pergunta aberta. Não há template de OTP a submeter. O modelo `OTP` que existe no ManyChat
está **Recusado** pela Meta (lido em 01/10 e de novo em 20/11/2026) e não faz falta.

---

## Utility — cliente

Formato: **Nome · Corpo · Variáveis · Botão**. Idioma `pt_BR`, categoria **Utility**.

> ### ✅ Estes corpos são a VOZ FECHADA de 25/09/2026
>
> O dono revisou **todas** as frases de uma vez e fechou. O que está abaixo é a coluna
> WhatsApp daquela revisão, transposta para o formato do template. A coluna SMS/e-mail
> vira `seed` + migração, em PR da sessão da voz.
>
> Por que os dois textos diferem de propósito: o SMS e o e-mail interpolam na hora e
> carregam link solto; o template aprovado não pode ter link no corpo (regra 5) nem
> variável que chegue vazia (regra 9). **Onde o SMS diz "Acompanhe por aqui: (link)", o
> template não diz nada — quem diz é o botão.**
>
> As regras que a voz aplicou, e que valem para ler qualquer corpo daqui:
>
> - **"Oi, {{1}}!" para abrir; "Oi, {{1}}." com ponto na notícia ruim** (cancelado, não
>   confirmado, prazo vencido, falha). Sem nome, o SMS/e-mail dizem "Oi!" sozinho — mas o
>   template **não tem esse recurso**, e é por isso que pedido sem nome sai por SMS.
> - **Voz feminina, é a concierge: "Obrigada".**
> - **Emoji só os da casa** — 💛✨, e 😌 nas notícias ruins. Saíram 🥐, 🥖 e 📦.
> - **O texto não repete o botão.** Sumiu todo "Toque no botão abaixo"; a ação fica escrita
>   só no botão ("Pagar pedido", "Tentar de novo", "Confirmar recebimento", "Pedir de novo",
>   "Ver saldo", "Garantir já", "Ver nota fiscal").
> - **`status_note` é a variável que nunca fica vazia.** Onde o texto precisaria de um dado
>   opcional (a hora prevista, o motivo), entra ela — e sem o dado ela traz uma frase-padrão
>   em vez de sumir. É o que permite à hora e ao motivo viajarem no template, coisa que a
>   regra 9 proibia enquanto eram sufixos auto-suprimíveis.

### `pedido_recebido` — evento `order_received`
- Corpo: `Oi, {{1}}! Recebemos seu pedido {{2}}. Estamos conferindo a disponibilidade e avisamos em seguida.`
- Vars: `{{1}}`=`Ana` (`customer_name`) · `{{2}}`=`A47` (`order_ref_short`)
- Botão URL: `Acompanhar pedido` → `/pedido/{{1}}` (`order_ref`)

### `pedido_recebido_fora_horario` — evento `order_received_outside_hours` 🆕
- Corpo: `Oi, {{1}}! Recebemos seu pedido {{2}} fora do nosso horário. Vamos conferir assim que abrirmos e avisamos por aqui.`
- Vars: `{{1}}`=`Ana` (`customer_name`) · `{{2}}`=`A47` (`order_ref_short`)
- Botão URL: `Acompanhar pedido` → `/pedido/{{1}}` (`order_ref`)

> 🆕 Template novo. Faltava por esquecimento: sem ele, o pedido que entra fora do horário
> não é avisado no WhatsApp fora da janela de 24h — que é justamente quando ele acontece.

### `pedido_confirmado` — evento `order_accepted`
- Corpo: `Seu pedido {{1}} está confirmado. O total é {{2}}. Vamos preparar com todo carinho. ✨`
- Vars: `{{1}}`=`A47` (`order_ref_short`) · `{{2}}`=`R$ 38,00` (`total`)
- Botão URL: `Acompanhar pedido` → `/pedido/{{1}}` (`order_ref`)

> ℹ️ **Só o pedido do dia sai por este modelo** quando a variante da encomenda está
> ligada. O texto do SMS, do e-mail e do WhatsApp dentro da janela diz "confirmado para
> retirada amanhã, a partir das 9h" (`{commitment_suffix}`, auto-suprimível, regra 9); este
> modelo não tem a data. A encomenda fora da janela sai pelo
> `pedido_encomenda_confirmada` (abaixo), ligado desde 20/10/2026; este modelo fica só
> com o pedido do dia.
>
> ⚠️ **Sem cumprimento e sem `customer_name`** — a numeração andou, `{{1}}` é o código do
> pedido. Este texto passou por três versões em dois dias (24/09 sem agradecimento, 25/09
> com "Oi, Ana!" e "Obrigado por nos prestigiar", e a revisão final); esta é a que vale.

### `pedido_encomenda_confirmada` — evento `order_accepted_preorder` 🆕 · ✅ aprovado pela Meta em 20/10/2026 (Utility), flow `content20261020201824_274658`
Variante do `order_accepted` com a data combinada. Não é evento emitido: o adapter
(`notification_manychat._preorder_accepted_variant`) a escolhe quando o pedido é
encomenda (`is_preorder` ou data depois de hoje, a mesma condição do texto livre) e o
flow dela está ligado (está, desde 20/10/2026). Pedido do dia segue no `pedido_confirmado`.
- Categoria: **Utility** · Idioma: **pt_BR**
- Corpo: `Sua encomenda {{1}} está confirmada para {{2}}. O total é {{3}}. Vamos preparar com todo carinho. ✨`
- Vars: `{{1}}`=`A47` (`order_ref_short`, `cuf_15003507`) · `{{2}}`=`retirada amanhã, a partir das 9h` (`status_note`, `cuf_15003511`, SEM ponto final) · `{{3}}`=`R$ 38,00` (`order_total_display`, `cuf_15003510`, o antigo `total`)
- Botão URL: `Acompanhar pedido` → `https://www.nelsonboulangerie.com.br/pedido/{{1}}` (`order_ref`, `cuf_15003508`)

> ℹ️ **`{{2}}` sai da mesma frase do texto livre.** `services/notification._commitment_note`
> monta "retirada amanhã, a partir das 9h" / "entrega no sábado, 24/10, …"; o texto livre
> usa a mesma frase com " para " na frente (`_commitment_suffix`). Uma fonte só. No pedido
> do dia a frase é vazia, e é isso que mantém o `pedido_confirmado` (a Meta não aceita
> variável vazia, regra 9).
>
> ✅ **Ligado em 20/10/2026.** O flow "Aviso: encomenda confirmada (order_accepted_preorder)"
> envia o modelo aprovado, e o namespace dele está em
> `MANYCHAT_FLOW_MAP["order_accepted_preorder"]` (`config/settings.py`), como
> `pedido_nova_data` e `pedido_atualizado`. Sem flow para a variante (por exemplo, se a
> chave sair do mapa), a encomenda volta a sair pelo `pedido_confirmado`, sem a data, e o
> adapter registra `manychat.preorder_accepted_flow_pending` (info). O
> `NotificationTemplate` do evento `order_accepted_preorder`, se existir, tem precedência.

### `pedido_em_preparo` — evento `order_preparing`
- Corpo: `Estamos preparando seu pedido {{1}} com todo carinho. {{2}}. Qualquer dúvida, estamos à disposição.`
  ⚠️ **Corpo aprovado pelo dono em 02/10/2026** (o ManyChat recusou o corpo de 25/09 por ter menos de 7 palavras fixas para 2 variáveis). O de 25/09 fica só como histórico.
- Vars: `{{1}}`=`A47` (`order_ref_short`) · `{{2}}`=`Previsto para ficar pronto às 18h20. Mas avisamos assim que estiver` (`status_note`)
- Botão URL: `Acompanhar pedido` → `/pedido/{{1}}` (`order_ref`)

> ⚠️ **O ponto final é FIXO, fora da variável** — o `status_note` entra sem ponto. É o que
> impede o corpo de terminar em variável (regra 2). O ✨ que fazia esse papel saiu por
> decisão do dono em 25/09.
>
> ⚠️ **Submeta este depois de dois ou três já aprovados.** Terminar em `{{2}}.` é o corpo
> mais justo do pacote na regra 2: a Meta recusa corpo que **termine em variável**, e aqui
> só um ponto literal separa. Deve passar, mas se algum reprovar por isso vai ser este — e
> é melhor descobrir com o padrão já provado pelos outros.
>
> ℹ️ Sem hora calculável, o `status_note` diz "Avisamos assim que estiver pronto". Nunca
> chega vazio, que é o ponto dele.

### `pedido_pronto_retirada` — evento `order_ready_pickup`
- Corpo: `Seu pedido {{1}} está pronto e esperando por você no balcão. ✨`
- Vars: `{{1}}`=`A47` (`order_ref_short`)
- **Dois** botões URL: `Como chegar` (link FIXO do Google Maps da loja, sem variável) · `Ver pedido` → `/pedido/{{1}}` (`order_ref`)

> ℹ️ A Meta aceita **até dois** botões de URL por template. O `Como chegar` é estático — não
> tem variável nenhuma, é a URL do Maps colada inteira. O outro template do pacote com
> dois botões é o `pedido_saiu_entrega_rastreio`.

### `pedido_pronto_entrega` — evento `order_ready_delivery`
- Corpo: `Seu pedido {{1}} está pronto e aguardando o entregador. Avisamos assim que sair.`
- Vars: `{{1}}`=`A47` (`order_ref_short`)
- Botão URL: `Acompanhar pedido` → `/pedido/{{1}}` (`order_ref`)

### `pedido_saiu_entrega` — evento `order_dispatched`
- Corpo: `Seu pedido {{1}} saiu para entrega. Quando receber, é só confirmar.`
- Vars: `{{1}}`=`A47` (`order_ref_short`)
- Botão URL: `Confirmar recebimento` → `/pedido/{{1}}` (`order_ref`)

> ℹ️ Este é o aviso **sem rastreio**: entrega própria, corrida sem link ainda, ou a
> variante abaixo não ligada. Quando a corrida (TaOn/Machine) tem link de rastreio, o
> adapter troca para o `pedido_saiu_entrega_rastreio`, que leva o link num segundo botão
> (decisão do dono, 13/10/2026). O sufixo do SMS e do e-mail continua como era (regra 9).

### `pedido_saiu_entrega_rastreio` — evento `order_dispatched_courier` 🆕
Variante do `order_dispatched` com o link do entregador. Não é evento emitido: o adapter
(`notification_manychat._courier_tracking_variant`) a escolhe quando o pedido tem
`courier_tracking_url` e o flow dela está ligado.
- Categoria: **Utility** · Idioma: **pt_BR**
- Corpo: `Seu pedido {{1}} saiu para entrega. No botão abaixo você acompanha o entregador até a sua porta. Quando receber, é só confirmar. ✨`
- Vars: `{{1}}`=`A47` (`order_ref_short`)
- **Dois** botões URL: `Acompanhar entregador` → `<base do link da TaOn>{{1}}` (`courier_tracking_path`) · `Confirmar recebimento` → `https://www.nelsonboulangerie.com.br/pedido/{{1}}` (`order_ref`)

> ⛔ **Não submeter antes de medir o link real da TaOn.** A Meta só aceita botão dinâmico
> com prefixo FIXO e a variável no fim, e o prefixo não se edita depois de aprovado. Por
> isso a base é configuração: `SHOPMAN_MACHINE["tracking_link_base"]`, lida da env
> `MACHINE_TRACKING_LINK_BASE` (vazia por padrão). O formato do `tracking_url` da corrida
> ainda **não foi medido**; será no passo 6 da corrida de prova
> (`docs/runbooks/courier-machine-homologacao.md`). Com o link real em mãos: a base é tudo
> antes do pedaço que muda por corrida (domínio e caminho fixos, `https://`), e o sample
> da variável é o pedaço. Se o pedaço que muda estiver no MEIO do link, ou depois de um
> `#`, este template não serve como está: pare e reveja (o mesmo motivo que tirou o link
> do Stripe do `link_pagamento_enviado`).
>
> **O que montar no ManyChat, nesta ordem:** (1) o campo personalizado
> `courier_tracking_path` (texto), com este nome exato; (2) o modelo, com o corpo e os dois
> botões acima, a variável do corpo ligada ao `order_ref_short` e a do primeiro botão ao
> `courier_tracking_path`; (3) depois de aprovado, o flow "Aviso: saiu para entrega com
> rastreio"; (4) o namespace dele no Admin, `NotificationTemplate` do evento
> `order_dispatched_courier` (ou `MANYCHAT_FLOW_MAP["order_dispatched_courier"]`, que pede
> deploy); (5) a env `MACHINE_TRACKING_LINK_BASE` com a base medida.
>
> **O que acontece em cada caso** (o adapter nunca manda o botão com link quebrado ou vazio):
> sem corrida ou sem link, sai o `pedido_saiu_entrega`, em silêncio; com link e sem o flow
> da variante, sai o `pedido_saiu_entrega` com `logger.warning` dizendo que saiu sem o link;
> com o flow ligado mas base vazia, link fora da base, resto vazio ou com token de acesso na
> query, sai o `pedido_saiu_entrega` com `logger.error` (falhar gritando). O campo guarda só
> o resto do link da TaOn, que é o mesmo que o SMS já entrega ao cliente; nenhum link de
> sessão da loja vira campo.

### `pedido_entregue` — evento `order_delivered`
> ⚠️ **A Meta reclassificou este template como MARKETING** (lido no ManyChat em 01/10/2026:
> Configurações > WhatsApp > Modelos de Mensagem, `pedido_entregue`, categoria Marketing,
> aprovado). Efeito: custa como Marketing, e quem recusou mensagem de marketing deixa de
> recebê-lo. Os outros 17 aprovados seguem Utility.

- Corpo: `Seu pedido {{1}} foi entregue. Qualquer dúvida, estamos à disposição.`
  ⚠️ **Corpo aprovado pelo dono em 02/10/2026** (a Meta reclassificou o de 25/09 como Marketing; nasce `pedido_entregue_v2`, Utility, só com `{{1}}`=`order_ref_short`, sem botão). O de 25/09 fica só como histórico.
- Vars: `{{1}}`=`A47` (`order_ref_short`) · `{{2}}`=`Ana` (`customer_name`)
- Sem botão.

> ⚠️ **O nome está no MEIO e é `{{2}}`, não `{{1}}`.** É o único template do pacote com essa
> ordem. Ligar na ordem de costume produz "Seu pedido Ana foi entregue".

### `nota_fiscal_disponivel` — evento `fiscal_note_ready` 🆕
- Corpo: `A nota fiscal do pedido {{1}} está disponível.`
- Vars: `{{1}}`=`A47` (`order_ref_short`)
- Botão URL: `Ver nota fiscal` → `/pedido/{{1}}` (`order_ref`)

### `pedido_cancelado` — evento `order_cancelled`
- Corpo: `Oi, {{1}}. Seu pedido {{2}} foi cancelado. {{3}} Qualquer dúvida, estamos à disposição. 😌`
- Vars: `{{1}}`=`Ana` (`customer_name`) · `{{2}}`=`A47` (`order_ref_short`) · `{{3}}`=`Motivo: item indisponível.` (`status_note`)
- Botão URL: `Ver detalhes` → `/pedido/{{1}}` (`order_ref`)

> ℹ️ Aqui o `status_note` fica no **meio** do texto, então ele vem **com** ponto final — ao
> contrário do `pedido_em_preparo`, onde o ponto é fixo. Sem motivo informado, diz "Os
> detalhes estão no pedido.".
>
> ℹ️ "Oi, {{1}}." com **ponto**, não com exclamação: é notícia ruim.
>
> ℹ️ É também o aviso do **Pix vencido** (P1-9, 14/10/2026): um só, com `{{3}}` = *"O Pix
> venceu e nada foi cobrado. Se ainda quiser, é só fazer um novo pedido."*

### `pedido_nao_confirmado` — evento `order_rejected`
- Corpo: `Oi, {{1}}. Não conseguimos confirmar seu pedido {{2}} desta vez. {{3}} Se houve cobrança, devolvemos o valor. Qualquer dúvida, estamos à disposição. 😌`
- Vars: `{{1}}`=`Ana` (`customer_name`) · `{{2}}`=`A47` (`order_ref_short`) · `{{3}}`=`Motivo: item indisponível.` (`status_note`)
- Botão URL: `Ver detalhes` → `/pedido/{{1}}` (`order_ref`)

> ℹ️ Saiu o "Nada foi cobrado": quem pagou no checkout e teve o pedido recusado **foi**
> cobrado e recebe estorno. "Se houve cobrança, devolvemos o valor" serve aos dois casos.

### `pedido_agendado_lembrete` — evento `preorder_reminder`
- Corpo: `Oi, {{1}}! Lembrando que seu pedido {{2}} está agendado para amanhã. Vamos preparar com todo carinho. ✨`
- Vars: `{{1}}`=`Ana` (`customer_name`) · `{{2}}`=`A47` (`order_ref_short`)
- Botão URL: `Acompanhar pedido` → `/pedido/{{1}}` (`order_ref`)

### `pedido_nova_data` — evento `order_rescheduled` · ✅ APROVADO na Meta (29/09/2026) · flow `content20260929125821_042737`
A data combinada mudou (`services/reschedule`). Voz conferida contra os templates já aprovados na Meta (doc "Copies dos templates: revisado × no ar"): "Oi, {{nome}}!", "seu pedido", fecho "Qualquer dúvida, estamos à disposição.", sem emoji de festa (evita reclassificação como Marketing).
- Corpo: `Oi, {{1}}! Seu pedido {{2}} foi reagendado para {{3}}. Qualquer dúvida, estamos à disposição.`
- Vars: `{{1}}`=`Ana` (`customer_name`) · `{{2}}`=`A17` (`order_ref_short`) · `{{3}}`=`sábado, 04/10, a partir das 9h` (`status_note`, nunca vazio, sem ponto final)
- Botão URL: `Acompanhar pedido`
- 12 palavras literais para 3 variáveis (a Meta recusa template com variável demais para o texto).

### `pedido_atualizado` — evento `order_updated` · ✅ APROVADO na Meta (29/09/2026) · flow `content20260929130117_994990`
A encomenda foi editada no balcão (`services/order_edit`): itens, recebimento, data ou observação. A informação que muda vem INTEIRA na variável, com os próprios pontos finais — o mesmo padrão do `{{Motivo: item indisponível.}}` do cancelado. Montada por regra a partir da diferença da edição; acima de 3 mudanças de itens vira resumo ("Ajustamos 5 itens.").
- Corpo: `Oi, {{1}}! Atualizamos seu pedido {{2}} conforme combinado. {{3}} Qualquer dúvida, estamos à disposição.`
- Vars: `{{1}}`=`Ana` (`customer_name`) · `{{2}}`=`A17` (`order_ref_short`) · `{{3}}`=`Saiu 1 Baguete e entrou 1 Croissant. O novo total é R$ 42,00. Devolvemos R$ 6,00 no seu cartão.` (`status_note`, nunca vazio, termina com ponto)
- Botão URL: `Acompanhar pedido`
- 11 palavras literais para 3 variáveis.

### Os três avisos do "Avisar o cliente" (WP-G07) · texto aprovado pelo dono em 20/11/2026 · ✅ **APROVADOS na Meta em 21/11/2026**

O Caixa avisa o cliente com um toque no detalhe do pedido, pela API (decisão 4 do plano do
Gestor, 17/11/2026). São mensagens que a casa inicia, então cada uma precisa de modelo
aprovado. A voz é a do diálogo "Resolver" (aprovada em 19/11): "Aqui é da Nelson
Boulangerie 💛 … e sinto muito por isso", primeira pessoa, sem travessão. O dono aprovou os
três em 20/11 ("1 (depois revisamos mais detalhadamente…)"), com a troca do item B para
"vai faltar o item …". Os três foram submetidos no ManyChat em 20/11, por volta das 16h, e
a Meta os aprovou em 21/11 (Utility, pt_BR). Os eventos existem desde o #2895, e as linhas
do `NotificationTemplate` desde a migração `shop.0127`.

**Como o flow se liga ao evento.** Cada modelo tem um flow publicado no ManyChat (21/11), com
um passo só: o modelo aprovado, `{{1}}`=`customer_name`, `{{2}}`=`order_ref_short`,
`{{3}}`=`status_note` e a URL do botão "Acompanhar pedido" ligada a `order_ref`. O
namespace se grava no `whatsapp_flow_ns` do evento pelo app de Marketing: Configurações →
Plataformas → WhatsApp → "Avisos automáticos", escolhendo a mensagem ("Vai atrasar",
"Faltou um item", "Precisamos remarcar") e o modelo aprovado da lista. O comando revalida o
flow no catálogo vivo e pede versão, confirmação, TOTP e auditoria (ADR-042: configuração
de loja não entra por `settings`). Sem o `whatsapp_flow_ns`, o aviso sai em texto livre,
que a Meta só entrega dentro da janela de 24 h.

Quando o cliente responde, abre a janela de 24 h e a conversa segue em texto livre. Feita a
troca ou a remarcação no PDV, saem sozinhos o `pedido_atualizado` e o `pedido_nova_data`
(aprovados em 29/09).

#### `pedido_atrasado` — evento `order_delayed` · ✅ APROVADO na Meta (21/11/2026) · flow `content20261121063856_606640` ("Aviso: vai atrasar (order_delayed)")
O Caixa toca "Vai atrasar" no pedido e escolhe a nova hora.
- Categoria: **Utility** · Idioma: **pt_BR**
- Corpo: `Oi, {{1}}! Aqui é da Nelson Boulangerie 💛 Seu pedido {{2}} vai atrasar um pouco: a nova previsão é {{3}}, e sinto muito por isso. Qualquer dúvida, é só responder aqui.`
- Vars: `{{1}}`=`Ana` (`customer_name`, `cuf_14859629`) · `{{2}}`=`A17` (`order_ref_short`, `cuf_15003507`) · `{{3}}`=`hoje, às 16h30` (`status_note`, `cuf_15003511`, nunca vazio, sem ponto final)
- Botão URL: `Acompanhar pedido` → `https://www.nelsonboulangerie.com.br/pedido/{{1}}` (`order_ref`, `cuf_15003508`)

#### `pedido_item_em_falta` — evento `order_item_missing` · ✅ APROVADO na Meta (21/11/2026) · flow `content20261121063922_615944` ("Aviso: faltou um item (order_item_missing)")
O Caixa toca "Faltou um item" e marca qual, e quanto.
- Categoria: **Utility** · Idioma: **pt_BR**
- Corpo: `Oi, {{1}}! Aqui é da Nelson Boulangerie 💛 No seu pedido {{2}}, vai faltar o item {{3}}, e sinto muito por isso. Posso trocar por outro produto ou devolver esse valor. Me responde aqui como fica melhor para você.`
- Vars: `{{1}}`=`Ana` (`customer_name`) · `{{2}}`=`A17` (`order_ref_short`) · `{{3}}`=`Focaccia (2 unidades)` (`status_note`, nunca vazio; com mais de um item, o código junta: `Focaccia (2 unidades) e Brioche (1 unidade)`)
- Botão URL: `Acompanhar pedido`

> ℹ️ **"o item", e não "a".** A troca aprovada foi "vai faltar a Focaccia (2 unidades)",
> mas um artigo fixo erra o gênero de metade do catálogo ("a Croissant"), e o catálogo não
> guarda o gênero do nome. O dono escolheu "vai faltar o item Focaccia (2 unidades)" em
> 20/11; o item e a quantidade continuam variáveis.

#### `pedido_remarcar` — evento `order_reschedule_needed` · ✅ APROVADO na Meta (21/11/2026) · flow `content20261121063910_235375` ("Aviso: precisamos remarcar (order_reschedule_needed)")
O Caixa toca "Precisamos remarcar": o pedido inteiro não fica pronto na data combinada.
- Categoria: **Utility** · Idioma: **pt_BR**
- Corpo: `Oi, {{1}}! Aqui é da Nelson Boulangerie 💛 Não vamos conseguir aprontar seu pedido {{2}} para {{3}}, como combinamos, e sinto muito por isso. Posso remarcar para outro dia ou cancelar e devolver o valor. Me responde aqui como fica melhor para você.`
- Vars: `{{1}}`=`Ana` (`customer_name`) · `{{2}}`=`A17` (`order_ref_short`) · `{{3}}`=`retirada amanhã, a partir das 9h` (`status_note`, a mesma frase do `pedido_encomenda_confirmada`, `services/notification._commitment_note`, sem ponto final)
- Botão URL: `Acompanhar pedido`

> ℹ️ **Os três pedem o nome do cliente** (`{{1}}`): a Meta não aceita variável vazia. Na
> encomenda o nome sempre existe (o PDV e a loja o pedem). O iFood fica de fora do gesto.
>
> ℹ️ **O que é editável no Admin, e o que não é.** O `NotificationTemplate` do evento
> (Admin, por evento) guarda o assunto, o corpo que sai por SMS, e-mail e WhatsApp dentro
> da janela de 24 h, e o `whatsapp_flow_ns` (qual modelo aprovado o WhatsApp usa fora da
> janela). Tudo isso o lojista edita e vale na hora. **O corpo do modelo aprovado na Meta
> não se edita:** mudar uma palavra é submeter de novo e esperar a reaprovação (24-48 h),
> e então trocar o `whatsapp_flow_ns` no Admin para o flow novo.

### `pagamento_solicitado` — evento `payment_requested`
- Corpo: `Oi, {{1}}! Seu pedido {{2}} está reservado. Falta só o pagamento.`
- Vars: `{{1}}`=`Ana` (`customer_name`) · `{{2}}`=`A47` (`order_ref_short`)
- Botão URL: `Pagar pedido` → `/pedido/{{1}}` (`order_ref`)

> ℹ️ O código Pix copia-e-cola **não** viaja no template (é longo e opcional). Fica no
> SMS/e-mail; aqui a pessoa chega pela tela do pedido, onde o Pix e o cartão estão inline.

### `pagamento_cartao_falhou` — evento `payment_requested_card_repayment` 🆕 · ✅ aprovado pela Meta em 07/11/2026 (Utility), flow `content20261107173252_896774`
Variante do `payment_requested` no NOVO pagamento: a cobrança do cartão não passou
depois do aceite, a reserva antiga foi anulada e o cliente paga de novo (decisão do
dono, 07/11/2026). Não é evento emitido: o adapter
(`notification_manychat._card_repayment_variant`) a escolhe quando o pedido tem
`payment.repayment`, o canal aceita Pix, o método ainda é cartão e há prazo.
- Categoria: **Utility** · Idioma: **pt_BR**
- Corpo: `Oi, {{1}}! A cobrança no cartão do seu pedido {{2}} falhou, e nada foi cobrado. Seu pedido segue reservado até {{3}}: dá para pagar com Pix ou com outro cartão. 💛`
  (o prazo saiu do fim com o sim do dono, 07/11/2026: o ManyChat recusa corpo que termina em
  variável, e o `. 💛` depois dela não conta como texto, a mesma recusa do `pagamento_falhou`)
- Vars: `{{1}}`=`Ana` (`customer_name`) · `{{2}}`=`A47` (`order_ref_short`) · `{{3}}`=`hoje às 18h30` (`payment_deadline`)
- Botão URL: `Pagar pedido` → `/pedido/{{1}}` (`order_ref`)

> ✅ **Ligado em 07/11/2026.** O flow "Aviso: cartão falhou, novo pagamento
> (payment_requested_card_repayment)" (`content20261107173252_896774`) está em
> `MANYCHAT_FLOW_MAP["payment_requested_card_repayment"]` (`config/settings.py`).
>
> ⛔ **Falha fechada.** Enquanto o modelo não estiver aprovado e o flow ligado
> (`MANYCHAT_FLOW_MAP["payment_requested_card_repayment"]` ou o `NotificationTemplate`
> do evento), o aviso sai pelo `pagamento_solicitado` aprovado, e o adapter registra
> `manychat.card_repayment_flow_pending` (info). Nunca sai texto que a Meta não aprovou.

### `link_pagamento_enviado` — evento `payment_link_sent`
Pedido remoto anotado no PDV (encomenda por telefone/WhatsApp): a venda fechou e o cliente paga pelo link.
- Corpo: `Oi, {{1}}! Anotamos seu pedido {{2}} no valor de {{3}}. Pague até {{4}} para garantir. Depois disso liberamos a reserva.`
- Vars: `{{1}}`=`Ana` (`customer_name`) · `{{2}}`=`A47` (`order_ref_short`) · `{{3}}`=`R$ 38,00` (`total`) · `{{4}}`=`hoje às 18h` (`payment_deadline`)
- Botão URL: `Pagar pedido` → `/pedido/{{1}}` (`order_ref`)

> ✅ **O botão leva à tela do pedido, não à cobrança (decisão do dono, 02/10/2026).** A Meta
> exige domínio fixo com a variável no fim, e o link do Stripe termina em `#…`, que corre o
> risco de ser codificado no caminho. A tela do pedido já mostra o link de cobrança: para
> `method == "link"` ela trata como checkout hospedado
> (`surfaces/storefront-nuxt/app/presentation/payment.ts:15-16`) e desenha o botão "Pagar com
> cartão" com `href=checkout_url` (`surfaces/storefront-nuxt/app/components/PaymentBlock.vue:53-62`).
> O preço é um toque a mais; o mesmo do `pagamento_solicitado`.

> ✅ **`{{4}}` nunca chega vazio — medido em 25/09/2026, não suposto.** Era a única
> dependência de dado opcional do pacote, e o caminho foi percorrido inteiro: o
> `payment_link_sent` só sai de `pos._send_payment_link`, depois do `initiate` e com a
> `checkout_url` já gravada; para `method == "link"` os dois adapters que emitem link
> (`payment_stripe` e `payment_mock` — a Efí só faz Pix) calculam
> `_payment_link.link_expires_at(...)`, que **sempre** devolve um instante
> (`max(agora + TTL_MIN, min(janela, corte))`, nunca `None`); o `services/payment.initiate`
> copia `intent.expires_at` para `order.data["payment"]["expires_at"]`, que é de onde o
> `payment_deadline` é lido; e a janela do canal (`link_timeout_minutes`) é validada `> 0`
> no `ChannelConfig`. O único jeito de faltar seria um terceiro adapter de link que não
> usasse `link_expires_at`, e não existe nenhum.

### `pagamento_confirmado` — evento `payment_confirmed`
- Corpo: `Obrigada, {{1}}! Recebemos o pagamento do seu pedido {{2}}. Vamos atualizando você por aqui.`
- Vars: `{{1}}`=`Ana` (`customer_name`) · `{{2}}`=`A47` (`order_ref_short`)
- Botão URL: `Acompanhar pedido` → `/pedido/{{1}}` (`order_ref`)

### `pagamento_lembrete` — evento `payment_reminder`
- Corpo: `Oi, {{1}}! Seu pedido {{2}} ainda aguarda o pagamento via Pix.`
- Vars: `{{1}}`=`Ana` (`customer_name`) · `{{2}}`=`A47` (`order_ref_short`)
- Botão URL: `Pagar pedido` → `/pedido/{{1}}` (`order_ref`)

### ~~`pagamento_expirado`~~ — APOSENTADO (P1-9, 14/10/2026), **não submeter**

> ⛔ O evento `payment_expired` deixou de existir. O Pix vencido mandava dois avisos
> (este + `pedido_cancelado`); agora manda um só, o `pedido_cancelado` **já aprovado**, com
> a frase do prazo no `{{3}}` (`status_note`): *"O Pix venceu e nada foi cobrado. Se ainda
> quiser, é só fazer um novo pedido."* (nos outros meios, *"O prazo para pagar acabou e
> nada foi cobrado. …"*). Nenhum modelo novo a submeter. O texto abaixo fica só como histórico.

- Corpo (histórico): `Oi, {{1}}. O prazo para pagar o pedido {{2}} acabou e liberamos a reserva. Nada foi cobrado.`
- Vars: `{{1}}`=`Ana` (`customer_name`) · `{{2}}`=`A47` (`order_ref_short`)
- Botão URL: `Pedir de novo` → `https://www.nelsonboulangerie.com.br/conta/pedidos` (link **fixo**, sem variável)

### `pagamento_falhou` — evento `payment_failed`
- Corpo: `Oi, {{1}}. Não conseguimos gerar o pagamento do seu pedido {{2}}. Qualquer dúvida, estamos à disposição.`
  ⚠️ **Corpo aprovado pelo dono em 02/10/2026** (o ManyChat recusou o de 25/09 por terminar em variável (o ponto final sozinho não conta)). O de 25/09 fica só como histórico.
- Vars: `{{1}}`=`Ana` (`customer_name`) · `{{2}}`=`A47` (`order_ref_short`)
- Botão URL: `Tentar de novo` → `/pedido/{{1}}` (`order_ref`)

> ℹ️ O botão abre o pedido, onde ficam o Pix e o cartão. Não há tela de pagamento separada
> (PAYMENT-TRACKING-MERGE).

### `reembolso_processado` — evento `payment_refunded` 🆕
- Corpo: `Oi, {{1}}! Devolvemos {{2}} do seu pedido {{3}}. {{4}}. Qualquer dúvida, estamos à disposição.`
- Vars: `{{1}}`=`Ana` (`customer_name`) · `{{2}}`=`R$ 38,00` (`refund_amount_display`, o valor DESTE estorno) · `{{3}}`=`A47` (`order_ref_short`) · `{{4}}`=`O valor volta por Pix para a conta que fez o pagamento. Costuma cair em instantes, mas pode demorar mais, conforme o banco` (`status_note`)
- Sem botão.

> ℹ️ **Emitido desde o P1-9 (13/10/2026)**: sai quando o gateway devolveu (Pix/cartão
> online), um por estorno (`services/payment._notify_refund`). Estorno sem gateway
> (maquininha, dinheiro) não avisa. ⚠️ O corpo mudou: o template **ainda não foi
> submetido** à Meta com este texto; até ser aprovado e mapeado, o aviso sai pelo
> texto livre do ManyChat (janela de 24h) e cai para SMS/e-mail fora dela.

### `pedido_devolvido` — evento `order_returned` 🆕
- Corpo: `Oi, {{1}}. Registramos a devolução de todos os itens do seu pedido {{2}}. {{3}}. Qualquer dúvida, estamos à disposição.`
- Vars: `{{1}}`=`Ana` (`customer_name`) · `{{2}}`=`A47` (`order_ref_short`) · `{{3}}`=`O valor volta pela mesma forma de pagamento, e avisamos por aqui quando a devolução for feita` (`status_note`)
- Botão URL: `Ver detalhes` → `/pedido/{{1}}` (`order_ref`)

> ⚠️ **Não submetido** (P1-9, 13/10/2026). Até existir, o aviso sai pelo texto livre
> do ManyChat e pelos fallbacks (SMS/e-mail).

### `fila_vaga_disponivel` — evento `waitlist_available` · `_v2` aprovado (leitura de 20/11/2026)
- Corpo: `Oi, {{1}}! A fornada que você esperava ficou pronta. Confirme seu pedido {{2}} para garantir a sua vaga.`
  ⚠️ **Corpo revisto em 19/11/2026** pela regra do dono de 16/11 ("ficar pronto", nunca "sair do forno") e pela palavra da fila ("vaga"). O corpo aprovado em 02/10/2026 dizia "…que você esperava saiu. Confirme o pedido {{2}} para garantir o seu."; na leitura do ManyChat de 20/11/2026 aparecem **aprovados** os dois: `fila_vaga_disponivel` (o corpo antigo) e `fila_vaga_disponivel_v2`. O que vale é o `_v2`, Utility, com o mesmo botão `Confirmar pedido`; o antigo diz "saiu" e não deve ser ligado.
- Vars: `{{1}}`=`Ana` (`customer_name`) · `{{2}}`=`A47` (`order_ref_short`)
- Botão URL: `Confirmar pedido` → `/pedido/{{1}}` (`order_ref`)

> ⚠️ Não ligar `waitlist.enabled` antes do #392 estar no ar — ver a política de fila.

> **O prazo da vaga (dono, 29/12/2026).** Vai dentro do `{{2}}`: `order_ref_short` sai como `A47 até as 9h15`, e a frase aprovada lê "Confirme seu pedido A47 até as 9h15 para garantir a sua vaga". Nenhum modelo nem campo novo. Sem prazo, vai só `A47`.

### `fila_vaga_liberada` — evento `waitlist_released` · aprovado (leitura de 20/11/2026)
- Corpo: `Oi, {{1}}. O prazo para confirmar o pedido {{2}} acabou e liberamos a reserva. Nada foi cobrado.`
- Vars: `{{1}}`=`Ana` (`customer_name`) · `{{2}}`=`A47` (`order_ref_short`)
- Botão URL: `Pedir de novo` → `https://www.nelsonboulangerie.com.br/conta/pedidos` (link **fixo**, sem variável)

> ℹ️ Tinha a mesma forma do `pagamento_expirado`, aposentado em 14/10/2026 (o Pix vencido
> agora sai pelo `pedido_cancelado`).

### `concierge_resposta_pronta` — evento `concierge_answer_ready` 🆕 · texto aprovado pelo dono em 21/11/2026 · ⏳ submetido em 21/11/2026 (ManyChat, Utility, pt_BR, corpo exato), em análise na Meta (#3004)
- Corpo (WP-16 da Concierge): `A equipe respondeu a sua pergunta. Responda esta mensagem para eu te mostrar a resposta 💛`
- Vars: nenhuma. Botão: nenhum (a resposta do cliente reabre a janela de 24 horas).
- Categoria: Utility.
- Uso: a equipe respondeu uma verificação da Concierge ("vou verificar") depois da janela de 24 horas;
  a resposta fica guardada (`verification.STORED`) e sai na próxima mensagem do cliente.
- Ligar só depois de aprovado pela Meta: o flow vai em `MANYCHAT_FLOW_MAP["concierge_answer_ready"]` (ou no
  `NotificationTemplate` do Admin), e `manage.py manychat_flows --check` confere. Sem o flow, a Concierge
  não promete resposta fora da janela (falha fechada, WP-05).

### `confirmar_numero` — evento `phone_confirmation_requested` 🆕 · ⏳ submetido na Meta em 24/11/2026 (Utility, pt_BR, botão `Sim, é meu`), em revisão

Decisão do dono D4 (23/11/2026): quando a equipe grava um telefone (PDV, ficha do Gestor,
pedido anotado por telefone), o cliente recebe no WhatsApp "Confirme que este número é seu"
e confirma com um toque. Até confirmar, o número não resolve para a conta pela loja
(`guestman.adapters.auth.IdentityResolver.resolve`). Decisão D (24/11/2026): o código
certo do SMS também confirma, porque prova a posse do número; quem entra pelo código no
número do balcão confirma e entra no mesmo gesto (`IdentityResolver.create` entrega o
cadastro sem prova a quem acabou de provar o contato; prova `otp_sms`). Quem pede é
`shop/services/phone_confirmation.py`; o registro do pedido mora em
`Customer.metadata["phone_confirmation"]` (`data-schemas.md`).

- Corpo proposto: `Oi! Este número acabou de ser cadastrado na Nelson Boulangerie. Se ele é seu, confirme no botão abaixo. Se não foi você, é só ignorar esta mensagem.`
- Vars: nenhuma. **Sem nome de propósito**: se a equipe errou um dígito, quem recebe não
  lê o nome de outra pessoa (e a regra da variável vazia não se aplica).
- Botão de **resposta rápida** (não de URL): `Sim, é meu`.
- Categoria: Utility (confirmação de cadastro, sem oferta).
- Como o toque confirma: a resposta rápida é uma mensagem do próprio número para a loja.
  Ela chega pelo ManyChat, e a Concierge, ao identificar quem escreveu
  (`ManychatIdentityBridge.upsert_subscriber` → `ManychatService.sync_subscriber`), grava o
  contato como verificado pelo canal (`channel_asserted`). É o caminho que já existe; não
  há link nem token. No flow do modelo, o botão `Sim, é meu` deve entregar a mensagem ao
  mesmo webhook da Concierge (ou responder "Obrigada! Número confirmado 💛" e acionar o
  mesmo webhook). ⚠️ Toda mensagem do número confirma, por isso o corpo pede que quem não
  fez o cadastro **não** responda, e o modelo não tem botão "Não sou eu".
- Ligar só depois de aprovado: o flow vai no `NotificationTemplate` do evento (Admin) ou em
  `MANYCHAT_FLOW_MAP["phone_confirmation_requested"]`. Até lá o pedido fica registrado como
  `awaiting_template` e nada sai (falha fechada, como a `concierge_resposta_pronta`).
- Dentro da janela de 24h, sem modelo, o texto livre é o de `notification_copy.CUSTOMER_COPY`
  (sem botão: pede que a pessoa responda `Sim, é meu`).

### `pontos_fidelidade` — evento `loyalty_earned` 🆕
- Corpo: `Parabéns, {{1}}! 💛✨ Você ganhou pontos de fidelidade com o pedido {{2}}. Obrigada por nos prestigiar!`
  ⚠️ **Corpo aprovado pelo dono em 02/10/2026** (o de 25/09 terminava em variável). O de 25/09 fica só como histórico.
- Vars: `{{1}}`=`Ana` (`customer_name`) · `{{2}}`=`A47` (`order_ref_short`)
- Botão URL: `Ver saldo` → `/conta` (link **fixo**, sem variável)

> ⚠️ **Nada emite este evento hoje.** `loyalty_earned` só existe no `seed` e num teste; o
> `handlers/loyalty.py` não manda notificação nenhuma. Ver "Templates catalogados que ainda
> não disparam".

### `produto_chegou` — evento `stock_arrived`
- Corpo: `Oi, {{1}}! Você pediu para avisar: {{2}} já está disponível.`
  ⚠️ **Corpo aprovado pelo dono em 02/10/2026** (a Meta reclassificou o de 25/09 como Marketing; nasce `produto_chegou_v2`, Utility, mesmo botão `Garantir já`). O de 25/09 fica só como histórico.
- Vars: `{{1}}`=`Ana` (`customer_name`) · `{{2}}`=`Croissant` (`product_name`)
- Botão URL: `Garantir já` → `https://www.nelsonboulangerie.com.br/produto/{{1}}` (`product_sku`)

> ⚠️ **O prazo da reserva não viaja neste template.** O `stock_arrived` sai por dois
> caminhos — com reserva materializada e prazo (`handlers/_stock_receivers.py`) e pelo "Me
> avise" puro (`storefront/services/stock_alerts.py`), onde os dois vêm vazios. Um corpo que
> prometesse prazo ficaria falso no segundo caminho, e `whatsapp_flow_ns` é um por evento
> (regra 8). O prazo continua saindo por SMS e e-mail.
>
> ⚠️ **Categoria é o risco real deste.** Aviso de disponibilidade costuma ser lido como
> Marketing pela Meta. Submeta como Utility; se reprovar, o corpo não muda — só a categoria.

---

## Conversa aberta: texto livre; fora dela, o modelo

Regra única (29/12/2026), em `notification_manychat.route`: se a pessoa escreveu há menos
de 23h50, o aviso sai por texto livre, que leva tudo, inclusive o que o modelo não leva
(regra 9). Fora da janela, ou sem registro da conversa, sai o modelo aprovado. O link do
botão vai escrito no texto.

Cinco fazem o que o texto não faz e saem sempre pelo modelo: `pedido_pronto_retirada`
(botão `Como chegar`), `confirmar_numero` (botão de resposta), `pagamento_cartao_falhou`
(o texto livre não diz que o cartão falhou), `concierge_resposta_pronta` (só existe fora da
janela) e `anuncio_novidade` (campanha: sai o que foi aprovado).

## Botões: para onde cada um aponta

Destino é **fixo dentro do template aprovado**, então errar custa reaprovação. A restrição
que fecha as opções vem da decisão de segurança (ver "ANTES DE SUBMETER"): **URL não vira
campo personalizado**. Sobram dois formatos:

1. **prefixo fixo + variável segura** — a variável é um identificador curto, nunca uma URL;
2. **URL estática**, sem variável nenhuma.

| Botão | Onde | Destino |
|---|---|---|
| `Acompanhar pedido` · `Ver pedido` · `Ver detalhes` · `Pagar pedido` · `Tentar de novo` · `Confirmar pedido` · `Confirmar recebimento` · `Ver nota fiscal` | a maioria | `…/pedido/{{n}}` + `order_ref` |
| `Garantir já` | `produto_chegou`, `ficou_pronto` | `…/produto/{{n}}` + **`product_sku`** |
| `Pedir de novo` | `fila_vaga_liberada` | `…/conta/pedidos` — **estático** |
| `Ver saldo` | `pontos_fidelidade` | `…/conta` — **estático** |
| `Como chegar` | `pedido_pronto_retirada` | Google Maps da loja — **estático** |
| `Acompanhar entregador` | `pedido_saiu_entrega_rastreio` | base do link da TaOn (`MACHINE_TRACKING_LINK_BASE`) + `courier_tracking_path` |
| `Ver novidade` | `anuncio_novidade` | ⚠️ **ainda não decidido** — ver abaixo |

⚠️ **`product_sku`, não `sku`.** As duas chaves existem no contexto e são o mesmo valor, mas
`sku` está em `_FIELD_DENYLIST` e nunca chega ao ManyChat — `product_sku` existe justamente
para isto ("o sufixo que o template gruda no fim do link do botão", diz o comentário em
`storefront/services/stock_alerts.py`), e está em `_ALERT_FLOW_FIELDS` para os dois eventos.
Ligar o botão ao `sku` produz um botão em branco, em silêncio.

⚠️ **`Pedir de novo` é estático de propósito.** O botão aponta para `…/conta/pedidos`
(`storefront_links.path_order_history`), o mesmo destino do `reorder_url` do contexto, e por
isso não precisa de variável: sem sessão, a loja pede o telefone e devolve a pessoa para lá.

### O que falta decidir: `Ver novidade`

O destino natural é o `action_url` da campanha, que é link pessoal e por isso não viaja. A
sugestão é a **home, estática** — mas o `anuncio_novidade` ficou fora da revisão de voz de
25/09, e o destino de um botão de campanha é decisão de quem cuida do Marketing, não desta
frente. Enquanto não fechar, **este é o único template do pacote que não dá para submeter.**

---

## Templates catalogados que ainda não disparam

Um dos templates novos é de evento que **nenhum código emite hoje**:

| Template | Evento | Estado |
|---|---|---|
| `pontos_fidelidade` | `loyalty_earned` | só existe no `seed` e num teste; `handlers/loyalty.py` não notifica |

Submeter é legítimo — o template fica pronto para quando o código ligar, e a
aprovação leva 24-48h que não se quer pagar depois. Mas é bom saber que **mapear o flow deles
não faz nada** até o evento passar a ser emitido, e que um teste de ponta a ponta neles vai
dar silêncio, não falha.

---

## Utility — fornecedor

Audiência diferente: quem recebe é o contato comercial do fornecedor, não um cliente
(`backstage/services/purchase.py::_supplier_dispatch_route`, modelo `SupplierContact`).

### `pedido_compra` — evento `purchase_request`
- Corpo: `Olá! Chegou um pedido de compra da {{1}}, número {{2}}: {{3}}, quantidade {{4}}. Por favor, confirme disponibilidade, prazo e valor final por aqui.`
- Vars: `{{1}}`=`Nelson Boulangerie` (`shop_name`) · `{{2}}`=`PC-260902-9C4A1F` (`purchase_ref`) · `{{3}}`=`Farinha de trigo tipo 1` (`material_name`) · `{{4}}`=`5 sc` (`purchase_qty_display`)
- Sem botão (o fornecedor responde na conversa; não há tela dele).

> ⚠️ **A ref aqui fica INTEIRA, e não é esquecimento.** A regra do código curto é do pedido
> do cliente; esta é a ref da **compra** (`purchase_ref`), e quem lê é o contato comercial do
> fornecedor, que vai procurar esse número no sistema dele. Encurtar deixaria o fornecedor
> com `9C4A1F` e sem botão — este template não tem tela para onde mandar.
>
> ⚠️ **A revisão de voz de 25/09 não passou por aqui.** Ela cobriu as mensagens ao cliente; o
> fornecedor é outra audiência e outro tom. Se a casa quiser revisar este texto também, é
> rodada própria.

---

## Marketing

Categoria e custo diferentes. **Não misture com Utility** — nem "para passar".

### `ficou_pronto` — evento `production_ready`
- Corpo: `Olha só a fornada que acabou de ficar pronta: {{1}}! {{2}}.`
  ("Fornada pronta", e não "{{1}} ficou pronto": o nome do produto pode ser feminino. O nome do modelo era `saiu_do_forno`; nunca foi submetido e mudou com a regra de 16/11/2026.)
- Vars: `{{1}}`=`Croissant` (`product_name`) · `{{2}}`=`No momento temos 12 un. disponíveis` (`availability_note`)
- Botão URL: `Garantir já` → `https://www.nelsonboulangerie.com.br/produto/{{1}}` (`product_sku`)

> ℹ️ A quantidade **sempre existe** quando a fornada fica pronta, então é variável fixa do template,
> sem frase condicional. Com zero disponível o aviso não sai.
>
> ⚠️ **O ponto final é FIXO, fora da variável**, como no `pedido_em_preparo`: o
> `availability_note` entra sem ponto. É o que impede o corpo de terminar em variável.
>
> ℹ️ **Uma redação só, em duas formas.** `availability_note` é o texto sem ponto (para este
> template) e `availability_phrase` é o mesmo texto **com** ponto (para campanha e e-mail,
> onde a frase fecha sozinha). Não são dois textos concorrentes — o segundo é literalmente
> `f"{availability_note(qty)}."` em `shop/services/availability_copy.py`. Use
> `availability_note` aqui; ligar no `availability_phrase` produz dois pontos finais.

### `anuncio_novidade` — evento `announcement_published`
- Corpo: `Oi, {{1}}! Tem novidade na Nelson Boulangerie hoje: {{2}}. Passe na loja ou peça pelo nosso site.`
- Vars: `{{1}}`=`Ana` (`customer_name`) · `{{2}}`=`o pão de campanha voltou às quartas` (`body`)
- Botão URL: `Ver novidade` → **destino a decidir** — sugestão: a home, estática (ver "Botões: para onde cada um aponta")

> ⚠️ **Submeta este por último.** No código, `announcement_published` é só um envelope: o
> corpo inteiro vem pronto do `AnnouncementTemplate` (`"{body}\n\n{cta} {action_url}"`). Um
> template aprovado **não** aceita corpo livre — a Meta precisa ler o que a mensagem diz, e
> um `{{2}}` que é a mensagem toda reprova.
>
> O corpo acima é a adaptação: moldura fixa + uma variável curta. Isso **restringe** o que
> uma campanha pode dizer pelo WhatsApp — o `{{2}}` passa a ser uma frase, não um texto. Se
> a casa quiser campanhas de formato livre no WhatsApp, o caminho é um template por formato,
> e isso é WP próprio.

---

## Não precisam de template

- **`access_link`** — a janela de 24h está aberta **por construção**: a pessoa acabou de
  escrever, e é isso que dispara o fluxo. Não é envio iniciado pela loja, então é mensagem
  livre. Ver o commit `0c29318a9`. **Não crie template para este.**
- **`stock_alert`** e **`purchase_receipt_rejected`** — avisos **internos**, vão para
  `compras`, não para o cliente.
- **OTP** — vai por SMS (Comtele). Ver acima.

---

## Mapa evento interno → template

⚠️ Conferido chave a chave contra `notification_manychat.MESSAGE_TEMPLATES` e
`notification_email.SUBJECT_TEMPLATES` em 02/09/2026, e de novo em 25/09/2026 contra os
eventos realmente emitidos. O mapa antigo trazia **`order_confirmed`, que o código nunca
emitiu** — o evento é `order_accepted`.

**São 28 templates**: 25 Utility de cliente, 1 Utility de fornecedor e 2 Marketing. Quatro
nasceram na revisão de 25/09 (🆕), e dois deles são de eventos que ainda não disparam. O
cabeçalho anterior dizia 25 embora a própria tabela já tivesse 26; depois entraram também
`pedido_nova_data` e `pedido_atualizado`.

| Evento interno | Template Meta | Categoria |
|---|---|---|
| `order_received` | `pedido_recebido` | Utility |
| `order_received_outside_hours` | `pedido_recebido_fora_horario` | Utility 🆕 |
| `order_accepted` (pedido do dia) | `pedido_confirmado` | Utility |
| `order_accepted` na encomenda (`order_accepted_preorder`) | `pedido_encomenda_confirmada` | Utility 🆕 (aprovado 20/10/2026, flow `content20261020201824_274658`) |
| `order_rejected` | `pedido_nao_confirmado` | Utility |
| `order_preparing` | `pedido_em_preparo` | Utility |
| `order_ready_pickup` | `pedido_pronto_retirada` | Utility |
| `order_ready_delivery` | `pedido_pronto_entrega` | Utility |
| `order_dispatched` | `pedido_saiu_entrega` | Utility |
| `order_dispatched` com rastreio (`order_dispatched_courier`) | `pedido_saiu_entrega_rastreio` | Utility 🆕 (falta medir o link da TaOn) |
| `order_delivered` | `pedido_entregue` | Utility |
| `order_cancelled` | `pedido_cancelado` | Utility |
| `fiscal_note_ready` | `nota_fiscal_disponivel` | Utility |
| `preorder_reminder` | `pedido_agendado_lembrete` | Utility |
| `order_rescheduled` | `pedido_nova_data` | Utility |
| `order_updated` | `pedido_atualizado` | Utility |
| `payment_requested` | `pagamento_solicitado` | Utility |
| `payment_requested_card_repayment` (novo pagamento após cartão recusado) | `pagamento_cartao_falhou` | Utility 🆕 (aprovado 07/11/2026, flow `content20261107173252_896774`) |
| `payment_link_sent` | `link_pagamento_enviado` | Utility |
| `payment_confirmed` | `pagamento_confirmado` | Utility |
| `payment_reminder` | `pagamento_lembrete` | Utility |
| `payment_failed` | `pagamento_falhou` | Utility |
| `payment_refunded` | `reembolso_processado` | Utility 🆕 (emitido desde 13/10; corpo novo a submeter) |
| `order_returned` | `pedido_devolvido` | Utility 🆕 (a submeter) |
| `waitlist_available` | `fila_vaga_disponivel_v2` | Utility ✅ (aprovado; o `fila_vaga_disponivel` antigo também, mas diz "saiu") |
| `waitlist_released` | `fila_vaga_liberada` | Utility ✅ (aprovado) |
| `loyalty_earned` | `pontos_fidelidade` | Utility 🆕 (não emitido ainda) |
| `phone_confirmation_requested` | `confirmar_numero` | Utility 🆕 (OC-08; submetido em 24/11/2026, em revisão) |
| `stock_arrived` | `produto_chegou` | Utility |
| `purchase_request` | `pedido_compra` | Utility (fornecedor) |
| `production_ready` | `ficou_pronto` | Marketing |
| `announcement_published` | `anuncio_novidade` | Marketing |
| `access_link` | — (janela aberta, mensagem livre) | — |
| `stock_alert` | — (interno) | — |
| `purchase_receipt_rejected` | — (interno) | — |

---

## Como ligar no código

**Use o Admin, não o `settings.py`.** `NotificationTemplate.whatsapp_flow_ns` tem precedência
sobre `MANYCHAT_FLOW_MAP` (`notification_manychat.send`), e o mapa em `config/settings.py` é
hardcoded — mexer nele custa deploy. O Admin é por evento e vale na hora.

Para cada template aprovado, o ManyChat devolve um **flow namespace** no formato
`contentAAAAMMDDHHMMSS_NNNNNN`. Grave-o em `NotificationTemplate.whatsapp_flow_ns` do evento
correspondente.

**Sem flow mapeado**, o adapter cai em `sendContent` (texto livre) e a Meta só entrega dentro
da janela de 24h — fora dela, `HTTP 400 code 3011`.

ℹ️ Preencher o `whatsapp_flow_ns` do `announcement_published` também destrava a prontidão de
campanha: `delivery_readiness._has_approved_template` considera o WhatsApp pronto justamente
por esse campo estar não-vazio.

### Campos personalizados no ManyChat

As variáveis do template aprovado saem dos **campos personalizados do assinante**, gravados
por `_push_custom_fields` antes do envio. **O campo precisa existir no ManyChat com o mesmo
nome**, senão a variável sai em branco e nada falha.

| `{{n}}` | Campo personalizado | Onde |
|---|---|---|
| Nome do cliente | `customer_name` | os de cliente, **menos** `pedido_confirmado`, `pedido_encomenda_confirmada`, `pedido_em_preparo`, `pedido_pronto_retirada`, `pedido_pronto_entrega` e `pedido_saiu_entrega` (a voz de 24-25/09 tirou o cumprimento desses cinco; a variante da encomenda nasceu sem) |
| Pedido, no corpo | `order_ref_short` | todos os de pedido (o final do ref: `A17`) |
| Ref do pedido | `order_ref` (valor `{ref}~{selo}` desde 25/11/2026, DEV-2026-093) | **todo botão de URL** — nunca no corpo |
| Total | **`order_total_display`** (nome atual no código; conferir no ManyChat) | `pedido_confirmado`, `pedido_encomenda_confirmada`, `link_pagamento_enviado` |
| Prazo do pagamento | `payment_deadline` | `link_pagamento_enviado` |
| URL da cobrança | `checkout_url` | `link_pagamento_enviado` (botão dinâmico) |
| Resto do link do entregador | `courier_tracking_path` (**a criar**) | `pedido_saiu_entrega_rastreio`, primeiro botão |
| Frase que nunca fica vazia | `status_note` | `pedido_em_preparo`, `pedido_cancelado`, `pedido_nao_confirmado`, `pedido_encomenda_confirmada` (a data, sem ponto final; só existe na encomenda) |
| Nome do produto | `product_name` | `produto_chegou`, `ficou_pronto` |
| Frase de disponibilidade | `availability_note` | `ficou_pronto` |
| Nome da loja | `shop_name` | `pedido_compra` |
| Ref da compra | `purchase_ref` | `pedido_compra` |
| Material | `material_name` | `pedido_compra` |
| Quantidade | `purchase_qty_display` | `pedido_compra` |
| Corpo da campanha | `body` | `anuncio_novidade` |

⚠️ **Nunca** mapeie um botão de URL para `tracking_url` ou `payment_url`. O botão leva
`order_ref`; o prefixo já está fixo no template. Ver "ANTES DE SUBMETER".

⚠️ **Crie todos como tipo Texto**, inclusive `total`. O adapter grava por
`setCustomFieldByName` com o valor já formatado (`R$ 38,00`, `5 sc`) — campo criado como
Número recusa a gravação, bloqueia o disparo do flow e aparece no log.

⚠️ **Valor vazio limpa o campo declarado.** O contrato é explícito por evento e o adapter
grava todas as chaves daquele flow, inclusive `""`, antes de dispará-lo. Assim um dado
opcional do envio anterior nunca reaparece. Se qualquer gravação ou limpeza falhar, o
`sendFlow` não acontece; corrija/crie o campo no ManyChat e repita o teste controlado.

> ### 🔤 Rename no código concluído: `total` → `order_total_display`
>
> Decisão do dono em 25/09/2026, montando o primeiro template no painel. `total` é vago
> demais para um espaço de nomes compartilhado — e é pior do que parece: medido no painel,
> **a conta já tem `order_total` e `total_amount`** (ambos Número, pasta Coffee Week), então
> `total` vive entre dois vizinhos parecidos.
>
> O nome que ele sugeriu, `order_total`, está ocupado justamente por um deles. Fica
> **`order_total_display`**: além de livre, diz o que o valor é — a forma **formatada**
> (`R$ 38,00`), não o número. Mesma lógica do `purchase_qty_display`, que já existe.
>
> ✅ **O lado da aplicação foi concluído** em `shop.0079_confirmado_com_todo_carinho`: copy,
> contexto e testes usam `order_total_display`. O adapter grava por
> `setCustomFieldByName`, então o nome do campo no ManyChat e a chave do contexto em
> `derive_context` têm de ser a mesma palavra. O lado ManyChat deve ser conferido no painel;
> se ainda estiver como `total`, a variável sai em branco, **em silêncio**.
>
> ✅ **Não custa reaprovação.** O template compilado referencia o campo pelo **id interno**
> do ManyChat (`{{cuf_15003510}}`), não pelo nome — lido na própria tela de criação.
> Renomear preserva o id, então um template já aprovado continua válido. Mesmo assim,
> confirme nome e id no catálogo real antes de ativar o flow.

### Critério de aceite

Template **aprovado** e **mapeado**. Só depois disso faz sentido inverter a ordem de
preferência de canal para WhatsApp primeiro (decisão de 02/09: WhatsApp primário, SMS
fallback). Inverter antes troca "SMS que chega em 76%" por "WhatsApp que não chega".

## Se algum reprovar
- Veja o motivo no painel (Meta/ManyChat). 90% é **categoria** ou **placeholder no início/fim**.
- Reenvie corrigindo só o apontado — mudar só variável de um corpo já aprovado costuma reaprovar na hora.
- Nunca mova status de pedido para Marketing "pra passar" — passa, mas cobra caro e quebra a janela grátis.

## Referências
- [WHATSAPP-TRANSACTIONAL-CHANNEL-PLAN](../plans/completed/WHATSAPP-TRANSACTIONAL-CHANNEL-PLAN.md)
- Meta: [template fundamentals](https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/overview)
- ManyChat: [usar Message Templates](https://help.manychat.com/hc/en-us/articles/14281326740124-How-to-use-WhatsApp-Messages-Templates-in-Manychat)

### Cancelamento solicitado pelo cliente (revisão de 06/11/2026)

O texto livre passa a dizer "Seu pedido V55 foi cancelado, conforme sua solicitação.".
`{cancellation_reason_suffix}` une o motivo à frase do cancelamento no texto livre;
nos outros motivos, preserva a frase completa de `{status_note}`. O modelo já aprovado
na Meta mantém sua pontuação fixa e recebe "Conforme sua solicitação." em `status_note`,
sem repetir "Cancelamos". A unificação da frase também nesse modelo depende de uma
nova aprovação da Meta; o deploy não altera modelos externos aprovados.
