// O texto da casa que quebra em vez de se cortar, UM para a suíte ("cópia não se corta").
// Vários slots do Nuxt UI nascem com `truncate` (rótulo de botão, item de menu, título
// da barra do topo), que são três propriedades: `overflow: hidden`, `text-overflow:
// ellipsis` e `white-space: nowrap`. Para desfazer o corte, as três são declaradas aqui,
// uma por uma. O Tailwind emite o `truncate` ANTES das utilidades de uma propriedade só,
// então estas vencem na cascata mesmo com o `truncate` ainda na lista de classes.
//
// Não dependa do merge para tirar o `truncate`: até o tailwind-merge 3.7.1 o `text-clip`
// o removia; da 3.7.3 em diante ele fica, e só a cascata decide (#5119). A trava é
// `tests/wrapText.test.ts`, que compila as classes com o Tailwind de verdade.
export const WRAP_TEXT = "overflow-visible text-clip whitespace-normal";
