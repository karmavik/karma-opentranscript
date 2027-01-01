"""One private job per process so model memory is released when it finishes."""
import json,sys
from pathlib import Path
from faster_whisper import WhisperModel
model_path,audio,language,out,threads=sys.argv[1:]
model=WhisperModel(model_path,device="cpu",compute_type="int8",cpu_threads=int(threads),num_workers=1,local_files_only=True)
segments,info=model.transcribe(audio,language=None if language=="auto" else language,beam_size=5,vad_filter=True,word_timestamps=True)
raw=[dict(start=round(float(s.start),2),end=round(float(s.end),2),text=s.text.strip(),speaker="Unassigned") for s in segments if s.text.strip()]
Path(out).write_text(json.dumps({"detected":info.language,"segments":raw},ensure_ascii=False),encoding="utf-8")
