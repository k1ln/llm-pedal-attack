// 8-line feedback delay network: input allpass diffusion, per-line damping, delay modulation.
// @tune rt60 0.15 25 log
// @tune hf_ratio 0.04 1 log
// @tune size 0.3 4 log
// @tune diffusion 0 0.75
// @tune predelay 0 0.3
// @tune mod_depth 0 14
// @tune mod_rate 0.1 6 log
// @tune low_cut 20 800 log
// @tune high_cut 1500 20000 log
// @tune wet_db -50 12
// @tune dry 0 1.5

const N: i32 = 8;
const SIZE: i32 = 65536;               // per line, a power of two; enough for 192 kHz
const MASK: i32 = SIZE - 1;
const APSIZE: i32 = 4096;
const lines = new StaticArray<f32>(N * SIZE);
const pre = new StaticArray<f32>(SIZE);
const apBuf = new StaticArray<f32>(APSIZE * 4);
const apLen = new StaticArray<i32>(4);
const apPos = new StaticArray<i32>(4);
const delay = new StaticArray<f32>(N);
const gain = new StaticArray<f32>(N);
const pole = new StaticArray<f32>(N);
const lp = new StaticArray<f32>(N);
const tap = new StaticArray<f32>(N);
const BASE: StaticArray<f32> = [1031, 1171, 1327, 1481, 1637, 1801, 1949, 2113];   // samples at 48 kHz
const AP: StaticArray<f32> = [142, 107, 379, 277];

let w: i32 = 0;
let phase: f32 = 0;
let preLen: i32 = 0;
let wetGain: f32 = 0;
// two Butterworth biquads: low cut, high cut
let hb0: f32 = 0, hb1: f32 = 0, hb2: f32 = 0, ha1: f32 = 0, ha2: f32 = 0, h1: f32 = 0, h2: f32 = 0;
let lb0: f32 = 0, lb1: f32 = 0, lb2: f32 = 0, la1: f32 = 0, la2: f32 = 0, l1: f32 = 0, l2: f32 = 0;

function reset(): void {
  memory.fill(changetype<usize>(lines), 0, (<usize>(N * SIZE)) << 2);
  memory.fill(changetype<usize>(pre), 0, (<usize>SIZE) << 2);
  memory.fill(changetype<usize>(apBuf), 0, (<usize>(APSIZE * 4)) << 2);
  memory.fill(changetype<usize>(lp), 0, (<usize>N) << 2);
  memory.fill(changetype<usize>(apPos), 0, 16);
  w = 0; phase = 0; h1 = 0; h2 = 0; l1 = 0; l2 = 0;
}

function update(): void {
  const scale = sampleRate / <f32>48000;
  for (let i = 0; i < N; i++) {
    const d = Mathf.min(Mathf.max(BASE[i] * p_size * scale, 40), <f32>(SIZE - 32));
    delay[i] = d;
    const lo = Mathf.pow(10, <f32>-3 * d / (p_rt60 * sampleRate));
    const hi = Mathf.pow(10, <f32>-3 * d / (p_rt60 * p_hf_ratio * sampleRate));
    const p = (lo - hi) / (lo + hi);
    gain[i] = lo * (1 - p);
    pole[i] = p;
  }
  for (let j = 0; j < 4; j++) {
    apLen[j] = <i32>Mathf.min(Mathf.max(AP[j] * scale, 2), <f32>APSIZE);
    if (apPos[j] >= apLen[j]) apPos[j] = 0;
  }
  preLen = <i32>Mathf.min(p_predelay * sampleRate, <f32>(SIZE - 1));
  wetGain = Mathf.pow(10, p_wet_db / 20);

  let c = Mathf.cos(2 * Mathf.PI * p_low_cut / sampleRate);
  let a = Mathf.sin(2 * Mathf.PI * p_low_cut / sampleRate) / <f32>1.41421356;
  hb0 = (1 + c) / 2 / (1 + a); hb1 = -(1 + c) / (1 + a); hb2 = hb0;
  ha1 = -2 * c / (1 + a); ha2 = (1 - a) / (1 + a);
  const top = Mathf.min(p_high_cut, <f32>0.45 * sampleRate);
  c = Mathf.cos(2 * Mathf.PI * top / sampleRate);
  a = Mathf.sin(2 * Mathf.PI * top / sampleRate) / <f32>1.41421356;
  lb0 = (1 - c) / 2 / (1 + a); lb1 = (1 - c) / (1 + a); lb2 = lb0;
  la1 = -2 * c / (1 + a); la2 = (1 - a) / (1 + a);
}

function tick(inL: f32, inR: f32): void {
  const x = <f32>0.5 * (inL + inR);
  pre[w] = x;
  let v = pre[(w - preLen) & MASK];
  for (let j = 0; j < 4; j++) {                      // series Schroeder allpasses
    const at = j * APSIZE + apPos[j];
    const z = apBuf[at];
    const u = v + p_diffusion * z;
    v = z - p_diffusion * u;
    apBuf[at] = u;
    apPos[j] = apPos[j] + 1 >= apLen[j] ? 0 : apPos[j] + 1;
  }
  phase += p_mod_rate / sampleRate;
  if (phase >= 1) phase -= 1;
  let total: f32 = 0;
  for (let i = 0; i < N; i++) {
    let t = phase + <f32>i / <f32>N;
    if (t >= 1) t -= 1;
    const d = delay[i] + p_mod_depth * (<f32>4 * Mathf.abs(t - <f32>0.5) - 1);   // triangle LFO, cheaper than sin
    let pos = <f32>w - d;
    if (pos < 0) pos += <f32>SIZE;
    const i0 = <i32>pos;
    const a = lines[i * SIZE + (i0 & MASK)];
    const b = lines[i * SIZE + ((i0 + 1) & MASK)];
    lp[i] = gain[i] * (a + (pos - <f32>i0) * (b - a)) + pole[i] * lp[i];
    tap[i] = lp[i];
    total += lp[i];
  }
  let left: f32 = 0;
  let right: f32 = 0;
  const mix = <f32>2 * total / <f32>N;
  for (let i = 0; i < N; i++) {                      // Householder feedback
    lines[i * SIZE + w] = tap[i] - mix + ((i * 5 + 1) % 3 != 0 ? v : -v) * <f32>0.35355339;
    left += (i * 7 + 2) % 4 < 2 ? tap[i] : -tap[i];
    right += (i * 3 + 1) % 4 < 2 ? tap[i] : -tap[i];
  }
  w = (w + 1) & MASK;
  let y = left * <f32>0.35355339;
  let out = hb0 * y + h1;
  h1 = hb1 * y - ha1 * out + h2;
  h2 = hb2 * y - ha2 * out;
  y = out;
  out = lb0 * y + l1;
  l1 = lb1 * y - la1 * out + l2;
  l2 = lb2 * y - la2 * out;
  const side = (right - left) * <f32>0.35355339;     // decorrelated right channel, unfiltered difference
  outL = p_dry * inL + wetGain * out;
  outR = p_dry * inR + wetGain * (out + side);
}
