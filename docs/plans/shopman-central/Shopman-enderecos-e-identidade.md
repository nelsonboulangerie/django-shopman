# Shopman · Especificação consolidada para implementação

**Nelson Boulangerie · 30 de novembro de 2026**

**Ícones aprovados.** Para o favicon do **B.I.**, aplicar o **SVG aprovado, com quatro barras e linha de tendência**. A arte grande do B.I. conserva as cinco barras atuais.

## 1. Objetivo e ordem de entrega

A equipe deve poder dizer “abre o Shopman” e “na Central, abre Produção”. O operador instala **Nelson · Shopman** uma vez por casa em cada dispositivo. O balcão pode iniciar no PDV, a cozinha no painel da estação e o gerente na Central. A suíte de operação usará **`sistema.boulangerie.com.br`**. A loja do cliente tem domínio próprio.

| Etapa | Entrega |
|---|---|
| Preparar antes do go-live | Integrar as identidades aprovadas. Conferir o registro de apps, os links e as permissões no código atual. Documentar a evolução do ADR-041, o endereço de Configurações e o responsável por cada cadastro. |
| Validar a instalação única | Prototipar Central + PDV sob a mesma origem. Comparar a instalação atual e o protótipo em **Android e iPhone físicos**. Registrar os resultados do ensaio da seção 5. |
| Migrar | Com o protótipo validado, ativar os caminhos dos operadores, o app padrão e o manifesto da suíte. Tratar os atalhos existentes, as vendas offline e as corridas em andamento. |
| Pós-go-live | Entregar Configurações em etapas. A primeira entrega combina atalhos autorizados, preparação deste posto e um piloto com fornecedores e insumos. |

Os ícones e endereços abaixo são decisões de produto. A experiência da instalação única ainda depende de validação nos dispositivos. O detalhamento funcional de Configurações é o plano pós-go-live.

## 2. Endereços, nomes e navegação

Cada caminho relativo da tabela pertence a **`sistema.boulangerie.com.br`**. Conservar as chaves internas do repositório.

| Destino | Caminho | Comportamento |
|---|---|---|
| Shopman | `/` | Abre o app padrão deste dispositivo nesta casa. Se a preferência estiver ausente ou o usuário atual perder a permissão, abre a Central. |
| Central de Apps | `/central` | Sempre abre a grade de apps permitidos. Na fala e no botão de retorno, usar **Central**. |
| PDV | `/pdv` | Caixa e venda de balcão. |
| Cozinha | `/cozinha` | Preparo e saída por estação. Chave técnica `kds`. |
| Gestor de pedidos | `/gestor` | Fila, atendimento e acompanhamento de pedidos. Nome curto **Gestor**. |
| Produção | `/prod` | Planejamento, preparo, lotes e fichas. |
| Compras | `/compras` | Compras, recebimento, insumos e fornecedores. |
| Marketing | `/mkt` | Campanhas e divulgação. |
| B.I. | `/bi` | Indicadores da operação. |
| Configurações | `/config` | Seção da Central com endereço na raiz do sistema. Mostrar cada ação conforme a permissão da pessoa. |
| Rotas | `/rota` | Entrada dedicada do entregador. `/rota/<token>` abre a corrida. Manter manifesto e instalação próprios para **Rotas · Nelson**, com escopo `/rota/`. |

A preferência de abertura pertence à combinação **casa + dispositivo**. O controle de acesso pertence ao **usuário atual** e também deve ser aplicado no servidor. Um link direto autorizado abre o destino solicitado, independentemente do app padrão. Navegar entre apps de operador deve preservar a sessão.

| Outra superfície | Destino | Decisão |
|---|---|---|
| **Loja online** | `www.nelsonboulangerie.com.br` | Mostrar o atalho **Loja online** a todo operador. Na referência consultada, ele exige superusuário. Ao abrir, prevalecem o nome, o selo, o catálogo e a navegação destinados ao público. |
| **Status** | `status.boulangerie.com.br` | Manter a página pública em hospedagem independente. |
| Catálogo do operador | Prévia interna | Mostruário de componentes para desenvolvimento. Fica fora da grade da equipe. |
| RH e Despesas | Expansão futura | Definir suas rotinas, públicos, endereços e identidades quando entrarem no escopo. |

