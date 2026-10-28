import sounddevice as sd
import numpy as np

print("Speak for 3 seconds...")
audio = sd.rec(int(3 * 16000), samplerate=16000, channels=1, dtype="int16")
sd.wait()
print("Peak level:", int(np.abs(audio).max()))
