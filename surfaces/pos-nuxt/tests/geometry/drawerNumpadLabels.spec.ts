import { expect, test } from "@playwright/test";

// O TECLADO DA CONTAGEM DA GAVETA (Fim do dia, Fechar caixa; DEV-2026-1444). A coluna da
// direita (Anterior, Próxima, Limpar, Observação) é de peças irmãs: nenhum rótulo sai
// da célula (D6: completo, curto escrito à mão ou só o ícone, com o nome no aria e na
// dica) e as quatro têm a mesma altura (D5). A 375 px o "Observação" passava da
// célula. Geometria com o CSS real, nas quatro larguras do PDV.
const WIDTHS = [375, 768, 1024, 1280] as const;

for (const width of WIDTHS) {
  test(`teclado da gaveta: rótulos dentro da célula e alturas iguais a ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/session/closing");
    const numpad = page.locator("[data-drawer-numpad]");
    await expect(numpad).toBeVisible({ timeout: 90_000 });
    await numpad.scrollIntoViewIfNeeded();

    const keys = await numpad.evaluate((root) =>
      // A coluna da direita: a quarta célula de cada linha da grade de 4.
      Array.from(root.querySelectorAll<HTMLElement>(":scope > :nth-child(4n)")).map((cell) => {
        const button = cell.matches("button") ? cell : cell.querySelector<HTMLElement>("button")!;
        const box = cell.getBoundingClientRect();
        // O texto VISÍVEL do botão: cada nó de texto, recortado pelo `overflow` dos
        // invólucros até o botão (o degrau do rótulo que cabe esconde o texto com largura
        // zero). Texto escondido não conta; texto aparado pela metade é corte.
        const clipOf = (node: Node) => {
          let left = -Infinity;
          let right = Infinity;
          for (let el = node.parentElement; el; el = el.parentElement) {
            if (getComputedStyle(el).overflowX !== "visible") {
              const r = el.getBoundingClientRect();
              left = Math.max(left, r.left);
              right = Math.min(right, r.right);
            }
            if (el === button) break;
          }
          return { left, right };
        };
        const walker = document.createTreeWalker(button, NodeFilter.SHOW_TEXT);
        const overflow: string[] = [];
        let shown = "";
        for (let node = walker.nextNode(); node; node = walker.nextNode()) {
          const text = (node.textContent ?? "").trim();
          if (!text) continue;
          const range = document.createRange();
          range.selectNodeContents(node);
          const clip = clipOf(node);
          for (const rect of Array.from(range.getClientRects())) {
            const visible = Math.min(rect.right, clip.right) - Math.max(rect.left, clip.left);
            if (visible <= 1 || rect.height <= 1) continue;
            shown += text;
            const cut = visible < rect.width - 0.5;
            if (cut || rect.left < box.left - 0.5 || rect.right > box.right + 0.5) overflow.push(text);
          }
        }
        return {
          name: button.textContent?.trim() || "",
          shown: shown.trim(),
          height: Math.round(box.height),
          scrollFits: button.scrollWidth <= button.clientWidth + 1,
          overflow,
          ariaLabel: button.getAttribute("aria-label") ?? "",
          title: button.getAttribute("title") ?? "",
        };
      }),
    );

    expect(keys.map((k) => k.name)).toEqual(["Anterior", "Próxima", "Limpar", "Observação"]);
    const spills = keys.filter((k) => k.overflow.length || !k.scrollFits).map((k) => k.name);
    expect(spills, `rótulos que saem da célula a ${width}px`).toEqual([]);
    // Com espaço (a célula de 178 px), o rótulo completo à vista; só no aperto ele cai (D6).
    if (width >= 768) expect(keys.map((k) => k.shown), `rótulos à vista a ${width}px`).toEqual(keys.map((k) => k.name));
    for (const key of keys) {
      // Só o ícone (D6, degrau 3): o nome vai no aria e na dica.
      if (!key.shown) expect([key.ariaLabel, key.title], `${key.name} só com o ícone a ${width}px`).toEqual([key.name, key.name]);
    }
    expect(new Set(keys.map((k) => k.height)).size, `alturas da coluna: ${keys.map((k) => k.height).join(", ")}`).toBe(1);
  });
}
