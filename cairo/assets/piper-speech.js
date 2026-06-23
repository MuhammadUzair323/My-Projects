// assets/piper-speech.js (minimal skeleton)
export async function playText(text) {
  try {
    const response = await fetch(`/tts?text=${encodeURIComponent(text)}`);
    const audio = document.createElement('audio');
    audio.src = URL.createObjectURL(await response.blob());
    audio.play();
  } catch (err) {
    console.error('TTS error:', err);
  }
}
