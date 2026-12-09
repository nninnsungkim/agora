// The offline distribution supplies sample frames without opening a microphone.
export class BrowserMicrophone {
    constructor(onBuffer, _onEnded, options = {}) {
        this.onBuffer = onBuffer;
        this.onLevel = options.onLevel;
        this.diagnostics = {frames: 0, fixture: true};
    }

    async start() {
        this.timer = setInterval(() => {
            const data = new Int16Array(1600);
            this.diagnostics.frames += data.length;
            this.onLevel?.(-35);
            this.onBuffer({data: data.buffer, channels: 1, sampleRate: 16000});
            if (this.diagnostics.frames >= 19200) clearInterval(this.timer);
        }, 100);
    }

    async stop() {
        clearInterval(this.timer);
    }
}
