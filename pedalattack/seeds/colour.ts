// Gain, soft clipping and two filters: the starting point for pedals that are not reverbs.
// @tune drive_db -12 36
// @tune asym -0.8 0.8
// @tune low_cut 20 2000 log
// @tune high_cut 500 20000 log
// @tune level_db -40 12
// @tune dry 0 1.5

let low: f32 = 0;
let high: f32 = 0;
let pre: f32 = 1;
let post: f32 = 1;
let lowCoef: f32 = 0;
let highCoef: f32 = 0;

function reset(): void {
  low = 0;
  high = 0;
}

function update(): void {
  pre = Mathf.pow(10, p_drive_db / 20);
  post = Mathf.pow(10, p_level_db / 20);
  lowCoef = <f32>1 - Mathf.exp(<f32>-2 * Mathf.PI * p_low_cut / sampleRate);
  highCoef = <f32>1 - Mathf.exp(<f32>-2 * Mathf.PI * Mathf.min(p_high_cut, <f32>0.45 * sampleRate) / sampleRate);
}

function tick(inL: f32, inR: f32): void {
  const x = <f32>0.5 * (inL + inR);
  low += lowCoef * (x - low);
  const shaped = Mathf.tanh(pre * (x - low) + p_asym) - Mathf.tanh(p_asym);
  high += highCoef * (shaped - high);
  outL = p_dry * inL + post * high;
  outR = p_dry * inR + post * high;
}
