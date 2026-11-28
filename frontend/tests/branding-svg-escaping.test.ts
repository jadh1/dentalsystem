import { describe, expect, it } from 'vitest'
import { escapeXmlAttribute } from '../server/utils/xmlEscape'

describe('escapeXmlAttribute', () => {
  it('escapes all five predefined XML entities', () => {
    expect(escapeXmlAttribute('&')).toBe('&amp;')
    expect(escapeXmlAttribute('<')).toBe('&lt;')
    expect(escapeXmlAttribute('>')).toBe('&gt;')
    expect(escapeXmlAttribute('"')).toBe('&quot;')
    expect(escapeXmlAttribute('\'')).toBe('&apos;')
  })

  it('neutralizes an attribute-breakout attempt', () => {
    const hostile = 'Acme" onclick="alert(1)'
    const escaped = escapeXmlAttribute(hostile)
    expect(escaped).not.toContain('"')
    // Reassembling the attribute the way the route does must stay well-formed:
    // a literal double-quote would have closed the attribute early.
    const rendered = `<svg role="img" aria-label="${escaped}">`
    // 2 quotes from role="img" + 2 from aria-label="...": the escaped
    // value itself must contribute none of its own.
    expect(rendered.match(/"/g)?.length).toBe(4)
  })

  it('neutralizes a comment-breakout attempt (defense in depth, even though routes drop comments)', () => {
    const hostile = 'Acme--><script>alert(1)</script>'
    const escaped = escapeXmlAttribute(hostile)
    expect(escaped).not.toContain('-->')
  })

  it('passes an ordinary product name through unchanged', () => {
    expect(escapeXmlAttribute('Dentisflow')).toBe('Dentisflow')
  })
})
