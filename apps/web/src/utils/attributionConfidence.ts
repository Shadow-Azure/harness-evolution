const percentage = new Intl.NumberFormat("zh-CN", {
  style: "percent",
  maximumSignificantDigits: 15,
});

/**
 * Format the confidence reported for one case attribution.
 * @param score Stored confidence or null when the report has no score.
 * @returns Percentage or the missing-score label.
 */
export function formatAttributionConfidence(score: number | null): string {
  return score === null ? "未提供" : percentage.format(score);
}
