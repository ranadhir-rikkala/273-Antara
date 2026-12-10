export function failureText(status: number, detail: unknown): string {
  if (typeof detail === "string" && detail.trim()) return detail;
  if (status === 403) return `You don't have permission to do that (${status}).`;
  if (status === 404) return `That item was not found (${status}). It may have been removed.`;
  if (status === 429) return `Too many requests right now (${status})`;
  if (status === 400 || status === 422) return `That request wasn't accepted (${status}). Check it and try again.`;
  if (status >= 500) return `The server had a problem (${status}). Try again.`;
  return `That didn't work (${status}). Try again.`;
}
