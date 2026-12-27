const numbers = new Intl.NumberFormat("en-US");

export const formatCount = (n: number) => numbers.format(n);

/** USD with two significant digits below one cent ($0.0012), else cents ($1.25). */
export function formatCost(cost: number): string {
  if (cost === 0) return "$0";
  if (cost < 0.01) return `$${cost.toPrecision(2)}`;
  return `$${cost.toFixed(2)}`;
}
