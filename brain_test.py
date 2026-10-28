import time

import ollama

for i in range(2):
    t = time.perf_counter()
    r = ollama.chat(
        model="qwen3:8b",
        messages=[{"role": "user",
                   "content": "From the sentence «تلگرام رو باز کن» write only the app name."}],
        think=False,
    )
    print(f"Try {i + 1}: {r.message.content}   ({time.perf_counter() - t:.1f}s)")
