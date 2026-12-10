const CODE = /(```[\s\S]*?```|`[^`\n]*`)/;
const MARK = /\[(\d{1,3})\](?!\()/g;
const PREFIX = "#cite-";

export function linkCitations(text: string, count: number): string {
  if (!count) return text;
  return text
    .split(CODE)
    .map((part, index) =>
      index % 2 ? part : part.replace(MARK, (whole, digits: string) => {
        const mark = Number(digits);
        return mark >= 1 && mark <= count ? `[\\[${mark}\\]](${PREFIX}${mark})` : whole;
      }),
    )
    .join("");
}

export function citeMark(href: string | undefined): number | null {
  return href?.startsWith(PREFIX) ? Number(href.slice(PREFIX.length)) || null : null;
}
