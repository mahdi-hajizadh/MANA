import time

import ollama

for i in range(2):
    t = time.perf_counter()
    r = ollama.chat(
        model="qwen3:8b",
        messages=[{"role": "user",
                   "content": "از جمله «تلگرام رو باز کن» فقط اسم برنامه را بنویس."}],
        think=False,                    # فکر کردن طولانی را خاموش کن
    )
    print(f"تلاش {i + 1}: {r.message.content}   ({time.perf_counter() - t:.1f} ثانیه)")