import type { ContextUsage } from '../types'

// Standard Codex credit rates, checked 2026-11-16. These ratios estimate input
// cost only; included subscription limits and API-key billing differ.
// https://learn.chatgpt.com/docs/pricing#token-rates
const CACHE_WEIGHTS: Record<string, number> = {
  'gpt-6.1-sol': .05,
  'gpt-6.1-terra': .05,
  'gpt-6-astra': .1,
  'gpt-6-sol': .1,
  'gpt-6-luna': .1,
  'gpt-5.6-sol': .1,
  'gpt-5.6-terra': .1,
  'gpt-5.6-luna': .1,
}

export function codexInputEstimate(usage: ContextUsage | null | undefined, model: string | null | undefined) {
  if (!usage || !Number.isFinite(usage.input_tokens) || usage.input_tokens <= 0) return null
  const input = usage.input_tokens
  const cached = Math.min(input, Math.max(0, usage.cached_input_tokens || 0))
  const uncached = input - cached
  const weight = model && Object.hasOwn(CACHE_WEIGHTS, model) ? CACHE_WEIGHTS[model] : undefined
  return {
    input, cached, uncached,
    cachePercent: cached / input * 100,
    weight,
    equivalent: weight == null ? null : uncached + cached * weight,
  }
}
