/**
 * Dynamically-rendered logo-horizontal.svg.
 *
 * Unlike the icon/mark variants, the original static asset rendered the
 * brand name as a visible drawn wordmark (two <text> runs, "Dental" /
 * "Pin", in two colors) — not just in the aria-label. That two-tone
 * split was wordplay specific to the old name's two halves and doesn't
 * generalize to an arbitrary configured product name, so the dynamic
 * version renders the whole name as one text run instead. Both the
 * aria-label attribute and the visible text NODE content are escaped —
 * the text node needs it too (a literal `&`/`<`/`>` in an unescaped
 * text node is exactly as capable of breaking the markup as in an
 * attribute).
 */
export default defineEventHandler((event) => {
  const config = useRuntimeConfig(event)
  const productName = String(config.public.productName)
  const label = escapeXmlAttribute(productName)
  const wordmark = escapeXmlAttribute(productName)

  setResponseHeader(event, 'Content-Type', 'image/svg+xml')
  return `<svg xmlns="http://www.w3.org/2000/svg" width="220" height="56" viewBox="0 0 220 56" fill="none" role="img" aria-label="${label}">
  <g transform="translate(4,4)">
    <rect x="0" y="0" width="48" height="48" rx="11" fill="#E0F2FE"/>
    <rect x="0" y="0" width="48" height="48" rx="11" stroke="#0EA5E9" stroke-opacity="0.18" stroke-width="1"/>
    <path d="M24 10
             c -4.5 0 -7.5 2.2 -9 2.2
             c -2.3 0 -4.5 2.2 -4.5 6.7
             c 0 3.8 1.5 6 2.3 9
             c 0.8 3 0.8 6.7 3 8.3
             c 1.5 0.8 2.3 -2.2 3 -5.3
             c 0.8 -2.3 1.5 -3.7 2.3 -3.7
             c 0.7 0 1.4 1.4 2.3 3.7
             c 0.7 3.1 1.5 6.1 3 5.3
             c 2.2 -1.6 2.2 -5.3 3 -8.3
             c 0.7 -3 2.2 -5.2 2.2 -9
             c 0 -4.5 -2.2 -6.7 -4.5 -6.7
             c -1.5 0 -4.5 -2.2 -9 -2.2 Z"
          fill="#FFFFFF"
          stroke="#0EA5E9"
          stroke-width="1.8"
          stroke-linejoin="round"
          stroke-linecap="round"/>
    <circle cx="24" cy="19.5" r="2.6" fill="#0EA5E9"/>
    <circle cx="24" cy="19.5" r="0.9" fill="#FFFFFF"/>
  </g>
  <g transform="translate(66,37)" font-family="Inter, -apple-system, system-ui, 'Segoe UI', Helvetica, Arial" font-size="22" letter-spacing="-0.4">
    <text x="0" y="0" fill="#0F1116" fill-opacity="0.92" font-weight="600">${wordmark}</text>
  </g>
</svg>
`
})
