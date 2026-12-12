## Pronto é

- O limite que sobra: a função importada de pacote externo e a que retorna uma Promise sem
  `async`/`await` (`refresh: () => $fetch(...)`) ficam fora da varredura e a revisão humana cobre.