## 3. Identidade visual aprovada

O nome instalado segue **`<nome curto da casa> · Shopman`**. Para a Nelson, **Nelson · Shopman**. O ícone instalado é o **✦**, em creme `#FCF7EE` sobre grafite `#34373B`. Dentro da suíte, a grade de quatro quadrados identifica a **Central de Apps**. Obter o nome curto da casa da configuração.

| Identidade | Símbolo e fundo | Aplicação aprovada |
|---|---|---|
| Shopman | Estrela sólida de quatro pontas · `#34373B` | Ícone de instalação da suíte, inclusive versões Apple e Android com máscara. |
| Central | Quatro quadrados · `#34373B` | Ampliar o espaço interno dos quadrados na miniatura. |
| PDV | Cesta · `#A95032` | Aliviar o traço da miniatura para distinguir trama e alça. |
| Cozinha | Chapéu de cozinheiro · `#2E7168` | Preservar o vão entre a faixa inferior e a borda. |
| Gestor | Quadro de três colunas · `#8B2F4D` | Separar as colunas da moldura e conservar suas três alturas. |
| Produção | Baguete · `#B9781B` | Mostrar os cortes na miniatura. Usar a baguete também como ícone alternativo quando a imagem falhar. |
| Compras | Caixa · `#386F9A` | Distinguir a fita da dobra superior. |
| Marketing | Megafone · `#7D4B88` | Dar espaço à empunhadura. |
| **B.I.** | **Gráfico de barras e linha · `#414F91`** | **Favicon aprovado com quatro barras mais encorpadas. Usar o SVG aprovado em `artes/miniaturas/bi/favicon.svg`. Arte grande com cinco barras.** |
| Configurações | Engrenagem vazada · `#34373B` | Usar `lucide:settings` no menu, herdando a cor do texto. No bloco da Central, usar o mesmo símbolo em creme sobre grafite. Integra a instalação da suíte. |
| Rotas | Trajeto entre dois pontos · `#33383E` | Arte revisada ocupa cerca de 53% × 53% do quadrado de instalação. Na aba, os círculos têm abertura maior. |
| Status | Pulso · `#445766` | Arte revisada ocupa cerca de 56% da largura e 52% da altura. O ícone é fixo. O estado do serviço é informado pela página. |
| Loja online | Selo oficial da Nelson | Usar a identidade pública inclusive no atalho da Central. |

**Arquivos locais para integrar.** Os recursos estão na pasta `artes/`, ao lado deste relatório. Para cada app de operador, `artes/miniaturas/<app>/favicon.svg` é a arte aprovada e `favicon-16.png` é a referência de 16 px. A pasta de Marketing chama-se `marketing` e a rota pública é `/mkt`. Em `artes/central/config/`, `engrenagem.svg` herda a cor do menu e `icone.svg` inclui o fundo. Em `artes/instalacao/`, as pastas `shopman/`, `rotas/` e `status/` contêm os arquivos de cada instalação.

Atualizar a fonte de identidade e o gerador usados pelo repositório, inclusive os favicons derivados, para que a geração seguinte reproduza o desenho aprovado. Conferir a aba em 16 px, a grade da Central, o ícone instalado, o recorte com máscara e o selo da Loja. Na migração para caminhos, cada app deve resolver seus próprios recursos visuais.

## 4. Arquitetura e transição

**Federação por dentro, uma instalação para o operador.** Preservar os projetos Nuxt, builds, BFFs, permissões e a camada comum `operator-kit`. O ADR-041 atual vincula cada superfície ao próprio subdomínio. Documentar a mudança de endereçamento e fazer o roteador encaminhar cada prefixo ao app responsável. A Central lança os demais pela navegação na mesma janela instalada.

A origem compartilhada muda o comportamento de cookies, armazenamento, caches e service workers. Definir quem atende cada caminho e recurso, como a sessão é compartilhada e como ficam isolados os dados de cada app. O manifesto da suíte e o manifesto dedicado de Rotas precisam abrir a experiência certa pelo ícone e por link direto. Revisar também links de avisos, busca e atalhos antigos.

