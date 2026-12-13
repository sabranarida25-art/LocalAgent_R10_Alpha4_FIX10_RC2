"""Local inventory: no network requests and no model loading."""
from pathlib import Path
import os
import downloader, model_catalog

def resolve_role_folder(paths, role):
    """Only reuse a folder with the expected manifest; never guess from a filename."""
    _,repo,quant=model_catalog.MODELS[role]
    primary=model_catalog.folder(paths.DATA,role)
    if downloader.model_matches(primary,repo,quant): return primary
    name=repo.split('/')[-1].removesuffix('-GGUF')
    candidates=[os.path.join(paths.DATA,'models',name),os.path.join(paths.DATA,'models',name.lower())]
    for folder in candidates:
        if folder and downloader.model_matches(folder,repo,quant): return folder
    return primary


def specialist_status(paths, role):
    _,repo,quant=model_catalog.MODELS[role]
    folder=resolve_role_folder(paths,role)
    manifest=downloader._manifest(folder) or {}
    ready=downloader.model_ready(folder)
    match=downloader.model_matches(folder,repo,quant)
    detail=f"{folder}; ожидалось {repo} / {quant}; на диске {manifest.get('repo', 'нет')} / {manifest.get('quant', 'нет')}"
    return match, detail, ready



def inventory(paths, settings):
    out = {'auto': {'state':'mode','detail':'Qwen4 для текста; VL только для изображений'}, 'music':{'state':'builtin','detail':'Встроенный синтез, веса не нужны'}}
    specs = {'text': (paths.MODEL_TEXT_DIR, settings.get('model_repo'), settings.get('model_quant')), 'vision':(paths.MODEL_VISION_DIR, settings.get('vl_model_repo'),settings.get('vl_model_quant'))}
    specs.update({r:(resolve_role_folder(paths,r),repo,quant) for r,(_,repo,quant) in model_catalog.MODELS.items()})
    for role,(folder,repo,quant) in specs.items():
        try:
            ready=downloader.model_ready(folder)
            if role=='vision': ready=ready and bool(downloader.mmproj_path(folder))
            match=ready and (not repo or downloader.model_matches(folder,repo,quant))
            exists=any(Path(folder).glob('*.gguf*')) or (Path(folder)/'model.json').exists()
            state='installed' if match else 'mismatch' if ready else 'partial' if exists else 'missing'
            manifest=downloader._manifest(folder) or {}
            detail=f"{folder}; ожидалось {repo or '—'} / {quant or '—'}; на диске {manifest.get('repo','—')} / {manifest.get('quant','—')}"
            out[role]={'state':state,'detail':detail,'auto_eligible':bool(match)}
        except Exception as e:
            out[role]={'state':'unknown','detail':str(e)[:160],'auto_eligible':False}
    for role,repo in [('musicgen','models--facebook--musicgen-small'),('speech','models--Systran--faster-whisper-small')]:
        folder=Path(paths.DATA)/'audio-runtime'/'models'/'hub'/repo
        try:
            cached=any(p.is_file() for p in (folder/'snapshots').glob('*/*') if p.name.endswith(('.bin','.safetensors')))
            out[role]={'state':'cached' if cached else 'missing','detail':'Кэш весов найден; готовность аудиосреды не проверена' if cached else 'Загрузка при первом использовании'}
        except OSError:
            out[role]={'state':'unknown','detail':'Не удалось проверить кэш'}
    return out


def with_active(rows, llm):
    result={k:dict(v) for k,v in rows.items()}
    proc=getattr(llm,'proc',None); role=getattr(llm,'active_role',None)
    if role in result and proc is not None and proc.poll() is None:
        result[role]['active']=True
    return result
