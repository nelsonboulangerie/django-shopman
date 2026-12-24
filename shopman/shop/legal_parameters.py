"""Parâmetros do sistema que vêm da LEI — e a data em que alguém conferiu.

## Por que este módulo existe

A legislação brasileira de alimentos muda com frequência. Quando um parâmetro do
sistema copia a lei e ninguém revisita, o sistema passa a **ensinar o gestor a
errar**: ele confia na tela, a tela repete uma norma revogada, e a
responsabilidade de não ter seguido a lei acaba recaindo sobre quem operou de
boa-fé.

Já aconteceu aqui: até 08/09/2026 o código citava a **RDC 26/2015** como norma
vigente de alérgenos. Ela havia sido **revogada** e consolidada na **RDC
727/2022**. O número errado estava em comentário, em docstring e em mensagem de
erro — todos escritos com confiança.

Por isso a regra da casa passa a ser: **parâmetro que vem da lei declara de qual
norma veio e quando foi conferido.** O CI cobra a revisão; não depende de alguém
lembrar.

## Como usar

Ao conferir uma norma — mesmo que nada tenha mudado — atualize `conferido_em` e
`conferido_por`. "Conferi e continua valendo" é informação, e é ela que a
catraca mede.

Ao descobrir que a norma mudou, atualize `norma`, o valor, e **escreva o que
mudou** em `nota`. O histórico importa mais que o valor atual.

⚠️ Isto NÃO é aconselhamento jurídico e não substitui a leitura da norma. É um
lembrete com data, para que ninguém confie num número velho por esquecimento.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from django.utils import timezone

#: Quanto tempo um parâmetro legal pode ficar sem alguém olhar.
#: teto de revisão humana. A catraca é trimestral porque consulta pública,
#: consolidação e norma local podem mudar antes de um aniversário; o worker
#: não repete alerta enquanto o anterior continuar pendente.
JANELA_DE_REVISAO_DIAS = 90

#: Antecedência com que a casa avisa que a conferência vai vencer. A trava do CI
#: só acusa no dia seguinte ao vencimento; sem este aviso, o vermelho da fila é o
#: primeiro a saber (#4491). O alerta ao gestor nasce dentro desta janela.
DIAS_DE_AVISO = 14


@dataclass(frozen=True)
class ParametroLegal:
    """Um número ou regra que a lei define, e o rastro de quem o conferiu."""

    chave: str
    norma: str
    valor: str
    conferido_em: date
    conferido_por: str
    #: Onde LER a norma. É o que transforma "confira" em "clique e leia" para
    #: quem tem a responsabilidade e não mexe em código.
    fonte: str = ""
    #: Identificador persistente do LexML, quando a norma tem um. Serve para
    #: rastrear substituição no futuro — ver a nota sobre automação no topo.
    urn: str = ""
    nota: str = ""

    def vence_em(self) -> date:
        """O último dia da janela: no dia seguinte a conferência está vencida."""
        return self.conferido_em + timedelta(days=JANELA_DE_REVISAO_DIAS)

    def dias_para_vencer(self, hoje: date) -> int:
        """Dias até a conferência vencer. Zero é o último dia; negativo, já passou."""
        return (self.vence_em() - hoje).days

    def vencido_em(self, hoje: date) -> bool:
        return self.dias_para_vencer(hoje) < 0


PARAMETROS: tuple[ParametroLegal, ...] = (
    ParametroLegal(
        chave="alergenos_declaracao_obrigatoria",
        norma="RDC 727/2022 (consolidou a RDC 26/2015, revogada)",
        valor=(
            "17 alimentos/grupos de declaração obrigatória + látex natural "
            "(Anexo III, 18 itens)"
        ),
        conferido_em=date(2026, 12, 8),
        conferido_por="Claude (leu a norma em 08/12/2026; validação do responsável pendente)",
        fonte=(
            "https://anvisalegis.datalegis.net/action/ActionDatalegis.php?"
            "acao=abrirTextoAto&cod_menu=8542&cod_modulo=310&link=S&"
            "numeroAto=00000727&orgao=RDC/DC/ANVISA/MS&seqAto=002&"
            "tipo=RDC&valorAno=2022"
        ),
        urn="urn:lex:br:ministerio.saude;agencia.nacional.vigilancia.sanitaria:resolucao.diretoria.colegiada:2022-07-01;727",
        nota=(
            "Conferido em 08/12/2026 (leitura: docs/reference/normas/rdc-727-2022.md) no "
            "anvisalegis: selo 'Vigente'; Anexo III "
            "com 18 itens (17 alimentos/grupos e o látex natural, item 18); art. "
            "40, V revoga a RDC 26/2015. Até 08/12/2026 o valor dizia '19 "
            "alimentos/grupos', contagem que a norma não tem. O superconjunto da "
            "casa inclui também gergelim e sulfitos, fora do Anexo III. As notas "
            "de alteração do ato não carregaram (#4445). "
            "⚠️ A RDC 26/2015 foi REVOGADA e consolidada na 727/2022 sem mudança "
            "de mérito. O código citava a revogada até 08/09/2026. A lista da casa "
            "é SUPERCONJUNTO da norma: inclui `mostarda` (obrigatória na UE, não no "
            "Brasil) e `pimenta-do-reino` (nenhuma norma lista; a casa usa e já "
            "houve reação). Superconjunto erra para o lado seguro."
        ),
    ),
    ParametroLegal(
        chave="limiar_sem_lactose",
        norma=(
            "RDC 715/2022, art. 8º, VII e Anexo IV (revogou a RDC 135/2017); "
            "RDC 727/2022, art. 18"
        ),
        valor="< 100 mg/100 g para 'zero lactose' / 'sem lactose' / 'não contém lactose'",
        conferido_em=date(2026, 12, 8),
        conferido_por="Claude (leu a norma em 08/12/2026; validação do responsável pendente)",
        fonte=(
            "https://anvisalegis.datalegis.net/action/ActionDatalegis.php?"
            "acao=abrirTextoAto&cod_menu=8542&cod_modulo=310&link=S&"
            "numeroAto=00000715&orgao=RDC/DC/ANVISA/MS&seqAto=002&"
            "tipo=RDC&valorAno=2022"
        ),
        urn="urn:lex:br:ministerio.saude;agencia.nacional.vigilancia.sanitaria:resolucao.diretoria.colegiada:2022-07-01;715",
        nota=(
            "⚠️ Conferido em 08/12/2026 (leitura: docs/reference/normas/rdc-715-2022.md, "
            "docs/reference/normas/rdc-727-2022.md e docs/reference/normas/rdc-135-2017.md): "
            "a RDC 135/2017 está REVOGADA pela RDC "
            "715/2022 (art. 16, IV); o código a citava como vigente até esta "
            "data. Os números se mantiveram: RDC 715, Anexo IV (redação da RDC "
            "818/2023), isento com lactose igual ou menor a 100 mg/100 g ou mL, "
            "baixo teor acima de 100 mg e até 1 g; RDC 727, art. 18, 'CONTÉM "
            "LACTOSE' acima de 100 mg/100 g. ⚠️ DIVERGÊNCIA mantida para o "
            "responsável (#4442): a norma diz 'igual ou menor a 100 mg', o "
            "sistema diz '< 100 mg' (erra para o lado seguro; o valor não mudou). "
            "E a RDC 715 trata de alimentos PARA dietas com restrição de lactose: "
            "se 'sem lactose' em pão comum se enquadra nela é leitura do "
            "responsável. "
            "Entre 100 mg e 1 g/100 g: 'baixo teor de lactose'. Acima de 100 mg: "
            "'contém lactose'. Produto sem ingrediente lácteo está em zero: a "
            "afirmação é sobre COMPOSIÇÃO e é verificável pela ficha."
        ),
    ),
    ParametroLegal(
        chave="declaracao_gluten",
        norma="Lei 10.674/2003",
        valor="'contém glúten' / 'não contém glúten' obrigatório para alimento industrializado",
        conferido_em=date(2026, 12, 8),
        conferido_por="Claude (leu a norma em 08/12/2026; validação do responsável pendente)",
        fonte="https://www.planalto.gov.br/ccivil_03/leis/2003/l10.674.htm",
        urn="urn:lex:br:federal:lei:2003-05-16;10.674",
        nota=(
            "Conferido em 08/12/2026 (leitura: docs/reference/normas/lei-10674-2003.md) no "
            "Planalto: art. 1º sem alteração; arts. 2º "
            "e 3º vetados; art. 4º incluído pela Lei 10.700/2003; nenhuma "
            "revogação anotada. O entendimento da AGU não foi relido nesta "
            "conferência. "
            "A obrigação é dirigida a INDÚSTRIA alimentícia; a AGU firmou que não "
            "se estende a estabelecimento não industrial que vende direto ao "
            "consumidor. A casa não afirma ausência de glúten em produto nenhum: "
            "não há segregação e não se pretende ter (decisão do dono, 08/09/2026). "
            "O que existe é a declaração POSITIVA de que pode conter."
        ),
    ),
    ParametroLegal(
        chave="pode_conter_contaminacao_cruzada",
        norma="RDC 727/2022",
        valor="'Alérgicos: Pode conter …' quando não se pode garantir ausência",
        conferido_em=date(2026, 12, 8),
        conferido_por="Claude (leu a norma em 08/12/2026; validação do responsável pendente)",
        fonte=(
            "https://anvisalegis.datalegis.net/action/ActionDatalegis.php?"
            "acao=abrirTextoAto&cod_menu=8542&cod_modulo=310&link=S&"
            "numeroAto=00000727&orgao=RDC/DC/ANVISA/MS&seqAto=002&"
            "tipo=RDC&valorAno=2022"
        ),
        urn="urn:lex:br:ministerio.saude;agencia.nacional.vigilancia.sanitaria:resolucao.diretoria.colegiada:2022-07-01;727",
        nota=(
            "Conferido em 08/12/2026 (leitura: docs/reference/normas/rdc-727-2022.md) no "
            "anvisalegis: selo 'Vigente'; o art. 14, "
            "§1º segue exigindo o Programa de Controle de Alergênicos, e o "
            "PENDENTE abaixo continua (#4443). O art. 7º, §2º, I afasta as "
            "advertências de alergênicos de alimento preparado ou fracionado e "
            "comercializado no próprio estabelecimento; a casa declara mesmo "
            "assim. "
            "⚠️ PENDENTE: a norma exige que esta declaração se baseie num "
            "**Programa de Controle de Alergênicos**. Não sei se a casa tem o "
            "programa formalizado (perguntado ao dono em 08/09/2026, sem resposta "
            "até aqui). Enquanto não houver, o aviso é honesto mas não está "
            "documentado como a norma pede."
        ),
    ),
    ParametroLegal(
        chave="etiqueta_interna_preparo_armazenado",
        norma="RDC 216/2004, itens 4.8.17, 4.8.18 e 4.9.1",
        valor=(
            "designação + data de preparo + prazo de validade; sob refrigeração a 4 °C ou menos, prazo máximo de 5 dias"
        ),
        conferido_em=date(2026, 12, 8),
        conferido_por="Claude (leu a norma em 08/12/2026; validação do responsável pendente)",
        fonte="https://bvsms.saude.gov.br/bvs/saudelegis/anvisa/2004/res0216_15_09_2004.html",
        urn=(
            "urn:lex:br:ministerio.saude;agencia.nacional.vigilancia.sanitaria:"
            "resolucao.diretoria.colegiada:2004-09-15;216"
        ),
        nota=(
            "Conferido em 08/12/2026 (leitura: docs/reference/normas/rdc-216-2004.md) no "
            "anvisalegis: selo 'Vigente com "
            "Alterações' (a RDC 52/2014 deu nova redação ao âmbito, item 1.2, e "
            "incluiu o art. 7º). Item 4.8.17: até 5 dias a 4 °C ou menos, prazo "
            "menor entre 4 °C e 5 °C; itens 4.8.18 e 4.9.1: designação, data de "
            "preparo e prazo de validade. Bate. O âmbito cita padarias. As notas "
            "de alteração não carregaram (#4445). Levantamento original: Codex, "
            "10/09/2026. "
            "Aplica-se a serviços de alimentação, inclusive padarias. A etiqueta "
            "de operação deste sistema é exclusivamente interna e não substitui "
            "rótulo de venda. Normas estaduais/municipais podem complementar a "
            "RDC; confirmar o enquadramento com a VISA local. Validade deve vir de "
            "ficha/política aprovada: nunca presumir D+1."
        ),
    ),
    ParametroLegal(
        chave="rotulo_embalado_para_venda",
        norma="RDC 727/2022, arts. 2º, 7º–8º e 28–32",
        valor=(
            "rótulo comercial próprio com denominação, ingredientes, conteúdo "
            "líquido, origem, lote, validade e conservação, além das regras "
            "específicas aplicáveis"
        ),
        conferido_em=date(2026, 12, 8),
        conferido_por="Claude (leu a norma em 08/12/2026; validação do responsável pendente)",
        fonte=(
            "https://anvisalegis.datalegis.net/action/ActionDatalegis.php?"
            "acao=abrirTextoAto&cod_menu=8542&cod_modulo=310&link=S&"
            "numeroAto=00000727&orgao=RDC/DC/ANVISA/MS&seqAto=002&"
            "tipo=RDC&valorAno=2022"
        ),
        urn="urn:lex:br:ministerio.saude;agencia.nacional.vigilancia.sanitaria:resolucao.diretoria.colegiada:2022-07-01;727",
        nota=(
            "Conferido em 08/12/2026 (leitura: docs/reference/normas/rdc-727-2022.md) no "
            "anvisalegis: selo 'Vigente'; art. 2º, "
            "alimentos embalados na ausência dos consumidores; art. 7º, I a XIII, "
            "as informações obrigatórias (denominação, ingredientes, conteúdo "
            "líquido, origem, lote, validade, conservação e as demais); art. 8º, "
            "português e tamanho mínimo; art. 28 remete o conteúdo líquido à "
            "Portaria Inmetro 249/2021; arts. 29 a 32, origem, lote, validade e "
            "conservação. Bate. Levantamento original: Codex, 10/09/2026. "
            "Não reutilizar ficha/etiqueta de pesagem interna como rótulo de "
            "venda. Venda remota, entrega, outra loja/filial ou terceiro pedem "
            "enquadramento próprio. Conteúdo líquido é quantidade real com tara "
            "descontada, não o alvo teórico de produção."
        ),
    ),
    ParametroLegal(
        chave="rotulagem_nutricional_proprio_estabelecimento",
        norma="RDC 429/2020, arts. 4º e 18; IN 75/2020, Anexo I",
        valor=(
            "tabela nutricional voluntária e rotulagem frontal opcional somente "
            "nos enquadramentos específicos de preparo/fracionamento e venda no "
            "próprio estabelecimento"
        ),
        conferido_em=date(2026, 12, 8),
        conferido_por="Claude (leu a norma em 08/12/2026; validação do responsável pendente)",
        fonte=(
            "https://anvisalegis.datalegis.net/action/ActionDatalegis.php?"
            "acao=abrirTextoAto&cod_menu=9434&cod_modulo=310&"
            "numeroAto=00000429&orgao=RDC/DC/ANVISA/MS&seqAto=000&"
            "tipo=RDC&valorAno=2020"
        ),
        urn="urn:lex:br:ministerio.saude;agencia.nacional.vigilancia.sanitaria:resolucao.diretoria.colegiada:2020-10-08;429",
        nota=(
            "Conferido em 08/12/2026 (leitura: docs/reference/normas/rdc-429-2020.md "
            "e docs/reference/normas/in-75-2020.md) no anvisalegis: RDC 429, selo "
            "'Vigente com Alterações'; art. 4º, §1º, tabela voluntária para os "
            "alimentos do Anexo I da IN 75/2020 sem enriquecimento, bioativo ou "
            "alegação; art. 18, §3º, III, frontal opcional para alimento "
            "preparado ou fracionado e comercializado no próprio estabelecimento. "
            "IN 75/2020, selo 'Vigente com Alterações'; Anexo I, item 3, alimentos "
            "embalados preparados ou fracionados e comercializados no próprio "
            "estabelecimento, sem nota de alteração. Bate. A minuta de 2025 que "
            "revê o regulamento não se conferiu (#4445). Levantamento original: "
            "Codex, 10/09/2026. "
            "A dispensa não é geral e não elimina os demais campos da RDC "
            "727/2022 nem o dever de informação do CDC. Alegação nutricional, "
            "enriquecimento/restauração ou bioativos podem afastar a faculdade."
        ),
    ),
    ParametroLegal(
        chave="conteudo_liquido_produto_pre_medido",
        norma="Portaria Inmetro 249/2021",
        valor="conteúdo líquido é a quantidade real do produto, excluída a embalagem",
        conferido_em=date(2026, 12, 8),
        conferido_por="Claude (leu a norma em 08/12/2026; validação do responsável pendente)",
        fonte=(
            "https://anmlegis.datalegis.net/action/ActionDatalegis.php?"
            "acao=abrirTextoAto&cod_menu=6783&cod_modulo=405&link=S&"
            "numeroAto=00000249&orgao=INMETRO/ME&seqAto=000&"
            "tipo=POR&valorAno=2021"
        ),
        nota=(
            "Conferido em 08/12/2026 (leitura: docs/reference/normas/portaria-inmetro-249-2021.md) "
            "no anmlegis: anexo, item 1.3, conteúdo "
            "líquido é a quantidade declarada excluindo a embalagem e qualquer "
            "outro objeto acondicionado; em vigor desde 02/08/2021, com "
            "retificação de 11/04/2023 e sem revogação na página. Bate. "
            "Levantamento original: Codex, 10/09/2026. "
            "O alvo arredondado da balança serve à operação e nunca deve ser "
            "apresentado como PESO LÍQUIDO. Um futuro rótulo comercial precisa "
            "receber medição real com tara descontada."
        ),
    ),
    ParametroLegal(
        chave="tabela_cest",
        norma="Convênio ICMS 142/2018, Anexos II a XXVI",
        valor="CEST de cada mercadoria, com o NCM e a descrição que ele alcança",
        conferido_em=date(2026, 12, 24),
        conferido_por="Claude (leu a norma em 24/12/2026; validação do responsável pendente)",
        fonte="https://www.confaz.fazenda.gov.br/legislacao/convenios/2018/CV142_18",
        nota=(
            "Conferido em 24/12/2026 (leitura: docs/reference/normas/convenio-icms-142-2018.md) "
            "no CONFAZ: cláusulas sétima e vigésima, última alteração pelo Conv. ICMS 107/26. "
            "A rotina semanal lê a página e abre PR quando ela muda; esta data é a segunda rede. "
            "Para renovar, confira a última rodada de fiscal-tables-refresh.yml e a norma citada na página."
        ),
    ),
    ParametroLegal(
        chave="tabela_ncm",
        norma="Nomenclatura Comum do Mercosul, Resolução Gecex 272/2021 e alterações",
        valor="NCM de 8 dígitos em vigor, com a descrição oficial",
        conferido_em=date(2026, 12, 24),
        conferido_por="Claude (leu a norma em 24/12/2026; validação do responsável pendente)",
        fonte="https://portalunico.siscomex.gov.br/classif/api/publico/nomenclatura/download/json",
        nota=(
            "Conferido em 24/12/2026 (leitura: docs/reference/normas/ncm-resolucao-gecex-272-2021.md) "
            "na nomenclatura publicada pelo Portal Único Siscomex, ato Resolução Gecex 948/2026. "
            "A rotina semanal a lê e abre PR quando ela muda; esta data é a segunda rede. "
            "Para renovar, confira a última rodada de fiscal-tables-refresh.yml e o ato citado na fonte."
        ),
    ),
)


def vencidos(hoje: date | None = None) -> list[ParametroLegal]:
    """Os parâmetros que ninguém confere há mais de uma janela trimestral."""
    hoje = hoje or timezone.localdate()
    return [p for p in PARAMETROS if p.vencido_em(hoje)]


def a_vencer(
    hoje: date | None = None, dias: int = DIAS_DE_AVISO
) -> list[ParametroLegal]:
    """Os parâmetros que vencem dentro da antecedência de aviso, e ainda não venceram."""
    hoje = hoje or timezone.localdate()
    return [p for p in PARAMETROS if 0 <= p.dias_para_vencer(hoje) <= dias]
