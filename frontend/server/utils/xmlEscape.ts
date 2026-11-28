/**
 * Escape a string for safe interpolation into an XML/SVG attribute value.
 *
 * The branding server routes interpolate an operator-configured env var
 * (productName) into generated SVG markup — a real injection surface, not
 * a cosmetic one. Escaping all five predefined XML entities keeps a
 * hostile value (an embedded `"` or `<`) from breaking out of the
 * attribute it's placed in.
 */
export function escapeXmlAttribute(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&apos;')
}
