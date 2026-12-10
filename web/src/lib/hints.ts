export const MIN_REASON = 10;

export function lengthHint(text: string, min: number, nudge = "add a few words"): string | null {
  const count = text.trim().length;
  if (count >= min) return null;
  return count ? `${count}/${min} characters — ${nudge}` : `At least ${min} characters`;
}

export function roleChangeGap(add: string[], remove: string[]): string | null {
  return add.length || remove.length ? null : "No role changed yet: tick or untick one above";
}

export function decisionGap(selected: number, note: string, min: number, allWrite: boolean): string | null {
  if (!selected) return "Select the grants to decide on";
  const count = note.trim().length;
  if (count < min) return `Keep needs no reason; Revoke and Change to read need one (${count}/${min} characters)`;
  return allWrite ? null : "Change to read applies only to write access";
}
