# Revisão do PR de dado do CEST

O PR que só atualiza a tabela do CEST não cita frente (`so_dado_do_cest`, em `scripts/check_commitments.py`). O revisor
recebe este arquivo no lugar da ficha:

```
python3 scripts/revisor.py rodar --pr <N> --spec docs/reference/revisao-do-dado-do-cest.md
```

## O que o PR faz

Abre-o `scripts/conferir_cest.py`, numa máquina no Brasil, depois de comparar o pacote com a página do CONFAZ. Ele troca só
`cest.tsv` e `sources.json` de `packages/fiscalman/shopman/fiscalman/data/`, ou só a data da conferência no segundo.

## O que se confere

- O diff da tabela é o que o corpo do PR lista: códigos novos, retirados e mudados, sem nenhum a mais nem a menos.
- Nenhuma linha parece erro de leitura: descrição cortada, NCM vazio onde havia, vigência que termina antes de começar,
  anexo inteiro que some.
- Em `sources.json` só a entrada `cest` muda. O ato e as datas batem com o que o corpo diz.
- Código retirado ou mudado que esteja em produto da casa aparece no corpo ou no veredito como aviso, não como defeito.

O digest, o número de linhas, os 25 anexos e as datas quem confere é `test_official_data.py`, na CI.

## Constituição

K2 (nada se perde): a mudança da lei chega como diferença revisada, com o ato, o dia e o que mudou.
