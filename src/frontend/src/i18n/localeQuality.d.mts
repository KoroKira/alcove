export const LOCALE_CODES: string[];
export const IDENTICAL_TO_EN_ALLOWLIST: Record<string, string[] | '*'>;
export const SENTENCE_MERGE_ALLOWLIST: Set<string>;
export const TYPE_LABELS: Record<string, Record<string, string>>;
export type LocaleTree = { [key: string]: string | LocaleTree };
export function flatten(tree: LocaleTree, prefix?: string, out?: Record<string, string>): Record<string, string>;
export interface LocaleQualityIssue {
  locale: string;
  key: string;
  rule: string;
  detail: string;
}
export function checkLocales(
  flatByLocale: Record<string, Record<string, string>>,
): LocaleQualityIssue[];
