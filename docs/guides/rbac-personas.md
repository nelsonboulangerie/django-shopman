# RBAC por Persona — Guia Operacional

> Introduzido em WP-GAP-13. Baseado no padrão estabelecido pelo WP-GAP-06 (`shop.manage_rules`).

## Princípio: menor privilégio por default

Nenhum usuário recebe permissões por padrão ao ser criado. O dono atribui deliberadamente cada operador ao grupo correto.

Superuser (`is_superuser=True`) passa em tudo — sem necessidade de grupo.

Regularização financeira manual não faz parte de `shop.manage_orders`. Se
necessária, deve viver em fluxo administrativo/financeiro próprio, com motivo,
evidência e auditoria, sem confirmar pedido automaticamente.

---

## Permissões disponíveis

| Permission | Modelo | Concede acesso a | Surface |
|------------|--------|-----------------|---------|
| `shop.manage_orders` | `Shop` | Confirmar, rejeitar, avançar, cancelar pedidos; adicionar notas internas | Gestor (orders-nuxt, `gestor.`) via `api/v1/backstage/orders/*` |
| `backstage.operate_kds` | `KDSTicket` | Check item, marcar ticket done, ações da Saída | KDS (kds-nuxt, `kds.`) via `api/v1/backstage/kds/*` |
| `cashman.operate_pos` | `cashman.Shift` | Abrir/fechar caixa, sangria, lookup de cliente, validar a venda (**Validar**) | PDV (pos-nuxt, `pos.`) — antesala `/session` + venda |
| `cashman.audit_shift` | `cashman.Shift` | **Ver a apuração**: esperado, contado e diferença dos turnos; faturamento do dia; conferir comprovante | Admin (Turnos de caixa) **e** PDV `/session/report` |
| `cashman.adjust_shift` | `cashman.Shift` | Segunda assinatura das exceções do caixa: sangria, troco atendido, correção da contagem, desconto acima do teto (PIN de gerente) | PDV (diálogo de gerente) |
| `cashman.manage_operators` | `cashman.Shift` | Resetar PIN, provisionar operador, crachá, "Criar ou trocar meu PIN" | Admin (Operadores) |
| `shop.manage_production` | `Shop` | Criar WorkOrders, planejar e avançar produção | Produção (production-nuxt, `prod.`) via `api/v1/backstage/production/*` |
| `backstage.perform_closing` | `DayClosing` | Executar fechamento do dia, registrar perdas, mover sobras p/ "Ontem" | PDV `/session/closing` (antesala) via `api/v1/backstage/closing/` |
| `shop.manage_catalog` | `Shop` | Criar/editar Product, Listing, Collection | Admin |
| `shop.manage_customers` | `Shop` | Criar/editar Customer, grupos, loyalty | Admin |
| `shop.manage_rules` | `RuleConfig` | Criar/editar regras de pricing e validação | Admin |
| `backstage.view_production_reports` | `DayClosing` | Relatórios de produção | Produção `/reports` via `api/v1/backstage/production/reports|management|weighing/blind-map/` |
| `backstage.refund_single_order` | `DayClosing` | **Estornar UM pedido**: a exceção financeira do Gerente. Vê o valor pago naquela cobrança e o que volta dela, e mais nada | Gestor (orders-nuxt), no detalhe do pedido, via `api/v1/backstage/orders/<ref>/refund/` |

---

## Grupos padrão

Declarados na seção `rbac_personas` do descritor da Instância (`config/instances/nelson.json`
na Nelson) e aplicados por `python manage.py setup_groups`, que lê o descritor apontado por
`SHOPMAN_INSTANCE_DESCRIPTOR`. Não há segunda lista em código. Nenhum usuário é atribuído
por default.

