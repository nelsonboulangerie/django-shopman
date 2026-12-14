// Aceite da DEV-2026-1177 (#5014): a prova de navegador de que o axe não acusa a galeria
// do produto é uma trava versionada, rodada pelo job de navegador que a fila já tem para a
// loja compilada (`pwaBrowser` do contrato das superfícies), e não uma rodada avulsa.
import { existsSync, readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

const at = (path: string) => fileURLToPath(new URL(path, import.meta.url))
const SPEC = at('./e2e/productGallery.spec.ts')

describe('trava de navegador do axe na galeria do produto (#5014)', () => {
  it('o spec existe, roda o axe-core nas duas regras e grava o audit.json', () => {
    expect(existsSync(SPEC), 'tests/e2e/productGallery.spec.ts existe').toBe(true)
    const spec = readFileSync(SPEC, 'utf8')
    expect(spec).toContain("'scrollable-region-focusable', 'target-size'")
    expect(spec).toContain('axe-core/axe.min.js')
    expect(spec).toContain("testInfo.outputPath('audit.json')")
    expect(spec).toContain('{ width: 375, height: 812 }')
    expect(spec).toContain('{ width: 1366, height: 768 }')
    // Reprova com violação, com regra sem veredito e com regra que não mediu nada.
    expect(spec).toContain('expect(audit.violations')
    expect(spec).toContain('expect(audit.incomplete')
    expect(spec).toContain('expect(audit.passes.map(entry => entry.rule).sort()).toEqual([...RULES])')
    // A evidência é gravada antes da primeira asserção.
    expect(spec.indexOf('writeFileSync(auditPath')).toBeLessThan(spec.indexOf('expect(geometry.scroll'))
  })

  it('o mock serve o produto com mais de uma foto', () => {
    const mock = readFileSync(at('./e2e/mockBackend.mjs'), 'utf8')
    expect(mock).toContain("const GALLERY_SKU = 'CROISSANT-GALERIA'")
    expect(mock).toMatch(/gallery: \['[^']+', '[^']+'\]/)
  })

  it('a fila roda o spec e guarda o que ele mediu', () => {
    const contract = JSON.parse(readFileSync(at('../../contracts.json'), 'utf8'))
    const pkg = JSON.parse(readFileSync(at('../package.json'), 'utf8'))
    const gate = readFileSync(at('../../../.github/workflows/surfaces-gate.yml'), 'utf8')
    expect(contract.surfaces.storefront.capabilities.pwaBrowser).toBe('test:pwa')
    expect(pkg.scripts['test:pwa']).toContain('tests/e2e/productGallery.spec.ts')
    expect(gate).toContain('name: ${{ matrix.id }}-pwa-browser-evidence')
  })
})
