export interface CheckFailure {
  test: string;
  file?: string;
}

export function checkFailures(diagnostic: unknown): CheckFailure[] {
  if (!diagnostic || typeof diagnostic !== "object") return [];
  const failures = (diagnostic as { failures?: unknown }).failures;
  if (!Array.isArray(failures)) return [];
  return failures.flatMap((item) => {
    if (!item || typeof item !== "object") return [];
    const { test, file } = item as { test?: unknown; file?: unknown };
    if (typeof test !== "string" || !test) return [];
    return [typeof file === "string" && file ? { test, file } : { test }];
  }).slice(0, 5);
}

export function checkFailureLabel(diagnostic: unknown) {
  const failures = checkFailures(diagnostic);
  if (!failures.length) return undefined;
  const [first] = failures;
  const label = first.file ? `${first.test} (${first.file})` : first.test;
  return failures.length === 1 ? label : `${label} and ${failures.length - 1} more`;
}
