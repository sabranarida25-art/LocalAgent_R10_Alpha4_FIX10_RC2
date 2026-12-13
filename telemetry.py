"""System telemetry from psutil, installed AMD driver and optional AIDA64."""
import os, shutil
from amd_sensors import AMDReader
import aida_bridge


def format_sensors(rows):
    # Prefer the actual AMD adapter; never confuse CPU and GPU temperature/clock.
    amd = [r for r in rows if r.get('HardwareType','').lower() == 'gpuamd']
    gpus = amd or [r for r in rows if r.get('HardwareType','').lower().startswith('gpu')]
    radeon = [r for r in gpus if 'radeon vii' in r.get('Device','').lower()]
    gpus = radeon or gpus
    if gpus:
        device = gpus[0].get('Device')
        prefix = gpus[0].get('Identifier','').split('/')[:3]
        gpus = [r for r in gpus if r.get('Device')==device and r.get('Identifier','').split('/')[:3]==prefix]
    cpus = [r for r in rows if r.get('HardwareType','').lower()=='cpu']
    def get(group,names,kind):
        for name in names:
            for r in group:
                if r['Name'].casefold()==name.casefold() and r['SensorType'].casefold()==kind.casefold(): return r['Value']
        return None
    parts = []
    def add(label,group,names,kind,unit):
        v = get(group,names,kind)
        parts.append(f'{label}: {v:.1f}{unit}' if v is not None else f'{label}: н/д')
    add('GPU',gpus,['GPU Core','GPU Total','GPU'],'Load','%')
    add('GPU',gpus,['GPU Core'],'Temperature','°C')
    add('Hotspot',gpus,['GPU Hot Spot','GPU Hotspot','GPU Junction'],'Temperature','°C')
    add('HBM',gpus,['GPU Memory'],'Temperature','°C')
    add('GPU частота',gpus,['GPU Core'],'Clock',' МГц')
    add('GPU мощность (Package/PPT)',gpus,['GPU Package','GPU PPT','GPU Power','GPU ASIC Power'],'Power',' Вт')
    add('CPU',cpus,['CPU Package','Core (Tctl/Tdie)','CPU (Tctl/Tdie)','CPU Die (average)','Core (Tdie)','CPU CCD1 (Tdie)'],'Temperature','°C')
    add('CPU Package',cpus,['CPU Package','Package'],'Power',' Вт')
    # Choose used/total from the same API, not shared system memory.
    used=total=None
    for u,t in [('GPU Memory Used','GPU Memory Total'),('D3D Dedicated Memory Used','D3D Dedicated Memory Total'),('GPU Memory Dedicated Used','GPU Memory Dedicated Total')]:
        a,b=get(gpus,[u],'SmallData'),get(gpus,[t],'SmallData')
        if a is not None and b is not None and b>0:
            used,total=a,b; break
    parts.append(f'VRAM: {used/1024:.2f}/{total/1024:.2f} ГиБ' if used is not None else 'VRAM: н/д')
    return ' | '.join(parts)


class Monitor:
    def __init__(self):
        self.nvidia=False
        self.ps=None; self.driver=AMDReader(); self.diagnostic='Ожидание'; self.state='starting'; self.sensors=[]
        try:
            import psutil
            self.ps=psutil; psutil.cpu_percent(None)
        except ImportError: pass
    def start(self):
        from llm_optimizer import gpu_identity
        self.nvidia='nvidia' in gpu_identity().lower()
        try:self.driver.open()
        except Exception as e:self.driver.detail=str(e)
    def close(self):self.driver.close()
    def sample(self):
        out={}
        if self.ps:
            try:
                m=self.ps.virtual_memory();out['cpu']=f'{self.ps.cpu_percent(None):.0f}%';out['ram']=f'{m.used/2**30:.1f} / {m.total/2**30:.1f} ГиБ'
                freq=self.ps.cpu_freq()
                if freq:out['clock']=f'{freq.current/1000:.2f} ГГц'
            except Exception:pass
        try:
            import paths
            out['disk']=f'{shutil.disk_usage(paths.MODEL_TEXT_DIR).free/2**30:.0f} ГиБ'
        except Exception:pass
        try: rows=self.driver.read()
        except Exception as e:rows=[];self.driver.detail=str(e)
        try:aida=aida_bridge.readings(aida_bridge.read_values())
        except Exception:aida=[]
        # AIDA is optional, never launched or configured automatically.
        for r in aida:
            if not any(x['HardwareType']==r['HardwareType'] and x['SensorType']==r['SensorType'] and x['Name']==r['Name'] for x in rows):rows.append(r)
        nv={}
        if self.nvidia:
            from tune_pro import video_memory
            nv=video_memory('nvidia')
            if nv:
                rows=[r for r in rows if not str(r.get('HardwareType','')).lower().startswith('gpu')]
                for label,typ,v in [('GPU Memory Total','SmallData',nv['total_mib']),
                    ('GPU Memory Used','SmallData',nv['total_mib']-nv['free_mib']),
                    ('GPU Core','Load',nv.get('load')),('GPU Core','Temperature',nv.get('temp'))]:
                    if v is not None:rows.append(dict(Name=label,SensorType=typ,Value=v,HardwareType='GpuNvidia',Device='NVIDIA',Identifier='/gpu-nvidia/0/'+label+'/'+typ))
        self.sensors=rows; self.state='ready' if rows else 'unavailable'
        self.diagnostic=('NVIDIA SMI' if nv else self.driver.detail)+(' + AIDA64' if aida else '')
        if not rows: self.diagnostic += ' · аппаратные показания недоступны; системные показатели работают'
        for r in rows:
            key={'GPU Core':{'Temperature':'gpu_temp','Load':'gpu_load','Clock':'gpu_clock'},'GPU Hot Spot':{'Temperature':'hotspot'},'GPU Memory':{'Temperature':'hbm'},'GPU ASIC Power':{'Power':'gpu_power'},'GPU Memory Used':{'SmallData':'vram'},'CPU Package':{'Temperature':'cpu_temp'},'CPU (Tctl/Tdie)':{'Temperature':'cpu_temp'}}.get(r['Name'],{}).get(r['SensorType'])
            if key:
                v=r['Value'];out[key]=f'{v/1024:.2f} ГиБ' if key=='vram' else f'{v:.0f}'+{'Temperature':' °C','Load':'%','Clock':' МГц','Power':' Вт'}.get(r['SensorType'],'')
        used=next((r['Value'] for r in rows if r['Name']=='GPU Memory Used' and r['SensorType']=='SmallData'),None)
        total=next((r['Value'] for r in rows if r['Name']=='GPU Memory Total' and r['SensorType']=='SmallData'),None)
        if used is not None and total is not None and 0<=used<=total and total>0:
            out['vram']=f'{used/1024:.2f} / {total/1024:.2f} ГиБ'
        return out
