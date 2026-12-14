// `/support` é o link que a equipe guarda. A Central tem uma página só (`/`); o painel
// abre por `?support=1`.
export default defineEventHandler((event) => {
  return sendRedirect(event, "/?support=1", 302);
});
