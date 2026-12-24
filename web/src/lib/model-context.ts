import type { ModelCard } from "./types";

export const DEFAULT_CONTEXT_TOKENS = 524288;

export function workingContextTokens(
  model: ModelCard | undefined,
  measuredMax?: number,
  platformDefault = DEFAULT_CONTEXT_TOKENS,
): number {
  if (!model || model.context?.max === 0) return 0;
  const limits = [model.context?.default, model.context?.max, model.n_ctx, measuredMax]
    .filter((limit): limit is number => typeof limit === "number" && limit > 0);
  return Math.min(platformDefault, ...limits);
}
