# Engenharia Constitucional: quatro ideias testadas, nenhuma construída

> **Estado: medido em 30/12/2026. Nada foi construído.** Compromisso `DEV-2026-2082`, issue #6495, que
> continua aberta. Leia antes de propor de novo qualquer uma destas quatro ideias.

## A pergunta

O dono pediu que nenhum princípio essencial dependa só da memória ou da boa vontade de quem executa, e
que tudo seja julgado por cinco critérios: Simples, Robusto, Elegante, Omotenashi e Kaizen. A pergunta
testada foi menor: **que mudança na revisão ou nas travas pegaria mais defeitos reais do que a casa pega
hoje, sem encher a esteira de alarme falso?**

## O resultado

| Ideia | O que se mediu | Decisão |
|---|---|---|
| 1. Pôr os cinco critérios na ordem do revisor | Mesmo acerto (7 de 20 em cada ordem), mais alarme falso (27 contra 17) | Não construir |
| 2. Pergunta curta de comparação ("o que existe em volta contradiz esta mudança?") | 6 acertos em 10, mas 24 alarmes falsos em 18 respostas | Parar |
| 3. Trava de máquina nova | A melhor pega 2 consertos reais; o corte era 4 | Não construir |
| 4. Fechar duas portas da esteira | Quase sem uso em 22 dias: 1 caso numa, nenhum na outra | Não construir |

## As maiores classes de defeito, de 09 a 30/12

Base: 146 pares de conserto e origem, declarados pelos autores na linha `Origem do defeito:`, entre 815
PRs de código mergeados. A contagem é por par, uma classe para cada.

| O que deu errado | Pares |
|---|---|
| Falha que ninguém vê: só no log, retorno ignorado, sucesso dito sem prova | 21 |
| Consertou num lugar e o irmão ficou | 18 |
| Teste ou aceite fraco, ou que faltava | 18 |
| Suposição errada sobre plataforma, provedor ou equipamento | 12 |
| Aviso que não fecha, ou fecha e reabre errado | 9 |
| Medida que só o navegador mostra (corte, fundo, redesenho) | 9 |
| Sonda do Watchman que mede, para ou espera errado | 6 |
| Teste preso ao relógio real | 5 |
| Contrato entre servidor e tela sem leitor, ou lido pela metade | 5 |
| Poda do cache da CI | 5 |
| Corrida ou efeito em dobro | 4 |

Os outros 34: 10 são continuação, não defeito; 15 estão em classes de 1 a 3 pares; 9 não têm classe comum.

**Para quem escreve ou revisa,** as três primeiras linhas viram perguntas: se isto falhar, quem fica sabendo?
Onde mais esta regra ou frase existe? O teste reprova com o defeito de volta? É sugestão, não regra medida.

## Como cada ideia foi testada

**1. Cinco critérios na ordem.** 14 casos: 10 com defeito conhecido, dois por critério, e 4 legítimos. Duas
ordens, a de hoje e a nova, em 2 rodadas, 56 respostas. A regra de decisão foi escrita antes da primeira
resposta, e os 198 achados foram marcados sem ver de qual ordem vinham. Para construir, a ordem nova
precisava de 4 acertos a mais em 20; não teve nenhum. Outros achados reais: 72 contra 67. Os defeitos
de Simples e Kaizen não foram achados por nenhuma das duas (0 de 8 em cada). Um dos casos dados como
legítimos tinha um defeito real, depois consertado.

**2. Pergunta de comparação.** Treino com 9 dos mesmos casos: 5 defeitos perdidos na prova 1 e os 4
legítimos, em 2 rodadas. O corte era 5 acertos em 10 e no máximo 1 alarme falso por resposta. Passou no
primeiro e caiu no segundo (1,33). A regra proibia ajustar a pergunta até passar.

**3. Trava de máquina.** Cada par recebeu uma classe pelo mecanismo do defeito. Scripts descartáveis rodaram
no commit de origem, onde deviam acusar o trecho consertado, e no `main` de 30/12.

| Verificação | Pegou | Acusa no `main` |
|---|---|---|
| Texto ou código apagado que segue vivo em outro arquivo | 0 de 146 | não se aplica: compara PR |
| `except` que só registra em log | no máximo 2 de 21 | 1.152 |
| Retorno de quem cria aviso ignorado | 2 de 21 | 108 |
| Tipo de aviso que nada fecha | 0 de 9 | 61, com ao menos 4 falsos em 10 lidos |
| Teste que lê o relógio sem congelar | 0 de 5 | 2.381 |
| Campo ou chave do servidor que a tela não lê | 2 de 5, os dois sobra morta | 203 campos e 44 chaves |

São defeitos de sentido: o irmão que ficou diz a mesma coisa com outras palavras. Já cobrem parte disso `test_aviso_se_prova_pelo_banco.py` e `clock-shift-nightly.yml`.

**4. Duas portas.** Contagem nos 1.012 PRs mergeados no período.

- **A lei muda sem leitor.** PR só de docs não pede veredito, nem quando muda a lei. Dos 14 PRs que tocaram
  a lei, um entrou sem veredito (#5884), com texto que o dono leu e autorizou. A isenção também decide a T2
  e a T3, então fechá-la obrigaria toda frase da lei a ter ficha aberta e escopo.
- **A trava se julga.** A fila roda a T4 e a T6 com os scripts do próprio PR. Cinco PRs mexeram na T4, na T6
  ou no `queue-guard.yml`, nenhum na isenção, e os cinco tinham APROVA da árvore que entrou. Ler os scripts
  da base não fecha a porta, porque o PR ainda pode editar o workflow, e uma trava quebrada passaria a
  recusar o próprio conserto. Não achamos forma simples de fechar isso sem mexer na configuração do
  repositório; as alternativas foram pensadas, não testadas.

## O que faria reabrir

| Ideia | Reabrir quando |
|---|---|
| 1. Cinco critérios | As definições forem afinadas com o dono, com casos novos e a regra escrita antes |
| 2. Comparação | Como hipótese nova, com casos novos e controle de mesmo custo: a ordem de hoje duas vezes contra a de hoje mais a comparação |
| 3. Trava de máquina | Uma verificação pegar 4 pares ou mais com poucos falsos. A mais perto é o campo que a tela não lê |
| 4. Portas | Um PR de lei entrar sem a palavra do dono no ledger, ou um PR que mexe na trava entrar sem APROVA |

## O que isto NÃO prova

- **Não prova que os cinco critérios são ruins.** Prova que, com as definições de hoje e postos na ordem do
  revisor, não acharam mais defeitos nesta amostra.
- **A amostra é pequena:** dois casos por critério, lidos duas vezes. 20 chances não são 20 casos.
- **Um modelo só,** o Codex.
- **Leitura sem rodar teste.** Mediu o que o revisor enxerga, não o que a esteira barra com a máquina junto.
- **A comparação não teve controle:** foi treino, em casos já usados.
- **As classes são julgamento de um leitor,** que não abriu todos os diffs. Defeito que ninguém declarou não
  aparece.
- **Outra forma de escrever cada verificação** pode dar outro número. Teste fraco, navegador e plataforma não
  foram testados por script.
- **O status do revisor sai de um login só:** prova que o veredito foi publicado, não quem julgou.

Os casos, as respostas e os scripts não estão no repositório; aqui ficam só os números e a decisão.
