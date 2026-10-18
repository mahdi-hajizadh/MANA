import sounddevice as sd
import numpy as np

print("سه ثانیه حرف بزن...")
audio = sd.rec(int(3 * 16000), samplerate=16000, channels=1, dtype="int16")
sd.wait()
print("بلندی صدا:", int(np.abs(audio).max()))