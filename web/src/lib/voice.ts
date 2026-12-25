/** Browser side of voice: record the mic as 16 kHz WAV, and get speech for a piece of text. */
import { api } from "./api";
import { micAllowed } from "./privacy";

const RATE = 16_000;

export async function transcribe(wav: Blob, terms: string[] = []): Promise<string> {
  const query = terms.length ? `?${new URLSearchParams({ terms: terms.join(",") })}` : "";
  const { text } = await api<{ text: string }>(`/api/voice/transcribe${query}`, {
    method: "POST", headers: { "Content-Type": "audio/wav" }, body: wav,
  });
  // Whisper marks silence and noise in brackets, e.g. [BLANK_AUDIO].
  return text.replace(/\[[A-Z_ ]+\]/g, "").trim();
}

// Speech is kept in this tab's memory only: made ahead so it plays at once, then dropped.
const MAX_CLIPS = 12;
const clips = new Map<string, Promise<Blob>>();
const wanted = new Set<string>();
let queue: Promise<unknown> = Promise.resolve();
const clip = (text: string) => text.slice(0, 1500);

/** The audio for a piece of text: the ready one if there is one, else made now. */
export function speech(text: string): Promise<Blob> {
  const key = clip(text);
  let made = clips.get(key);
  if (!made) {
    made = fetchSpeech(key);
    clips.set(key, made);
    // A failure is not kept, so pressing Listen tries again.
    made.catch(() => clips.delete(key));
    if (clips.size > MAX_CLIPS) clips.delete(clips.keys().next().value!);
  }
  return made;
}

/** Make audio before it is asked for, one clip at a time. */
export function prepareSpeech(text: string) {
  const key = clip(text);
  wanted.add(key);
  queue = queue.then(() => (wanted.has(key) ? speech(key) : undefined)).catch(() => {});
}

/** Throw prepared audio away, including any still waiting to be made. */
export function forgetSpeech(texts: string[]) {
  for (const key of texts.map(clip)) {
    wanted.delete(key);
    clips.delete(key);
  }
}

async function fetchSpeech(text: string): Promise<Blob> {
  const res = await fetch("/api/voice/speak", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }),
  });
  if (!res.ok) {
    const body = (await res.json().catch(() => null)) as { message?: string } | null;
    throw new Error(body?.message ?? "Voice failed.");
  }
  return res.blob();
}

/** The student turned the microphone off in Settings > Privacy control. */
export class MicrophoneOff extends Error {}

/** Starts recording. `soFar()` is the WAV up to now, `stop()` ends it and returns all of it, `cancel()` releases the mic. */
export async function startRecording() {
  if (!micAllowed()) throw new MicrophoneOff();
  const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  const recorder = new MediaRecorder(stream);
  const chunks: Blob[] = [];
  recorder.ondataavailable = (e) => chunks.push(e.data);
  // A chunk every second, so the words can be written down while the student is still speaking.
  recorder.start(1000);
  const release = () => stream.getTracks().forEach((t) => t.stop());
  const wav = () => toWav(new Blob(chunks, { type: recorder.mimeType }));
  return {
    soFar: async () => (chunks.length ? wav() : null),
    async stop() {
      await new Promise<void>((done) => {
        recorder.onstop = () => done();
        recorder.stop();
      });
      release();
      return wav();
    },
    cancel: release,
  };
}

export type Recording = Awaited<ReturnType<typeof startRecording>>;

/** The browser records WebM or MP4; the service wants 16 kHz mono 16-bit WAV, so no ffmpeg is needed. */
async function toWav(recorded: Blob): Promise<Blob> {
  const context = new AudioContext();
  const audio = await context.decodeAudioData(await recorded.arrayBuffer()).finally(() => context.close());
  const offline = new OfflineAudioContext(1, Math.max(1, Math.ceil(audio.duration * RATE)), RATE);
  const source = offline.createBufferSource();
  source.buffer = audio;
  source.connect(offline.destination);
  source.start();
  const samples = (await offline.startRendering()).getChannelData(0);

  const view = new DataView(new ArrayBuffer(44 + samples.length * 2));
  const ascii = (at: number, s: string) => [...s].forEach((c, i) => view.setUint8(at + i, c.charCodeAt(0)));
  ascii(0, "RIFF");
  view.setUint32(4, 36 + samples.length * 2, true);
  ascii(8, "WAVEfmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, RATE, true);
  view.setUint32(28, RATE * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  ascii(36, "data");
  view.setUint32(40, samples.length * 2, true);
  samples.forEach((s, i) => view.setInt16(44 + i * 2, Math.max(-1, Math.min(1, s)) * 0x7fff, true));
  return new Blob([view], { type: "audio/wav" });
}
