// Tourne dans le fil audio du navigateur : regroupe le son en paquets de
// 100 ms et le convertit au format du serveur (PCM 16 bits mono, 16 kHz).
"use strict";

const PACKET_SAMPLES = 1600; // 100 ms à 16 kHz

class MicroProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.packet = new Int16Array(PACKET_SAMPLES);
    this.length = 0;
    this.peak = 0;
  }

  process(inputs) {
    const samples = inputs[0][0];
    if (!samples) return true; // micro pas encore branché
    for (const sample of samples) {
      const value = Math.max(-1, Math.min(1, sample));
      this.peak = Math.max(this.peak, Math.abs(value));
      this.packet[this.length] = Math.round(value * 32767);
      this.length += 1;
      if (this.length === PACKET_SAMPLES) {
        this.port.postMessage({ pcm: this.packet.buffer, peak: this.peak }, [this.packet.buffer]);
        this.packet = new Int16Array(PACKET_SAMPLES);
        this.length = 0;
        this.peak = 0;
      }
    }
    return true;
  }
}

registerProcessor("micro", MicroProcessor);
