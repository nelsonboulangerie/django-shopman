## Pronto é

- A ficha DEV-2026-303 declara o limite que sobra: a função importada de pacote externo e a que
  retorna uma Promise sem `async`/`await` (`refresh: () => $fetch(...)`) ficam fora da varredura e
  a revisão humana cobre.
