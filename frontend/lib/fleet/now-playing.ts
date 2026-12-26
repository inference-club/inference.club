import { ref } from 'vue'

/** Which screen on the map has the sound. One at a time. */
export const nowPlaying = ref<string | null>(null)
