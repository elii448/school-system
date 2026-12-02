/**
 * Query-key factory for every resource in the product.
 *
 * Keys are parameterised objects, not bare strings: F19 invalidates a student's
 * enrollments, balance and the enrollment list independently, and F20
 * invalidates the ledger and the balance as distinct siblings.
 */

export type QueryParams = Record<string, string | number | boolean | undefined>;

export const queryKeys = {
  session: () => ["session"] as const,

  users: (params: QueryParams = {}) => ["users", params] as const,
  user: (id: number | string) => ["users", "detail", id] as const,

  schoolYears: (params: QueryParams = {}) => ["school-years", params] as const,
  activeSchoolYear: () => ["school-years", "active"] as const,

  levels: (params: QueryParams = {}) => ["levels", params] as const,
  sections: (params: QueryParams = {}) => ["sections", params] as const,
  subjects: (params: QueryParams = {}) => ["subjects", params] as const,
  teachers: (params: QueryParams = {}) => ["teachers", params] as const,
  feeSchedules: (schoolYearId: number | string, levelId?: number | string) =>
    ["fee-schedules", { schoolYearId, levelId }] as const,

  students: (params: QueryParams = {}) => ["students", params] as const,
  student: (id: number | string) => ["students", "detail", id] as const,

  enrollments: (params: QueryParams = {}) => ["enrollments", params] as const,
  enrollment: (id: number | string) => ["enrollments", "detail", id] as const,
  suggestedPlacement: (params: QueryParams = {}) =>
    ["enrollments", "suggested-placement", params] as const,

  ledger: (studentId: number | string, params: QueryParams = {}) =>
    ["ledger", { studentId, ...params }] as const,
  balance: (studentId: number | string, schoolYearId?: number | string) =>
    ["balance", { studentId, schoolYearId }] as const,

  reports: {
    enrollmentSummary: (params: QueryParams = {}) => ["reports", "enrollment-summary", params] as const,
    ledgerSummary: (params: QueryParams = {}) => ["reports", "ledger-summary", params] as const,
    adjustments: (params: QueryParams = {}) => ["reports", "adjustments", params] as const,
  },

  grades: (enrollmentId: number | string) => ["grades", { enrollmentId }] as const,
  statusEvents: (params: QueryParams = {}) => ["status-events", params] as const,
  transcript: (studentId: number | string) => ["transcript", studentId] as const,

  systemStatus: () => ["system", "status"] as const,
  backups: (params: QueryParams = {}) => ["system", "backups", params] as const,
} as const;