| Grupo | Permissões de AÇÃO | Persona típica |
|-------|-----------|----------------|
| **Caixa** | `cashman.operate_pos`, `shop.manage_orders` | Atendente de balcão / PDV |
| **Produção** | `backstage.operate_production`, `shop.manage_production` | Quem faz os pães: lote, ficha, estoque |
| **Cozinha** | `backstage.operate_kds` | Quem prepara na hora: KDS (lanches, cafés) |
| **Gerente** | `shop.manage_orders`, `shop.manage_catalog`, `shop.manage_customers`, `shop.manage_campaigns`, `craftsman.change_recipe`, `cashman.operate_pos`, `cashman.adjust_shift`, `cashman.manage_operators`, `backstage.perform_closing`, `backstage.void_production`, `backstage.refund_single_order` (a exceção, abaixo) | Gerente de turno |
| **Admin de Catálogo** | `manage_catalog`, `manage_rules` | Responsável por produtos e regras |
| **Rules Managers** | `manage_rules` | Segurança (WP-GAP-06, sem membros por default) |
| **Dono** | `cashman.audit_shift`, `payman.refund_paymentintent`, `backstage.view_bi` (o B.I. inteiro, com os de-paras e as regras de alerta), `backstage.void_production`, `backstage.refund_single_order` (o mesmo gesto do Gestor) | Quem vê dinheiro, lê o B.I. e estorna cobrança no Admin. Portão, não persona — some com "Gerente" quando a pessoa faz as duas coisas |

### Ação é uma permissão; ABRIR A TELA é outra

As permissões acima dizem o que a pessoa pode **fazer**. Quem decide se uma tela
do Admin **abre** é o Django: `/admin/offerman/product/` pede
`offerman.view_product`, e mais nada. Por muito tempo nenhum grupo concedia esses
`view_*` — o resultado é que o Admin era, na prática, **só-superusuário**: o menu
oferecia 26 telas à Fran e as 26 respondiam 403, e `manage_rules` não abria nem a
lista de regras que ela governa.

Desde 22/08/2026 o `setup_groups` concede os dois lados juntos, e o menu e os
cards do dashboard perguntam à própria tela antes de oferecê-la
(`shopman/backstage/admin/gates.py`). O que cada persona alcança na retaguarda:

| Grupo | Lê no Admin | Escreve no Admin |
|---|---|---|
| **Caixa** | nada — ela opera no PDV, a retaguarda não é ferramenta dela | — |
| **Produção** | fichas técnicas, ordens, insumos, fornecedores, estoque | — (mexer acontece no app de Produção) |
| **Cozinha** | nada: ela opera no KDS, a retaguarda não é ferramenta dela | nada |
| **Gerente** | catálogo, clientes, produção, estoque, pedidos e a configuração inteira (o B.I. não: é do Dono) | catálogo, clientes, promoções, cupons, textos da interface, terminais |
| **Admin de Catálogo** | catálogo, regras, promoções, cupons | catálogo e regras |
| **Rules Managers** | regras de preço | regras de preço |
| **Dono** | turnos de caixa (apuração), cobranças, comprovantes, o B.I. inteiro | estorno de cobrança (`payman.refund_paymentintent`, com segunda confirmação no diálogo) |

⚠️ **Dinheiro é do Dono, e o Gerente não vê** — nem a apuração do turno, nem as
cobranças (Pix/cartão). É a mesma régua do fechamento cego, explicada abaixo.

### Gerente não tem permissão financeira (dono, 21/11/2026)

A regra, na palavra do dono: *"Isso, gerente basicamente NÃO tem permissões
financeiras. Ponto. O que teremos são exceções, extremamente pontuais, com regra
claríssima, que pode/deve ser testada/confrontada/questionada por guardrails ou algo
que o valha. Simples assim."* E: *"gerente pode ver valores, mas NUNCA somados,
relatórios, etc. ... ver valores específicos de uma transação não é o problema."*

- **O B.I. é só do Dono.** *"BI -> Só dono, só dono tem acesso!!! Gerente NÃO deve ter
  acesso ao BI. Se for ter, um dia, será por exceção explícita, solicitada previamente
  por mim, em pessoa."* Isto revê, para o B.I., a decisão de 13/10/2026 (#1680, "a
  gerente abre toda superfície de operador"): o app do B.I. e as telas de B.I. do Admin
  respondem 403 ao Gerente, e a Central não oferece o tile a ele.
- **O Gerente vê o valor de UMA transação, nunca agregados nem listas de cobranças**:
  nada de total esperado, quebra, soma por forma de pagamento, faturamento, ticket médio.
- **As listas do balcão mostram o valor de cada registro, nunca a conta sobre vários**
  (dono, 21/11/2026): *"Não tem problema ver o valor de um pedido no histórico. O
  problema seria poder ver valores de vários registros agregados, sobretudo de clientes
  diferentes, soma de um período, etc."* O pedido, a encomenda e a conta de UM cliente
  (o que ele gastou, o ticket médio dele, o saldo dele) chegam com valor. Não chegam:
  soma de período ou de lista, a lista de contas na casa ordenada pelo saldo (vai pela
  dívida mais antiga), o filtro por faixa de valor no Admin de pedidos, número do
  faturamento no aviso do B.I. e exportação de pedido, venda ou pagamento com valor.
