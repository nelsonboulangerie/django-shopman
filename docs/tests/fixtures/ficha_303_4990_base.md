- Limite declarado: a varredura vê o nome do estado, não a promessa. Também fica fora a função async
  de pacote externo, a passada por referência (`onSelect: goToReview`), a devolvida por composable
  que não resolve e a que retorna uma Promise sem `async`/`await`
  (`refresh: () => $fetch(...)`). A importação nomeada de um módulo local entra
  (`import { refresh } from "~/..."`).
