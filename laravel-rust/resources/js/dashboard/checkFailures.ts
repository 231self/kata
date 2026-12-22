export interface CheckFailure {
  test: string;
  file?: string;
  errorClass?: string;
  summary?: string;
}

function record(value: unknown): Record<string, unknown> | undefined {
  return value && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown>
    : undefined;
}

function scalar(value: unknown): string | undefined {
  const entry = record(value);
  if (!entry) return undefined;
  if (entry.type === "string") {
    if (typeof entry.value === "string") return `"${entry.value}"`;
    if (entry.redacted) return `string(length ${typeof entry.length === "number" ? entry.length : "unknown"})`;
  }
  if (entry.type === "number" && typeof entry.value === "number") return String(entry.value);
  if (entry.type === "boolean" && typeof entry.value === "boolean") return String(entry.value);
  if (entry.type === "null") return "null";
  if (entry.type === "undefined") return "undefined";
  if (entry.type === "missing") return "missing";
  return undefined;
}

function assertionSummary(assertion: unknown): string | undefined {
  const entry = record(assertion);
  if (!entry) return undefined;
  if (entry.kind === "nonconfigurable_property") {
    return typeof entry.property === "string"
      ? `Cannot redefine property: ${entry.property}`
      : "Cannot redefine property";
  }
  if (entry.kind === "value_mismatch") {
    const expected = scalar(entry.expected);
    const received = scalar(entry.received);
    if (expected && received) return `Expected ${expected}, received ${received}`;
  }
  if (entry.kind === "property_mismatch" && Array.isArray(entry.properties)) {
    const first = record(entry.properties[0]);
    if (first && typeof first.property === "string") {
      const expected = scalar(first.expected);
      const received = scalar(first.received);
      if (expected && received) return `${first.property}: expected ${expected}, received ${received}`;
    }
  }
  return undefined;
}

export function checkFailures(diagnostic: unknown): CheckFailure[] {
  const root = record(diagnostic);
  if (!root) return [];
  const reproduction = record(root.reproduction);
  const source = reproduction && Array.isArray(reproduction.failures) && reproduction.failures.length > 0
    ? reproduction.failures
    : root.failures;
  if (!Array.isArray(source)) return [];
  return source.flatMap((item) => {
    const entry = record(item);
    if (!entry) return [];
    const test = typeof entry.test === "string" ? entry.test
      : entry.kind === "unhandled_rejection" ? "Unhandled rejection"
      : entry.kind === "unhandled_error" ? "Unhandled error"
      : entry.kind === "exception" ? "Exception" : undefined;
    if (!test) return [];
    const summary = assertionSummary(entry.assertion) ?? (typeof entry.message === "string" ? entry.message : undefined);
    return [{
      test,
      ...(typeof entry.file === "string" && entry.file ? { file: entry.file } : {}),
      ...(typeof entry.error_class === "string" && entry.error_class ? { errorClass: entry.error_class } : {}),
      ...(summary ? { summary } : {}),
    }];
  }).slice(0, 5);
}

export function toolIssues(diagnostic: unknown): string[] {
  const signals = record(diagnostic)?.signals;
  if (!Array.isArray(signals)) return [];
  return signals.slice(0, 4).flatMap(value => {
    const item = record(value);
    if (!item || typeof item.tool !== "string" || typeof item.code !== "string" || typeof item.kind !== "string") return [];
    const at = record(item.location);
    const path = typeof at?.path === "string"
      ? [at.path, at.line, at.column].filter(part => part != null).join(":") : undefined;
    return [[item.tool, item.code, item.kind.replaceAll("_", " "), path].filter(Boolean).join(" · ")];
  });
}

export function checkFailureLabel(diagnostic: unknown) {
  const failures = checkFailures(diagnostic);
  if (!failures.length) return toolIssues(diagnostic)[0];
  const [first] = failures;
  const label = first.file ? `${first.test} (${first.file})` : first.test;
  return failures.length === 1 ? label : `${label} and ${failures.length - 1} more`;
}
