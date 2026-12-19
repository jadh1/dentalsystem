import { describe, expect, it } from 'vitest'
import { existsSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import {
  JOURNAL_EVENT_TYPES,
  eventLabelKey,
  humanizeEventCode,
  resolveEventLabel
} from '#module-layers/activity_journal/frontend/composables/useActivityJournal'

// Same dual-path pattern as tests/i18n/locale-parity.test.ts: in Docker
// the module layers are mounted at /module_layers, locally they live at
// ../../backend/app/modules relative to this file.
const LOCALES_DIR = existsSync('/module_layers')
  ? '/module_layers/activity_journal/frontend/i18n/locales'
  : resolve(__dirname, '../../../backend/app/modules/activity_journal/frontend/i18n/locales')

function loadEvents(locale: string): Record<string, string> {
  const tree = JSON.parse(readFileSync(resolve(LOCALES_DIR, `${locale}.json`), 'utf-8'))
  return tree.journal.events
}

/** Minimal `t`/`te` pair backed by a real locale file's `journal.events` tree. */
function i18nFor(locale: string) {
  const events = loadEvents(locale)
  const prefix = 'journal.events.'
  return {
    t: (key: string) => (key.startsWith(prefix) ? events[key.slice(prefix.length)] ?? key : key),
    te: (key: string) => key.startsWith(prefix) && key.slice(prefix.length) in events
  }
}

describe('eventLabelKey', () => {
  it('replaces every dot, not just the first (regression: single-dot replace)', () => {
    // odontogram.treatment.performed has two dots — a non-global
    // replace would leave one behind and the key would never match.
    expect(eventLabelKey('odontogram.treatment.performed'))
      .toBe('journal.events.odontogram_treatment_performed')
  })

  it('normalizes a single-dot code', () => {
    expect(eventLabelKey('appointment.scheduled')).toBe('journal.events.appointment_scheduled')
  })
})

describe('humanizeEventCode (unknown-code fallback)', () => {
  it('produces a readable label, not the raw machine code', () => {
    const result = humanizeEventCode('some_future_module.new_event_type')
    expect(result).not.toBe('some_future_module.new_event_type')
    expect(result).not.toContain('.')
    expect(result).not.toContain('_')
    expect(result).toBe('Some future module new event type')
  })

  it('handles the two-dot shape too', () => {
    expect(humanizeEventCode('a.b.c')).toBe('A b c')
  })
})

describe('resolveEventLabel', () => {
  it('returns the translation when the key exists', () => {
    const label = resolveEventLabel('appointment.scheduled', key => `t:${key}`, () => true)
    expect(label).toBe('t:journal.events.appointment_scheduled')
  })

  it('falls back to a humanized label when the key does not exist — never the raw code, never the key string', () => {
    const label = resolveEventLabel('totally.unknown.event', key => key, () => false)
    expect(label).not.toBe('totally.unknown.event')
    expect(label).not.toBe('journal.events.totally_unknown_event')
    expect(label).toBe('Totally unknown event')
  })

  it('locale switching: the same code resolves to a different string per locale', () => {
    const en = i18nFor('en')
    const es = i18nFor('es')
    const enLabel = resolveEventLabel('appointment.scheduled', en.t, en.te)
    const esLabel = resolveEventLabel('appointment.scheduled', es.t, es.te)
    expect(enLabel).toBe('Appointment scheduled')
    expect(esLabel).toBe('Cita programada')
    expect(enLabel).not.toBe(esLabel)
  })
})

describe('every subscribed event type', () => {
  // JOURNAL_EVENT_TYPES must match the backend's _SUBSCRIBED list exactly
  // (enforced separately by the backend's
  // test_event_registry_parity.py, which this frontend suite cannot
  // reach into Python to check) — this test only guards the English
  // label side of that contract.
  it('has exactly 33 entries', () => {
    expect(JOURNAL_EVENT_TYPES.length).toBe(33)
  })

  it('every code resolves via a real translation, not the humanized fallback (table + dropdown rendering)', () => {
    // Comparing the resolved label's *text* against humanizeEventCode()
    // is not reliable: a short two-word label like "Appointment
    // scheduled" can coincidentally equal its own humanized form. Assert
    // the translation key actually exists instead — that's what decides
    // which branch resolveEventLabel takes.
    const en = i18nFor('en')
    for (const code of JOURNAL_EVENT_TYPES) {
      expect(en.te(eventLabelKey(code)), `${code} has no English translation key`).toBe(true)
      const label = resolveEventLabel(code, en.t, en.te)
      expect(label, `${code} rendered raw instead of translated`).not.toBe(code)
    }
  })

  // Translation scope policy (corrected 2026-12-19): only en/fr/ar are
  // actively translated for new keys going forward — the other 9 locale
  // files are not required to gain every new event type's label (they
  // keep whatever coverage they already have; `resolveEventLabel`'s
  // humanized fallback covers a locale missing a given key). This check
  // used to require full coverage across all 12 locales for every key —
  // narrowed here to the three actually-maintained locales rather than
  // backfilling the other 9 with placeholder/mechanical translations.
  const activelyTranslatedLocales = ['en', 'fr', 'ar']
  it.each(activelyTranslatedLocales)('every code has a label in %s', (locale) => {
    const i18n = i18nFor(locale)
    for (const code of JOURNAL_EVENT_TYPES) {
      expect(i18n.te(eventLabelKey(code)), `${locale} is missing a label for ${code}`).toBe(true)
    }
  })
})

describe('dropdown option construction (filtering must stay on the raw code)', () => {
  it('value is always the raw backend code; label is the translated one', () => {
    const en = i18nFor('en')
    const options = JOURNAL_EVENT_TYPES.map(v => ({ value: v, label: resolveEventLabel(v, en.t, en.te) }))
    for (const option of options) {
      expect(JOURNAL_EVENT_TYPES).toContain(option.value)
      expect(option.label).not.toBe(option.value)
    }
  })
})
