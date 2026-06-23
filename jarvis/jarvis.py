
import numpy as np
import sounddevice as sd
import webbrowser
import pyttsx3
import time

# Target adjustments
CLAP_SPIKE_REQUIRED = 4.0  

engine = pyttsx3.init()
voices = engine.getProperty("voices")
if len(voices) > 0:
    engine.setProperty("voice", voices[0].id)

def speak(text):
    print("?? Jarvis:", text)
    engine.say(text)
    engine.runAndWait()

# Global metrics
ambient_energy = 0.1
is_calibrated = False

def audio_callback(indata, frames, time_info, status):
    global clap_detected, ambient_energy, is_calibrated
    if status or clap_detected:
        return
    
    current_energy = np.std(indata) * 100
    
    # If still calibrating the hardware start line, just absorb the static noise
    if not is_calibrated:
        ambient_energy = (ambient_energy * 0.5) + (current_energy * 0.5)
        return
        
    surge_ratio = current_energy / max(ambient_energy, 0.02)
    print(f"?? Monitoring... Ambient Base: {ambient_energy:.2f} | Live Jump: {surge_ratio:.1f}x", end="\r")
    
    # Trigger ONLY on sudden spikes after calibration
    if surge_ratio > CLAP_SPIKE_REQUIRED and current_energy > 0.5:
        print(f"\n?? Clear Clap Shockwave Registered! ({surge_ratio:.1f}x Jump)")
        clap_detected = True
    else:
        # Smoothly track room sounds
        ambient_energy = (ambient_energy * 0.95) + (current_energy * 0.05)

if __name__ == "__main__":
    global clap_detected
    clap_detected = False
    
    print("\n? Initializing audio hardware pipeline. Please wait...")
    
    # Start the mic stream to let the initial power-on noise pass
    stream = sd.InputStream(callback=audio_callback, channels=1, samplerate=44100, blocksize=1024)
    stream.start()
    
    # Wait 2 seconds for hardware pop noises to fade away completely
    time.sleep(2.0)
    is_calibrated = True
    print("?? Jarvis is now sleeping... Give a sharp hand-clap to wake him up!")
    
    while not clap_detected:
        time.sleep(0.05)
        
    stream.stop()
    stream.close()
            
    webbrowser.open("http://localhost:5173") 
    time.sleep(1.5) 
    speak("Online and ready, sir. What can I do for you today?")

