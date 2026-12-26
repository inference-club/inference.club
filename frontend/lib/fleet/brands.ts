// Who made what runs on a machine: name, maker and logo, matched on the model
// or program name. Logo files live in public/logos (sources in its README), so
// every deployment ships the same set. A logo uploaded for a service in the UI
// always wins over this list.
//
// To add one: drop the file in public/logos and add a line here.

export interface Brand {
  match: RegExp
  title?: string
  maker: string
  logo: string
  /** Drawn in black: flipped to white on dark tiles. */
  mono?: boolean
}

export const BRANDS: Brand[] = [
  { match: /mistral[-_ ]?5[-_ ]?nano/i, title: 'Mistral 5 Nano', maker: 'Mistral AI', logo: 'mistral.svg' },
  { match: /mistral|nemochonk|voxtral|devstral/i, maker: 'Mistral AI', logo: 'mistral.svg' },
  { match: /flux-3-image-klein-fp8|flux3-klein-4090/i, title: 'FLUX 3 Klein', maker: 'Black Forest Labs', logo: 'bfl.svg', mono: true },
  { match: /flux-3-image-klein-nim|flux3-klein-nim/i, title: 'FLUX 3 Klein (NIM)', maker: 'Black Forest Labs', logo: 'bfl.svg', mono: true },
  { match: /flux-?3/i, title: 'FLUX 3 Klein', maker: 'Black Forest Labs', logo: 'bfl.svg', mono: true },
  { match: /flux/i, maker: 'Black Forest Labs', logo: 'bfl.svg', mono: true },
  { match: /ltx-?2\.?5/i, title: 'LTX-2.5', maker: 'Lightricks', logo: 'lightricks.svg', mono: true },
  { match: /ltx-?2/i, title: 'LTX-2', maker: 'Lightricks', logo: 'lightricks.svg', mono: true },
  { match: /ltx/i, maker: 'Lightricks', logo: 'lightricks.svg', mono: true },
  { match: /ace-?step/i, title: 'ACE-Step 1.5', maker: 'ACE Studio + StepFun', logo: 'ace-step.png' },
  { match: /qwen-image/i, title: 'Qwen-Image 2.1', maker: 'Alibaba', logo: 'qwen.svg' },
  { match: /nemotron.*asr|nemotron-asr/i, title: 'Nemotron ASR', maker: 'NVIDIA', logo: 'nvidia.svg' },
  { match: /magpie/i, title: 'Magpie TTS', maker: 'NVIDIA', logo: 'nvidia.svg' },
  { match: /studio-?voice/i, title: 'Studio Voice', maker: 'NVIDIA', logo: 'nvidia.svg' },
  { match: /nemotron|nvidia|rag-(embed|rerank)|embedding-encoder/i, maker: 'NVIDIA', logo: 'nvidia.svg' },
  { match: /trellis/i, title: 'TRELLIS.2', maker: 'Microsoft', logo: 'microsoft.svg' },
  { match: /\bdia\b|^dia-/i, title: 'Dia 1.6B', maker: 'Nari Labs', logo: 'nari-labs.png' },
  { match: /piper/i, title: 'Piper', maker: 'Open Home Foundation', logo: 'ohf-voice.png' },
  { match: /firecrawl/i, title: 'Firecrawl', maker: 'Firecrawl', logo: 'firecrawl.svg' },
  { match: /lm-?studio/i, title: 'LM Studio', maker: 'LM Studio', logo: 'lmstudio.svg', mono: true },
  { match: /milvus/i, title: 'Milvus', maker: 'Zilliz', logo: 'milvus.svg', mono: true },
  { match: /invokeai/i, title: 'InvokeAI', maker: 'Invoke', logo: 'invoke-ai.png' },
  { match: /qwen/i, maker: 'Alibaba', logo: 'qwen.svg' },
  { match: /gpt-oss|whisper/i, maker: 'OpenAI', logo: 'openai.svg', mono: true },
  { match: /deepseek/i, maker: 'DeepSeek', logo: 'deepseek.svg' },
  { match: /gemma/i, maker: 'Google', logo: 'google.svg' },
  { match: /llama|muse/i, maker: 'Meta', logo: 'meta.svg' },
  { match: /kimi/i, maker: 'Moonshot AI', logo: 'moonshot.svg', mono: true },
  { match: /hermes/i, maker: 'Nous Research', logo: 'nousresearch.svg', mono: true },
  { match: /comfy/i, title: 'ComfyUI', maker: 'Comfy Org', logo: 'comfyui.svg' },
  { match: /sglang/i, title: 'SGLang', maker: 'LMSYS', logo: 'sgl-project.png' },
  { match: /ollama/i, title: 'Ollama', maker: 'Ollama', logo: 'ollama.svg', mono: true },
  { match: /vllm/i, title: 'vLLM', maker: 'vLLM project', logo: 'vllm.svg' },
]

export const brandFor = (...names: Array<string | null | undefined>): Brand | null => {
  for (const n of names) {
    const hit = n ? BRANDS.find(b => b.match.test(n)) : undefined
    if (hit) return hit
  }
  return null
}

export const logoSrc = (file: string) => `/logos/${file}`
