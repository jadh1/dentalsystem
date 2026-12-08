import type { ApiResponse, PaginatedResponse } from '~~/app/types'

/**
 * Patient CSV import (#819): a thin client over
 * ``POST /api/v1/patients/import.csv``. Parsing, validation and the
 * duplicate check all stay on the server (``csv_import.py``); this only
 * uploads the file and returns the report.
 */

export interface CsvRowError {
  row: number
  message: string
}

export interface CsvRowDuplicate {
  row: number
  patient_id: string | null
  matched_on: 'national_id' | 'email+date_of_birth' | 'same_file' | string
}

export interface PatientImportReport {
  total: number
  valid: number
  created: number
  skipped: number
  errors: CsvRowError[]
  duplicates: CsvRowDuplicate[]
  /**
   * Task 11: present only when the file's headers didn't already match
   * a known column (or ``full_name``) and no ``columnMapping`` was
   * supplied — the raw header row, for the page to render one
   * `USelect` per header and re-call `check()` with a mapping. Optional
   * so Task 9's pre-existing report-shaped test literals keep working
   * untouched.
   */
  detected_headers?: string[] | null
  /**
   * Task 15: populated only by the ``.xlsx`` path (a CSV text cell
   * carries no such ambiguity) — never blocking, never auto-rejected,
   * just visible. Optional for the same reason ``detected_headers`` is.
   */
  phone_format_warnings?: CsvRowError[]
}

/** Source header -> known column name (or ``"full_name"``), server-validated. */
export type PatientCsvColumnMapping = Record<string, string>

export interface PatientImportLogResponse {
  id: string
  clinic_id: string
  source: string
  total_rows: number
  created_count: number
  skipped_count: number
  error_count: number
  performed_by_user_id: string
  created_at: string
}

/** Server caps (``csv_import.MAX_CSV_ROWS`` / ``MAX_CSV_BYTES``). */
export const CSV_IMPORT_MAX_ROWS = 1000
export const CSV_IMPORT_MAX_BYTES = 1024 * 1024

/** The column contract, in template order. ``*`` marks the required two. */
export const CSV_IMPORT_COLUMNS = [
  'first_name',
  'last_name',
  'phone',
  'email',
  'date_of_birth',
  'notes',
  'do_not_contact',
  'national_id',
  'national_id_type',
  'billing_name',
  'billing_tax_id'
] as const

export const CSV_IMPORT_REQUIRED_COLUMNS = ['first_name', 'last_name'] as const

/**
 * A committing run creates one patient per row through the normal
 * create path (events included): about 8 s for 1000 rows on a fast
 * machine, so the default 10 s client timeout is too short. A client
 * that gave up would show an error while the server kept creating
 * patients, and a retry would then duplicate every row the duplicate
 * check cannot match (no national id, no email + date of birth).
 */
const COMMIT_TIMEOUT_MS = 5 * 60 * 1000

/** Header row plus one example row, so the file opens with the right columns. */
export function csvImportTemplate(): string {
  const example = [
    'Ana',
    'García',
    '+34600111222',
    'ana@example.com',
    '1990-05-01',
    '',
    'no',
    '12345678Z',
    'dni',
    '',
    ''
  ]
  return `${CSV_IMPORT_COLUMNS.join(',')}\n${example.join(',')}\n`
}

/**
 * Client-side error-report CSV generation with formula-injection protection.
 * If a message starts with =, +, -, @, or \t (tab), prepend a single apostrophe
 * to defuse formula interpretation in Excel/Google Sheets.
 */
export function errorReportCsv(report: PatientImportReport): string {
  const lines: string[] = ['row,message']

  for (const error of report.errors) {
    let message = error.message

    // Formula-injection protection: prepend apostrophe if starts with formula char
    if (message && /^[=+\-@\t]/.test(message)) {
      message = `'${message}`
    }

    // Escape quotes by doubling them (CSV standard)
    message = message.replace(/"/g, '""')

    // Always quote the message field to protect against commas, newlines, etc.
    const csvLine = `${error.row},"${message}"`
    lines.push(csvLine)
  }

  return lines.join('\n') + '\n'
}

export function usePatientCsvImport() {
  const api = useApi()

  const history = ref<PatientImportLogResponse[]>([])
  const historyPage = ref(1)
  const historyPageSize = ref(20)

  async function upload(
    file: File,
    options: {
      dryRun: boolean
      allowDuplicates?: boolean
      columnMapping?: PatientCsvColumnMapping
    }
  ): Promise<PatientImportReport> {
    const form = new FormData()
    form.append('file', file)
    // Multipart requests can't carry a second JSON body alongside the
    // file, so the mapping rides as a JSON-encoded form field — the
    // server (router.py) decodes and validates it before applying it.
    if (options.columnMapping) {
      form.append('column_mapping', JSON.stringify(options.columnMapping))
    }
    const response = await api.post<ApiResponse<PatientImportReport>>(
      '/api/v1/patients/import.csv',
      form,
      {
        query: {
          dry_run: options.dryRun,
          allow_duplicates: options.allowDuplicates ?? false
        },
        // A whole-file rejection (bad header, encoding, over the caps)
        // answers 422; the page renders it inline instead of a toast.
        errorToast: false,
        timeout: options.dryRun ? undefined : COMMIT_TIMEOUT_MS
      }
    )
    return response.data
  }

  async function fetchHistory(page: number = 1, pageSize: number = 20) {
    const response = await api.get<PaginatedResponse<PatientImportLogResponse>>(
      '/api/v1/patients/import.csv/history',
      {
        query: {
          page,
          page_size: pageSize
        }
      }
    )
    history.value = response.data
    historyPage.value = page
    historyPageSize.value = pageSize
    return { history, total: response.total }
  }

  return {
    /** Validate only: nothing is written. */
    check: (file: File, columnMapping?: PatientCsvColumnMapping) =>
      upload(file, { dryRun: true, columnMapping }),
    /** Create the valid rows; duplicates are skipped unless allowed. */
    commit: (file: File, allowDuplicates: boolean, columnMapping?: PatientCsvColumnMapping) =>
      upload(file, { dryRun: false, allowDuplicates, columnMapping }),
    /** Fetch import history with pagination. */
    fetchHistory,
    history: readonly(history)
  }
}
