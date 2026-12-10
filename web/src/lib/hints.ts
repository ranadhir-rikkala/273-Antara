export const MIN_REASON = 10;

export function lengthHint(text: string, min: number, nudge = "add a few words"): string | null {
  const count = text.trim().length;
  if (count >= min) return null;
  return count ? `${count}/${min} characters — ${nudge}` : `At least ${min} characters`;
}

export function roleChangeGap(add: string[], remove: string[]): string | null {
  return add.length || remove.length ? null : "No role changed yet: tick or untick one above";
}