**Continuidade do PDV.** Na mudança de origem, verificar se há vendas offline pendentes nos terminais antigos. Prever como sincronizá-las e conferir seu recebimento antes de desativar o acesso antigo. A navegação à Central e a atualização dos ícones devem preservar a venda em andamento.

**Continuidade de Rotas.** Hoje o entregador acessa a corrida pelo Storefront e confirma um vínculo entre o link e o celular. Publicar primeiro o novo destino no sistema e passar a emitir os novos links nele. Atender no domínio antigo as corridas já emitidas até o encerramento e a expiração dos links. A chave local pertence à origem antiga. Validar a conclusão de uma corrida já confirmada antes de retirar o endereço anterior. Orientar a reinstalação do atalho do entregador no novo domínio. [Regra do vínculo da corrida](https://github.com/nelsonboulangerie/django-shopman/blob/973da26cc/shopman/shop/services/courier_links.py)

**Multitenância.** Nesta etapa, a Nelson usa `sistema.boulangerie.com.br`. O padrão futuro é um subdomínio por casa e os mesmos caminhos de operação. O descritor de instância atual pressupõe uma loja por instância. A escolha da marca e do domínio comercial, eventual migração e suporte a várias casas na mesma instância serão avaliados quando houver plano concreto de licenciamento ou franquia.

## 5. Aceite da instalação e da migração

| Ensaio | Resultado esperado |
|---|---|
| Instalar e abrir pelo ícone em Android e iPhone físicos | O operador vê **Nelson · Shopman** e o ✦. Sem preferência, abre a Central. Após escolher um padrão, a próxima abertura chega ao app escolhido. |
| Abrir `/central`, um link direto e alternar entre apps | A Central abre mesmo em terminal com outro padrão. O link direto chega ao item correto. A navegação autorizada preserva janela e sessão. Registrar o comportamento observado em cada dispositivo. |
| Trocar de operador no mesmo terminal | A grade reflete as permissões da nova pessoa. Se o padrão for inacessível, a raiz abre a Central. Uma ação protegida continua protegida pelo servidor quando acessada diretamente. |
| Abrir uma venda, visitar a Central, voltar e reabrir o PDV sem rede | O carrinho permanece intacto. O fluxo offline suportado continua funcionando, com sincronização sem perda ou duplicação no retorno da conexão. |
| Abrir Loja online, Rotas e Status | Todo operador encontra a Loja pública. Um link antigo de corrida funciona no celular já vinculado e um novo funciona pelo domínio do sistema sem sessão de operador. Status pode ser consultado diretamente durante indisponibilidade da operação. |

Registrar dispositivo, versão do sistema e navegador, resultado e falhas observadas. O ensaio físico é condição para migrar a instalação atual. A documentação dos endereços e a preparação de Configurações fazem parte da etapa anterior ao ensaio.

## 6. Configurações e cadastros após o go-live

A Central ganha uma seção **Configurações** em `/config`. Sua função é ajudar a preparar a casa, manter os cadastros e colocar cada posto em operação. Antes do go-live, mapear o domínio responsável, a tela e o serviço existentes, o escopo de cada valor (casa, pessoa ou dispositivo) e as permissões de consultar, alterar e exportar. Expor no menu apenas destinos funcionais.

| Entrada planejada | Primeira experiência |
|---|---|
| **Minha casa** | O gerente autorizado altera, por exemplo, um horário especial e confere a vigência e o resultado na loja e no atendimento. |
| **Cadastros de base** | Produtos e clientes abrem suas fichas no Gestor. Insumos e fornecedores abrem Compras. Receitas e fichas técnicas abrem Produção. Cada entidade tem uma ficha e um serviço de escrita. |
| **Este dispositivo** | Escolher app inicial, conferir avisos e acessar o vínculo do posto. Impressoras e ajustes operacionais abrem a configuração existente no PDV, com a permissão adequada. |
| **Primeiros passos** | Roteiros retomáveis para preparar a casa e o posto. Inferir a conclusão das etapas pelos dados reais. Identificar o responsável quando uma etapa depender de outro papel. |

**Primeira entrega pós-go-live.** Começar com atalhos autorizados para fichas existentes, preferências do dispositivo e o roteiro de preparação do posto. Pilotar o cadastro de fornecedores e insumos em Compras. Quem procurar farinha por `/config` deve chegar à mesma ficha usada no recebimento e poder voltar ao ponto de partida. O Admin mantém credenciais, infraestrutura, auditoria técnica e intervenções excepcionais.

**Requisitos para os cadastros otimizados**

- **Criar e duplicar.** Buscar primeiro por nome, código, documento ou GTIN, conforme a entidade. Apontar possíveis duplicatas. Ao copiar, mostrar os campos reaproveitados e pedir nova chave. Preservar a individualidade de identificadores, saldos, históricos, consentimentos e credenciais.
- **Importar e exportar.** Usar modelos de arquivo compatíveis por entidade. Permitir mapear colunas e pré-visualizar inclusões, alterações, conflitos e erros por linha. Confirmar a revisão exibida, detectar edição concorrente e permitir reprocessamento sem duplicação. Limitar a exportação aos registros e campos permitidos.
- **Complementar dados.** Aproveitar CEP, GTIN e notas de compra quando pertinentes. Exibir fonte, data, valor atual e sugestão. Permitir aceite campo a campo e preenchimento manual quando o serviço estiver indisponível.
- **Usar IA para reduzir digitação.** Começar por cabeçalhos de planilhas e normalização de descrições ou unidades. Validar chaves e unidades por regras determinísticas. Exigir confirmação de quem pode alterar preço, dado fiscal ou alérgeno. Registrar autoria e origem e limitar os dados enviados a serviços externos.
- **Validar o benefício.** Medir tempo para cadastrar um fornecedor e importar uma lista de insumos, linhas que exigem correção e duplicatas. Expandir para outros cadastros e para o onboarding de novas casas de acordo com o resultado do piloto.

## 7. Referências para o implementador

O inventário foi conferido na revisão `973da26cc`. Confrontar as referências com o código do branch de implementação e reaproveitar os componentes e serviços existentes.

- **Federação e navegação.** [ADR-041](https://github.com/nelsonboulangerie/django-shopman/blob/973da26cc/docs/decisions/adr-041-topologia-das-superficies-apps-federados.md) · [Registro de superfícies](https://github.com/nelsonboulangerie/django-shopman/blob/973da26cc/surfaces/registry.json) · [Grade da Central e permissões](https://github.com/nelsonboulangerie/django-shopman/blob/973da26cc/shopman/backstage/projections/hub.py)
- **Identidade e instalação.** [Identidade dos apps](https://github.com/nelsonboulangerie/django-shopman/blob/973da26cc/surfaces/operator-kit/app-identity.json) · [Gerador de ícones](https://github.com/nelsonboulangerie/django-shopman/blob/973da26cc/surfaces/operator-kit/scripts/generate-pwa-assets.mjs) · [Manifestos de Loja e Rotas](https://github.com/nelsonboulangerie/django-shopman/blob/973da26cc/surfaces/storefront-nuxt/server/utils/pwaManifest.ts) · [Status público](https://github.com/nelsonboulangerie/django-shopman/blob/973da26cc/surfaces/status-nuxt/README.md)
- **Cadastros.** [Catálogo do Gestor](https://github.com/nelsonboulangerie/django-shopman/blob/973da26cc/surfaces/orders-nuxt/app/pages/catalog.vue) · [Base de Compras](https://github.com/nelsonboulangerie/django-shopman/tree/973da26cc/surfaces/purchase-nuxt/app/pages/base) · [Prévia de importação CSV](https://github.com/nelsonboulangerie/django-shopman/blob/973da26cc/surfaces/operator-kit/app/components/OperatorCsvImport.vue) · [Revisão por GTIN](https://github.com/nelsonboulangerie/django-shopman/blob/973da26cc/shopman/backstage/admin/product_enrichment.py)
- **Configuração e escopo da casa.** [Fronteira entre Admin e operador](https://github.com/nelsonboulangerie/django-shopman/blob/973da26cc/docs/reference/admin-surface-boundary.json) · [Descritor de instância](https://github.com/nelsonboulangerie/django-shopman/blob/973da26cc/config/instance_descriptors.py)
