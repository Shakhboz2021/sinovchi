"""Matn → WAV (Gapiring v2). Gapiring o'rnatilgan Python bilan alohida jarayonda ishlaydi: synth.py <model> <ovoz> < jobs.json

jobs.json: [{"text", "wav"}]. Gapiring v2 — Gapi (gapi.uz): kod MIT, model CC BY 4.0.
"""
import json
import sys

model, voice = sys.argv[1], sys.argv[2]
sys.path.insert(0, model + "/runtime")
import numpy as np  # noqa: E402
import soundfile as sf  # noqa: E402
from pocket_onnx import PocketONNX  # noqa: E402

tts = PocketONNX(model + "/large", suffix="_int8", normalize="literary", threads=4)
for job in json.load(sys.stdin):
    audio = np.concatenate(list(tts.speak(job["text"], voice=voice, role="assistant_formal", manner="warm")))
    sf.write(job["wav"], audio, 24000, subtype="PCM_16")
    print(job["wav"], flush=True)
