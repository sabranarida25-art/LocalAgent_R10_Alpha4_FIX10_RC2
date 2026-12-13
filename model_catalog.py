"""Additional models use their own directories; never replace the base models."""
import os, re
MODELS = {
    'deep': ('Qwen3 32B — ручной выбор', 'Qwen/Qwen3-32B-GGUF', 'Q4_K_M'),
    'deepcode': ('Qwen2.5 Coder 32B — ручной выбор', 'Qwen/Qwen2.5-Coder-32B-Instruct-GGUF', 'Q4_K_M'),
}
LABELS = {'auto':'Автоматический выбор','text':'Основная модель — Qwen4 35B','vision':'Фото и документы — Qwen VL','music':'Музыка — быстрый синтез WAV','musicgen':'Музыка — нейросеть MusicGen','speech':'Распознавание аудио — Whisper', **{k:v[0] for k,v in MODELS.items()}}
def folder(root, role):
    if role not in MODELS: raise ValueError(role)
    return os.path.join(root, 'models', 'specialized', role)
def route(question):
    q=question.casefold()
    if re.search(r'(создай|сгенерируй|сочини|generate|compose)\s+.{0,30}(музык|мелоди|инструментал|music|melody)', q): return 'musicgen'
    return 'text'
