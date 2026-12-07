/**
 * Zero-dependency Web Audio API procedural soundscape for the Desert Ring intro portal.
 * Smoothly morphs from deep desert wind & warm sub-drone -> portal resonance -> cool waterfall mist & harmonic pad.
 */
export class PortalAudioEngine {
  private ctx: AudioContext | null = null;
  private masterGain: GainNode | null = null;
  private windFilter: BiquadFilterNode | null = null;
  private windGain: GainNode | null = null;
  private droneGain: GainNode | null = null;
  private droneOscA: OscillatorNode | null = null;
  private droneOscB: OscillatorNode | null = null;
  private shimmerGain: GainNode | null = null;
  private shimmerFilter: BiquadFilterNode | null = null;
  private enabled = false;
  private disposed = false;

  private ensureInitialized(): boolean {
    if (this.disposed || typeof window === "undefined") return false;
    if (this.ctx) return true;

    const AudioCtx =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext })
        .webkitAudioContext;
    if (!AudioCtx) return false;

    try {
      const ctx = new AudioCtx();
      const master = ctx.createGain();
      master.gain.value = 0.0001;
      master.connect(ctx.destination);

      // Filtered noise buffer for desert sand wind -> waterfall mist
      const sampleRate = ctx.sampleRate;
      const noiseLen = sampleRate * 3;
      const noiseBuffer = ctx.createBuffer(1, noiseLen, sampleRate);
      const data = noiseBuffer.getChannelData(0);
      let lastOut = 0;
      for (let i = 0; i < noiseLen; i++) {
        const white = Math.random() * 2 - 1;
        lastOut = (lastOut + 0.03 * white) / 1.03;
        data[i] = lastOut * 2.4;
      }

      const noiseSource = ctx.createBufferSource();
      noiseSource.buffer = noiseBuffer;
      noiseSource.loop = true;

      const windFilter = ctx.createBiquadFilter();
      windFilter.type = "bandpass";
      windFilter.frequency.value = 220;
      windFilter.Q.value = 1.1;

      const windGain = ctx.createGain();
      windGain.gain.value = 0.24;

      noiseSource.connect(windFilter);
      windFilter.connect(windGain);
      windGain.connect(master);
      noiseSource.start();

      // Warm sub-bass desert drone
      const droneFilter = ctx.createBiquadFilter();
      droneFilter.type = "lowpass";
      droneFilter.frequency.value = 190;

      const droneGain = ctx.createGain();
      droneGain.gain.value = 0.12;

      const oscA = ctx.createOscillator();
      oscA.type = "sine";
      oscA.frequency.value = 55; // A1

      const oscB = ctx.createOscillator();
      oscB.type = "triangle";
      oscB.frequency.value = 82.41; // E2

      oscA.connect(droneFilter);
      oscB.connect(droneFilter);
      droneFilter.connect(droneGain);
      droneGain.connect(master);
      oscA.start();
      oscB.start();

      // Ethereal cool destination harmonic pad (fades in after portal crossing)
      const shimmerFilter = ctx.createBiquadFilter();
      shimmerFilter.type = "lowpass";
      shimmerFilter.frequency.value = 900;

      const shimmerGain = ctx.createGain();
      shimmerGain.gain.value = 0.001;

      const padFreqs = [220, 329.63, 493.88]; // A3, E4, B4 airy fifths
      for (const freq of padFreqs) {
        const osc = ctx.createOscillator();
        osc.type = "sine";
        osc.frequency.value = freq;
        const g = ctx.createGain();
        g.gain.value = 0.038;
        osc.connect(g);
        g.connect(shimmerFilter);
        osc.start();
      }

      shimmerFilter.connect(shimmerGain);
      shimmerGain.connect(master);

      this.ctx = ctx;
      this.masterGain = master;
      this.windFilter = windFilter;
      this.windGain = windGain;
      this.droneGain = droneGain;
      this.droneOscA = oscA;
      this.droneOscB = oscB;
      this.shimmerGain = shimmerGain;
      this.shimmerFilter = shimmerFilter;
      return true;
    } catch {
      return false;
    }
  }

  public async setEnabled(next: boolean): Promise<boolean> {
    if (this.disposed) return false;
    if (next) {
      if (!this.ensureInitialized() || !this.ctx || !this.masterGain) {
        this.enabled = false;
        return false;
      }
      try {
        if (this.ctx.state === "suspended") {
          await this.ctx.resume();
        }
        const now = this.ctx.currentTime;
        this.masterGain.gain.cancelScheduledValues(now);
        this.masterGain.gain.setTargetAtTime(0.42, now, 0.18);
        this.enabled = true;
        return true;
      } catch {
        this.enabled = false;
        return false;
      }
    }

    this.enabled = false;
    if (this.ctx && this.masterGain) {
      const now = this.ctx.currentTime;
      this.masterGain.gain.cancelScheduledValues(now);
      this.masterGain.gain.setTargetAtTime(0.0001, now, 0.12);
    }
    return false;
  }

  public update(progress: number, velocity: number): void {
    if (!this.enabled || !this.ctx || !this.windFilter || !this.windGain) {
      return;
    }
    const p = Math.max(0, Math.min(1, progress));
    const speed = Math.min(1, Math.abs(velocity) * 2.2);
    const now = this.ctx.currentTime;

    // Portal resonance peaks around 0.55 - 0.78
    const portalPeak = Math.exp(-Math.pow((p - 0.66) / 0.16, 2));
    const coolBlend = Math.max(0, Math.min(1, (p - 0.62) / 0.3));

    // Wind shifts from low desert rumble (210Hz) -> portal whoosh (580Hz) -> crisp waterfall mist (1250Hz)
    const targetFreq = 210 + portalPeak * 420 + coolBlend * 980 + speed * 360;
    this.windFilter.frequency.setTargetAtTime(targetFreq, now, 0.08);
    this.windFilter.Q.setTargetAtTime(1.1 + portalPeak * 2.2 - coolBlend * 0.5, now, 0.1);
    this.windGain.gain.setTargetAtTime(0.2 + speed * 0.16 + portalPeak * 0.1, now, 0.08);

    if (this.droneGain && this.droneOscA && this.droneOscB) {
      this.droneGain.gain.setTargetAtTime(0.13 * (1 - coolBlend * 0.65) + portalPeak * 0.06, now, 0.12);
      this.droneOscA.frequency.setTargetAtTime(55 + portalPeak * 12, now, 0.12);
      this.droneOscB.frequency.setTargetAtTime(82.41 + portalPeak * 18, now, 0.12);
    }

    if (this.shimmerGain && this.shimmerFilter) {
      this.shimmerGain.gain.setTargetAtTime(0.005 + coolBlend * 0.24 + portalPeak * 0.08, now, 0.15);
      this.shimmerFilter.frequency.setTargetAtTime(650 + coolBlend * 1150, now, 0.15);
    }
  }

  public dispose(): void {
    this.disposed = true;
    this.enabled = false;
    if (this.ctx) {
      const ctx = this.ctx;
      this.ctx = null;
      ctx.close().catch(() => {});
    }
  }
}
