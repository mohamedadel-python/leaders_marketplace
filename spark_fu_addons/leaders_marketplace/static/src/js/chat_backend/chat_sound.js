/** @odoo-module **/
// a short two-tone ping, made in the browser (no sound file)
let context = null;

export function chatPing() {
    try {
        const Audio = window.AudioContext || window.webkitAudioContext;
        if (!Audio) {
            return;
        }
        context = context || new Audio();
        if (context.state === "suspended") {
            context.resume();
        }
        const start = context.currentTime;
        [880, 1175].forEach((frequency, index) => {
            const at = start + index * 0.14;
            const tone = context.createOscillator();
            const volume = context.createGain();
            tone.type = "sine";
            tone.frequency.value = frequency;
            volume.gain.setValueAtTime(0.0001, at);
            volume.gain.exponentialRampToValueAtTime(0.25, at + 0.02);
            volume.gain.exponentialRampToValueAtTime(0.0001, at + 0.3);
            tone.connect(volume);
            volume.connect(context.destination);
            tone.start(at);
            tone.stop(at + 0.32);
        });
    } catch (error) {
        // a browser that does not allow sound yet: the note on the screen is still there
    }
}
