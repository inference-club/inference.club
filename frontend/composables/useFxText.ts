// Localized names for everything the effects catalog sends in English: effect
// types, knobs, choices, preset names/descriptions and categories. Each lookup
// uses the i18n key when the locale has it and falls back to the API's text.
import type { EffectParam, EffectType, Preset } from '@/utils/audioEffects'

const keyOf = (s: string) => s.replace(/[^a-zA-Z0-9]/g, '_')

export function useFxText() {
  const { t, te } = useI18n()
  const pick = (key: string, fallback: string) => (te(key) ? t(key) : fallback)
  return {
    fxEffectLabel: (e: EffectType) => pick(`audioFx.effects.${keyOf(e.type)}.label`, e.label),
    fxEffectSummary: (e: EffectType) => pick(`audioFx.effects.${keyOf(e.type)}.summary`, e.summary),
    fxParamLabel: (p: EffectParam) => pick(`audioFx.params.${keyOf(p.key)}`, p.label),
    fxOptionLabel: (o: string) => pick(`audioFx.options.${keyOf(o)}`, o),
    fxPresetName: (p: Preset) => pick(`audioFx.presets.${keyOf(p.slug)}.name`, p.name),
    fxPresetDescription: (p: Preset) => pick(`audioFx.presets.${keyOf(p.slug)}.description`, p.description),
    fxCategory: (key: string, fallback: string) => pick(`audioFx.categories.${keyOf(key)}`, fallback),
    fxGroup: (g: string) => pick(`audioFx.groups.${keyOf(g)}`, g),
  }
}
