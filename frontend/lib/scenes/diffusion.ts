// A small, honest model of how a diffusion model makes a picture, shared by
// the scenes that show it. A picture x0 is mixed with fixed random noise ε:
//
//     x_t = sqrt(ᾱ) · x0 + sqrt(1 - ᾱ) · ε
//
// At ᾱ = 0 it is all noise; at ᾱ = 1 it is the picture. A sampler walks ᾱ
// from 0 to 1 in a handful of steps. The real thing predicts the noise with a
// neural network at each step; here the picture is already known, so only the
// walk is shown. Values are 0..1 per colour channel.

import { clamp01, hash } from './stage'

/** How much of the picture has come through at progress p (cosine schedule). */
export const alphaBar = (p: number) => Math.cos(((1 - clamp01(p)) * Math.PI) / 2) ** 2

/** Fixed noise for slot `n`, roughly normal with mean 0 and deviation 1. */
export const epsilon = (n: number) => (hash(n) + hash(n + 0.37) + hash(n + 0.71) + hash(n + 1.13) - 2) * 1.73

/** One channel of the picture at progress p, given its clean value and its noise. */
export const noised = (clean: number, eps: number, p: number) => {
  const a = alphaBar(p)
  return clamp01((Math.sqrt(a) * (clean * 2 - 1) + Math.sqrt(1 - a) * eps * 0.6 + 1) / 2)
}

/** Progress snapped to one of `steps` sampler steps. */
export const stepped = (p: number, steps: number) => Math.min(steps, Math.floor(clamp01(p) * (steps + 1))) / steps

/** Early steps settle coarse shapes first: the size of a block of pixels that share one value. */
export const blockSize = (p: number) => (p < 0.3 ? 6 : p < 0.5 ? 3 : p < 0.7 ? 2 : 1)
