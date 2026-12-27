// Schroeder / Moorer reverb: 8 parallel damped combs into 4 series allpasses.
// @tune rt60 0.15 25 log
// @tune hf_ratio 0.04 1 log
// @tune size 0.3 4 log
// @tune diffusion 0.2 0.85
// @tune predelay 0 0.3
// @tune damp_cut 1000 20000 log
// @tune wet_db -50 12
// @tune dry 0 1.5

const SIZE: i32 = 32768;
const MASK: i32 = SIZE - 1;
const comb = new StaticArray<f32>(8 * SIZE);
const ap = new StaticArray<f32>(4 * SIZE);
const pre = new StaticArray<f32>(2 * SIZE);
const combLen = new StaticArray<i32>(8);
const apLen = new StaticArray<i32>(4);
const gain = new StaticArray<f32>(8);
const pole = new StaticArray<f32>(8);
const lp = new StaticArray<f32>(8);
const COMB: StaticArray<f32> = [1557, 1617, 1491, 1422, 1277, 1356, 1188, 1116];   // samples at 44.1 kHz
const AP: StaticArray<f32> = [556, 441, 341, 225];
let w: i32 = 0;
let preW: i32 = 0;
let preLen: i32 = 0;
let wetGain: f32 = 0;
let smooth: f32 = 0;
let tone: f32 = 0;

function reset(): void {
  memory.fill(changetype<usize>(comb), 0, (<usize>(SIZE * 8)) << 2);
  memory.fill(changetype<usize>(ap), 0, (<usize>(SIZE * 4)) << 2);
  memory.fill(changetype<usize>(pre), 0, (<usize>(SIZE * 2)) << 2);
  memory.fill(changetype<usize>(lp), 0, 32);
  w = 0; preW = 0; tone = 0;
}

function update(): void {
  const scale = sampleRate / <f32>44100;
  for (let i = 0; i < 8; i++) {
    combLen[i] = <i32>Mathf.min(Mathf.max(Mathf.round(COMB[i] * p_size * scale), 40), <f32>(SIZE - 1));
    const lo = Mathf.pow(10, <f32>-3 * <f32>combLen[i] / (p_rt60 * sampleRate));
    const hi = Mathf.pow(10, <f32>-3 * <f32>combLen[i] / (p_rt60 * p_hf_ratio * sampleRate));
    const p = (lo - hi) / (lo + hi);
    gain[i] = lo * (1 - p);
    pole[i] = p;
  }
  for (let j = 0; j < 4; j++) apLen[j] = <i32>Mathf.min(Mathf.max(Mathf.round(AP[j] * scale), 2), <f32>(SIZE - 1));
  preLen = <i32>Mathf.min(p_predelay * sampleRate, <f32>(SIZE * 2 - 1));
  wetGain = Mathf.pow(10, p_wet_db / 20);
  smooth = <f32>1 - Mathf.exp(<f32>-2 * Mathf.PI * p_damp_cut / sampleRate);
}

function tick(inL: f32, inR: f32): void {
  pre[preW] = <f32>0.5 * (inL + inR);
  const x = pre[(preW - preLen) & (SIZE * 2 - 1)];
  preW = (preW + 1) & (SIZE * 2 - 1);
  let sum: f32 = 0;
  for (let i = 0; i < 8; i++) {
    const out = comb[i * SIZE + ((w - combLen[i]) & MASK)];
    lp[i] = gain[i] * out + pole[i] * lp[i];
    comb[i * SIZE + w] = x + lp[i];
    sum += lp[i];
  }
  let v = sum / 8;
  for (let j = 0; j < 4; j++) {
    const z = ap[j * SIZE + ((w - apLen[j]) & MASK)];
    const u = v + p_diffusion * z;
    v = z - p_diffusion * u;
    ap[j * SIZE + w] = u;
  }
  w = (w + 1) & MASK;
  tone += smooth * (v - tone);
  outL = p_dry * inL + wetGain * tone;
  outR = p_dry * inR + wetGain * tone;
}
