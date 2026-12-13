from pathlib import Path
import shutil
root=Path(__file__).resolve().parent
out=root/'audio_bundle';out.mkdir(exist_ok=True)
uv=shutil.which('uv')
if not uv: raise SystemExit('uv not installed: install requirements.txt')
shutil.copy2(uv,out/'uv.exe')
shutil.copy2(root/'audio_worker.py',out/'audio_worker.py')
shutil.copy2(root/'neural_voice.py',out/'neural_voice.py')
print('Audio runtime launcher ready')
