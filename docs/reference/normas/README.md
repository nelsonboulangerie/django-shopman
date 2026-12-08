# Leituras de norma

Cada parâmetro de `shopman/shop/legal_parameters.py` que copia a lei aponta, na nota, para o arquivo daqui que
guarda a leitura: a página oficial, quando foi lida, o selo de situação e o trecho literal que sustenta o valor do
sistema. Texto de lei e de resolução é domínio público (Lei 9.610/1998, art. 8º, IV) e se cita inteiro.

É o que torna a conferência verificável sem rede: o teste da catraca cobra que a data da leitura gravada seja a do
`conferido_em` do parâmetro.

Formato de cada arquivo (as linhas `URL:`, `Lido em:` e `Situação:` são lidas por teste):

```
# <norma>
- URL: <página oficial lida>
- Lido em: AAAA-MM-DD HH:MM (horário de Brasília)
- Situação: <o selo da página>
- Leitor: <quem leu>

## Trechos
> "<texto literal>"
```

Ler de novo é reescrever o arquivo com a data nova, não acrescentar embaixo: o histórico mora no git.
Isto NÃO é aconselhamento jurídico; é o registro do que se leu e quando.