- **O fechamento do dia e a assinatura do gerente no caixa são operação, não exceção**:
  ele fecha às cegas e assina o valor do gesto que autoriza. O registro do fechamento no
  Admin chega a ele sem o resumo do caixa (o esperado, a quebra e o que entrou por forma de
  pagamento ficam para quem audita).
- **A exceção, a primeira e por enquanto a única: estornar UM pedido**
  (`backstage.refund_single_order`, #2727 item 5). Na palavra do dono: *"gerente pode
  ver valores, mas NUNCA somados, relatórios, etc. ... ver valores específicos de uma
  transação não é o problema."* O Gerente estorna partindo do pedido, no detalhe do
  Gestor ("Estornar", no menu do pedido), e vê o valor pago naquela cobrança, o que já
  voltou dela e o que ainda pode voltar. Escolhe o valor (parcial vale, até o
  disponível; em branco, tudo) e confirma duas vezes, como no diálogo do Admin. O
  dinheiro sai pelo mesmo caminho do estorno do Dono no Admin
  (`payment.refund_intent_at_gateway`). Ele **não** ganha `payman.view_paymentintent`,
  `payman.view_paymenttransaction` nem `payman.refund_paymentintent`: o Admin de
  cobranças lista, busca e filtra, e isso continua 403 para ele. Pedido com mais de uma
  cobrança online com dinheiro não é somado: o gesto recusa e o estorno fica com o Dono.
  O Dono tem a mesma permissão e usa o mesmo gesto, além de tudo o que já tinha.
- **A trava** é `shopman/shop/tests/test_gerente_sem_permissao_financeira.py`. Toda
  permissão financeira do grupo Gerente (payman, cashman, B.I., fechamento) tem de estar
  numa de duas listas fechadas: `EXCEPTIONS` (com a regra e a palavra do dono) ou
  `OPERATION_WITHOUT_AGGREGATE` (com o porquê de não somar, e teste do que é servido a
  ele). Fora delas, reprova. Exceção nova só entra mudando a lista, ou seja, revisada.

---

### O gerente opera, o dono audita

O **Gerente** não tem `cashman.audit_shift`, e isso não é esquecimento.

Ele abre e fecha turno, autoriza sangria com o PIN, resolve exceção — e conta às
cegas, como todo mundo. **Quem sabe o esperado não conta às cegas**: confere um
gabarito, e o fechamento cego perde a única coisa que existe para pegar. O mesmo
vale para o faturamento do dia, que é questão financeira e não operação.

Quem audita **e** opera entra em **Dono** e **Gerente**. Permissões somam, e
separá-las deixa a pergunta "quem vê dinheiro?" com uma resposta só, legível numa
tela do Admin.

O que o balcão **não** perde: a antesala segue mostrando a contagem de vendas do
próprio turno. Contagem é operação; valor é apuração.

No PDV a régua vale para toda projeção (WP-E7, 17/11/2026): `/pos/` não manda o
faturamento do dia a ninguém (só contagens), e a aba Encomendas manda as somas do
período e de cada dia (total e "a receber") só a quem tem `cashman.audit_shift`;
para os outros elas vêm `null`, e a tela diz "A receber em 2 encomendas". O valor
de CADA encomenda segue no cartão: é com ele que o balcão recebe.

## Como adicionar um novo operador

```bash
# 1. Crie o usuário via admin Django
#    Admin → Auth → Users → Adicionar usuário
#    Marque "Staff status" = ✓

# 2. Atribua ao grupo correto
#    Na aba "Groups" do usuário, adicione "Caixa", "Produção", "Cozinha", etc.
#    Quem faz a Produção e o KDS fica nos dois grupos.
```

Ou via shell:

```python
from django.contrib.auth.models import User, Group

u = User.objects.create_user("novo-operador", password="...", is_staff=True)
g = Group.objects.get(name="Caixa")
u.groups.add(g)
```

---

## Como criar um grupo customizado

```python
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType

# Obter permissões desejadas
ct_shop = ContentType.objects.get(app_label="shop", model="shop")
perm_orders = Permission.objects.get(content_type=ct_shop, codename="manage_orders")
perm_reports = Permission.objects.get(content_type=ct_shop, codename="view_reports")

# Criar grupo
g, _ = Group.objects.get_or_create(name="Supervisor")
g.permissions.add(perm_orders, perm_reports)
```

---

## Reatribuir grupos (idempotente)

```bash
python manage.py setup_groups
```

O comando recria/atualiza todos os grupos padrão com as permissões corretas. Seguro para
rodar múltiplas vezes — o release job do deploy o chama logo depois do `migrate`.

A **fonte da verdade** dos grupos padrão é o descritor: o comando usa `permissions.set(...)`,
então o que sai de `rbac_personas` sai do banco no deploy seguinte, e as revogações
aparecem no log da forma `Caixa: atualizado (2 permissões); revogadas: shop.manage_catalog`.
Numa Instância que não seja a Nelson, o release aplica só as personas que ela declara.

⚠️ Consequência prática: **permissão marcada à mão** na tela de Grupos do Admin, num
desses grupos, dura até o próximo deploy. Para valer, escreva-a no descritor. Grupo
customizado (criado fora dessa lista, como o "Supervisor" do exemplo acima) o comando
não toca.

### Por que cada persona tem o que tem

JSON não guarda comentário, então o porquê das concessões mora aqui:

- **Caixa** abre a Cozinha (`backstage.operate_kds`): vê o que está saindo e dá o
  Pronto quando o prato passa por ele (decisão do dono, 13/10/2026).
- **Produção e Cozinha são dois grupos** (decisão do dono, 21/12/2026, #5579): a
  Produção faz os pães (lote, ficha, estoque); a Cozinha é o KDS (preparo na hora,
  lanches, cafés). Quem faz os dois fica nos dois. Até 21/12 era um grupo só,
  "Cozinha", com as duas coisas; a migração `shop.0156` pôs quem estava nele também na
  "Produção", sem perder nem ganhar acesso, e o ajuste de quem fica só em um é no Admin.
- **Cozinha** abre o KDS (`backstage.operate_kds`) e mais nada da operação: nem o lote,
  nem o PDV, nem o Admin.
- **Produção** lê no Admin o que fabrica (`view_*` de craftsman, buyman e stockman):
  ficha técnica, ordem, insumo, saldo, lote. Mexer acontece no app de Produção.
  A ficha técnica ela só LÊ, também no app: criar, editar, conferir e publicar ficha
  é da gestão da produção (`craftsman.change_recipe`, Gerente e Dono; decisão do dono,
  05/11/2026). O `shop.manage_production` dela opera lotes e não abre o editor.
- **Gerente** consulta auditoria e faz configuração ou reparo excepcional. Dinheiro
  fica de fora de propósito: `payman` e a apuração do turno são do **Dono** (a régua do
  fechamento cego: ela conta às cegas, quem vê o esperado audita). Lê a trilha das
  unificações de cadastro (`customer_merge`); desfazer é `manage_customers`. Abre toda
  estação de cozinha (13/10/2026), cancela depois de pronto (`cancel_advanced_order`),
  lê os relatórios de produção, corrige QC depois do fechamento e lê o B.I. com o que o
  alimenta. Regra de preço continua atrás de `manage_rules` (WP-GAP-06). Marketing:
  só ver, editar e prévia; efeito externo fica nos grupos de Marketing.
- **Notas fiscais** (`fiscalman.view_fiscaldocument`, Gerente e Dono): só ver. Acham a nota de
  um pedido no Admin pela referência ou pela chave (#3449). Ninguém ganha `add`, `change` ou
  `delete`: quem grava a nota é só a emissão.
- **Tabelas oficiais** (`fiscalman.view_fiscaltableversion`, Gerente e Dono): só ver as versões da
  NCM. Pôr outra versão em uso é do Dono (`fiscalman.reactivate_fiscaltableversion`), com o motivo.
- **Admin de Catálogo**: `manage_catalog`/`manage_rules` dizem o que pode mudar; os
  `view_*` abrem a tela. Sem eles o grupo inteiro respondia 403 na porta.
- **Rules Managers** e **Dono** são portões, não personas, e nascem sem membros:
  `manage_rules` executa expressão; `audit_shift`, `audit_stock` e `payman` são
  dinheiro e auditoria.
- **Marketing (sete grupos)**: personas por capacidade, sem membros; o descritor
  governa concessões, não escolhe pessoas nem fura o controle duplo.
- Apagar (`delete_*`) fica de fora em toda persona: no Admin quase tudo tem estado em
  vez de sumiço (produto sai da vitrine, promoção expira, pedido cancela).

---

## O elenco de dev/staging (idempotente)

```bash
python manage.py setup_operators --yes
```

Cria/atualiza as pessoas que operam a loja, **ligadas a grupos** — e limpa
qualquer permissão avulsa que alguém tenha dado à mão:

| Usuário | Grupo | Entra com |
|---|---|---|
| `admin` | **Dono** (+ superusuário) | senha `admin`; o comando não dá PIN nem crachá a ele (ver abaixo) |
| `joyce` | **Gerente** | só PIN `1234` |
| `fran` | **Caixa** (loja) e **Cozinha** (KDS) | PIN `1234`, crachá emitido |
| `diofer` | **Produção** | PIN `1234`, crachá emitido |
| `ana` | **Cozinha** (KDS) | PIN `1234`, crachá emitido |

**Superusuário e PIN.** O superusuário destrava os apps de operador por PIN e
por crachá como qualquer operador, aparece na tela de bloqueio e assina "Quem
autoriza?" — desde que tenha PIN cadastrado. O destrave é um `login()` real como
a pessoa (a sessão cicla, nada do anterior atravessa), e o PIN é individual, em
HMAC, com limite de tentativas e bloqueio. Três coisas continuam fechadas:

- `setup_operators` **não** dá o PIN de dev (`1234`) nem crachá ao superusuário, e
  também não apaga o que ele já tem: o dono cadastra o próprio PIN e ele sobrevive
  a toda rodada do comando;
- `reset_operator_pin` recusa alvo superusuário (`superuser_target`): gerente não
  reseta o PIN do dono;
- terminal autônomo nunca age como superusuário
  (`station_trust.autonomous_operator_for` / `eligible_station_operators`).

**Como o dono cadastra o próprio PIN.** O app no ar não tem console, então
`set_operator_pin` não serve; o Admin não cria credencial à mão e o "Resetar PIN"
recusa superusuário. A porta é uma ação do topo da lista, que age só sobre quem
clicou:

1. Admin → **Credenciais PIN** → botão **Criar ou trocar meu PIN** (no topo da
   lista, sem marcar linha nenhuma) → confirmar em **Gerar PIN temporário**.
2. Anotar o PIN temporário que aparece na mensagem — ele é mostrado **uma vez só**.
3. Destravar o PDV com esse PIN.
4. A tela de bloqueio pede a troca (`must_change`): escolher o PIN definitivo.

A mesma ação serve a qualquer pessoa que vê essa tela (`cashman.manage_operators`)
e fica no histórico do Admin. Serve também para trocar um PIN esquecido: o
anterior deixa de valer na hora. (`issue_own_temp_pin` em
`shopman/backstage/services/operator.py`.)

**O `1234` do seed saiu do superusuário.** O seed antigo dava `1234` a todo
mundo, o dono incluído, e o #1022 fez esse PIN voltar a abrir o PDV como dono. A
migração `backstage.0073_superusuario_perde_pin_do_seed` apaga PIN e crachá de
toda conta superusuária — nenhum deles pode ter sido escolhido pelo dono, porque
até o #1022 não havia como. Depois do deploy, o dono segue os passos acima.

Serve para **consertar acesso no staging sem rodar o `seed`**, que recriaria
catálogo e milhares de pedidos falsos. Não toca em nenhum dado de negócio.

### O crachá NÃO se testa digitando

O leitor é um teclado: ele "digita" o token depressa e termina com Enter. A tela
só aceita **12 hexadecimais com menos de 120ms entre teclas**. As duas regras
existem para que teclas soltas ao longo do turno não se somem num token falso.

⚠️ **Consequência: não dá para testar digitando nem colando.** Dedo humano não
chega a 120ms por tecla, e colar (`Ctrl+V`) não gera evento de tecla nenhum —
o leitor não vê nada. Quem tentar vai concluir que está quebrado.

### Por que 12 caracteres, e não mais

O comprimento do crachá é o mesmo orçamento que a **largura da barra impressa**, e
quem manda nesse orçamento é a etiqueta.

Com 24 caracteres, o Code 128 só cabia num crachá tamanho cartão (85,6mm) usando
barras de **0,25mm** — o piso do padrão. Numa impressora de 300dpi um ponto mede
0,0847mm, então 0,25mm são **2,95 pontos**: cada barra é arredondada para 3 ou 2
conforme onde cai na grade. O Code 128 é lido pela RAZÃO entre barra e espaço, e
esse arredondamento desregula a razão. O símbolo fica perfeito no arquivo e
ilegível no papel. Foi exatamente o que aconteceu.

Com 12 caracteres a barra sobe para **0,4233mm**, que são 5 pontos exatos a
300dpi e 10 a 600dpi, numa largura de 79,2mm — praticamente a mesma etiqueta de
antes, com barra 70% mais grossa.

⚠️ **"Formato mais simples" não resolveria.** Code 39 é menos denso que Code 128:
o mesmo dado sairia num símbolo ainda mais largo, forçando barra ainda mais fina.
O caminho é encurtar o dado, não trocar a simbologia.

O que se perde: o token cai de 96 para 48 bits. São 281 trilhões de combinações
contra um alvo que só vale dentro da loja, é comparado por digest e morre no
instante em que alguém emite outro. Não há aqui força bruta que justifique gastar
largura de barra.

**Como testar de verdade:** imprima o crachá em *Operadores → Crachá do
operador* e passe no leitor. O token de dev é derivado do username, então é
estável: o crachá impresso ontem continua valendo depois de rodar o comando de
novo.

O comando imprime os tokens na saída, para conferência e para gerar o código de
barras.

### Herança da identidade antiga

O comando **absorve** contas anteriores: `marina` → `joyce`,
`joao` → `diofer` (a `ana` deixou de ser absorvida em 21/12/2026: é a Ana da Cozinha). Todo o histórico (turnos, livro-caixa, movimentos de estoque,
fechamentos) é reatribuído à pessoa nova e a conta antiga é apagada.

Apagar direto jogaria fora o passado; manter as duas deixaria uma conta ativa
sem grupo, que é acesso que ninguém explica. ⚠️ Isso vale para dev/staging: em
produção, identidade que operou o caixa **não** se reescreve — o caminho lá é
desativar a conta, não fundi-la.

O `--yes` é obrigatório porque a senha e o PIN são de desenvolvimento: é uma
frase que alguém digita de propósito, não algo que um job de release dispare
sozinho.

⚠️ **Permissão avulsa é apagada.** O grupo passa a ser a única resposta para
"por que essa pessoa consegue fazer isso?". Antes o `seed` dava sete permissões
copiadas à mão para a gerente, que imitavam o "Gerente" sem serem ele — a tela
de Grupos do Admin mostrava gente sem grupo nenhum operando o sistema inteiro.

---

## Comportamento de enforcement

| Cenário | Resposta |
|---------|----------|
| Não autenticado → URL protegida | Redirect `/admin/login/?next=<url>` |
| Staff sem perm → URL protegida | HTTP 403 "Você não tem permissão para esta ação." |
| Staff com perm → URL protegida | HTTP 200 (acesso concedido) |
| Superuser → qualquer URL | HTTP 200 (acesso total) |

### Admin (Unfold)

Regra geral: **ver** é a permissão do Django (`view_<model>`); **escrever** é a
permissão custom quando existe uma. As exceções, que gateiam até o ver:

- `KDSInstanceAdmin`: visível apenas para usuários com `backstage.operate_kds`
- `DayClosingAdmin`: visível apenas para usuários com `backstage.perform_closing`
- `POSTabAdmin`: visível apenas para usuários com `cashman.operate_pos`
- `ShiftAdmin` (cashman): visível apenas para usuários com `cashman.audit_shift` — **não** `operate_pos`: a tela mostra esperado, contado e diferença, que é o gabarito da contagem cega
- Operadores (`admin_console`): `cashman.manage_operators`
- `RuleConfigAdmin`: editar exige `shop.manage_rules` (WP-GAP-06); abrir a lista exige `shop.view_ruleconfig`

Menu e dashboard não repetem nenhuma dessas regras: perguntam à própria tela
(`admin/gates.py`), e um link só aparece se a porta abriria. O contrato está em
`shopman/backstage/tests/test_admin_reachability.py`, que pede cada link
oferecido e exige 200.

---

## Fora do escopo deste WP

- 2FA / MFA
- Auth provider externo (OAuth, SAML)
- Object-level permissions (django-guardian)
- Multi-tenant (único tenant por instalação)
