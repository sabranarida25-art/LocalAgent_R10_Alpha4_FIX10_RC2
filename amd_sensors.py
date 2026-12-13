"""Read-only AMD ADL driver telemetry. No driver installation or elevation."""
import ctypes as C
import os
from pathlib import Path
I=C.c_int
P=C.c_void_p
class Adapter(C.Structure):
    _fields_=[('size',I),('index',I),('udid',C.c_char*256),('bus',I),('device',I),('function',I),('vendor',I),('name',C.c_char*256),('display',C.c_char*256),('present',I),('exists',I),('driver',C.c_char*256),('driver_ext',C.c_char*256),('pnp',C.c_char*256),('os_index',I)]
class Sensor(C.Structure):
    _fields_=[('supported',I),('value',I)]
class PMLog(C.Structure):
    _fields_=[('size',I),('sensors',Sensor*256)]
class MemoryInfo2(C.Structure):
    _fields_=[("size_bytes",C.c_int64),("type",C.c_char*256),("bandwidth",C.c_int64),("hyper",C.c_int64),("invisible",C.c_int64),("visible",C.c_int64)]
class Temperature(C.Structure):
    _fields_=[('size',I),('value',I)]
class Activity(C.Structure):
    _fields_=[(s,I) for s in ('size','engine','memory','voltage','load','level','bus_speed','bus_lanes','max_lanes','reserved')]
# Sensor identifiers from AMD ADL SDK, values already in native reporting units.
FIELDS={1:('GPU Core','Clock',0,5000),8:('GPU Core','Temperature',-20,150),9:('GPU Memory','Temperature',-20,150),19:('GPU Core','Load',0,100),23:('GPU ASIC Power','Power',0,1000),27:('GPU Hot Spot','Temperature',-20,150)}
def decode_pm(data):
    return [(name,kind,float(data.sensors[i].value)) for i,(name,kind,lo,hi) in FIELDS.items() if data.sensors[i].supported==1 and lo<=data.sensors[i].value<=hi]
class AMDReader:
    def __init__(self):
        self.dll=None; self.context=P(); self.index=None; self.total_mb=None; self.name='AMD'; self.detail='AMD ADL недоступен'
        self._buffers=[]
    def call(self,name,args,*values):
        fn=getattr(self.dll,name,None)
        if fn is None: return -1
        fn.argtypes=args; fn.restype=I
        return fn(*values)
    def open(self):
        if os.name!='nt': self.detail='AMD ADL: только Windows'; return
        self.dll=C.CDLL(str(Path(os.environ.get('SystemRoot',r'C:\Windows'))/'System32'/'atiadlxx.dll'))
        # Keep allocated buffers and callback alive until the ADL context closes.
        @C.WINFUNCTYPE(P,I)
        def alloc(size):
            if size<=0: return None
            b=C.create_string_buffer(size); self._buffers.append(b); return C.addressof(b)
        self.alloc=alloc
        if self.call('ADL2_Main_Control_Create',[type(alloc),I,C.POINTER(P)],alloc,1,C.byref(self.context))!=0: raise RuntimeError('ADL2: создание контекста не удалось')
        n=I()
        if self.call('ADL2_Adapter_NumberOfAdapters_Get',[P,C.POINTER(I)],self.context,C.byref(n))!=0 or not 0<n.value<=128: raise RuntimeError('ADL2: адаптеры не найдены')
        arr=(Adapter*n.value)()
        for a in arr:a.size=C.sizeof(Adapter)
        if self.call('ADL2_Adapter_AdapterInfo_Get',[P,C.POINTER(Adapter),I],self.context,arr,C.sizeof(arr))!=0: raise RuntimeError('ADL2: сведения об адаптерах недоступны')
        candidates=[a for a in arr if a.present and ('radeon' in a.name.decode('ascii','ignore').lower() or a.vendor in (1002,0x1002))]
        if not candidates: raise RuntimeError('ADL2: активный AMD адаптер не найден')
        a=next((x for x in candidates if b'Radeon VII' in x.name),candidates[0]); self.index=a.index; self.name=a.name.decode('utf-8','replace')
        mem=MemoryInfo2()
        if self.call('ADL2_Adapter_MemoryInfo2_Get',[P,I,C.POINTER(MemoryInfo2)],self.context,self.index,C.byref(mem))==0 and 0<mem.size_bytes<2**50:
            self.total_mb=mem.size_bytes/2**20
        self.detail='AMD ADL2 — '+self.name
    def read(self):
        if self.index is None:return []
        d=PMLog(); d.size=C.sizeof(d); rows=[]
        if self.call('ADL2_New_QueryPMLogData_Get',[P,I,C.POINTER(PMLog)],self.context,self.index,C.byref(d))==0: rows=decode_pm(d)
        def add(name,kind,val,lo,hi):
            if lo<=val<=hi and not any(x[:2]==(name,kind) for x in rows):rows.append((name,kind,val))
        # Overdrive N fallback on cards with unsupported PMLog temperature entries.
        for kind,name in ((1,'GPU Core'),(2,'GPU Memory'),(7,'GPU Hot Spot')):
            if any(x[:2]==(name,'Temperature') for x in rows): continue
            val=I()
            if self.call('ADL2_OverdriveN_Temperature_Get',[P,I,I,C.POINTER(I)],self.context,self.index,kind,C.byref(val))==0:
                add(name,'Temperature',val.value/1000,-20,150)
        t=Temperature();t.size=C.sizeof(t)
        if not any(x[:2]==('GPU Core','Temperature') for x in rows) and self.call('ADL2_Overdrive5_Temperature_Get',[P,I,I,C.POINTER(Temperature)],self.context,self.index,0,C.byref(t))==0:add('GPU Core','Temperature',t.value/1000,-20,150)
        a=Activity();a.size=C.sizeof(a)
        if self.call('ADL2_Overdrive5_CurrentActivity_Get',[P,I,C.POINTER(Activity)],self.context,self.index,C.byref(a))==0:
            add('GPU Core','Clock',a.engine/100,0,5000);add('GPU Core','Load',a.load,0,100)
        used=I()
        if self.call('ADL2_Adapter_DedicatedVRAMUsage_Get',[P,I,C.POINTER(I)],self.context,self.index,C.byref(used))==0:add('GPU Memory Used','SmallData',used.value,0,1048576)
        if self.total_mb is not None: add('GPU Memory Total','SmallData',self.total_mb,1,1048576)
        self.detail='AMD ADL2 — '+self.name+(' · показатели доступны' if rows else ' · драйвер не вернул показатели')
        return [dict(Name=n,SensorType=k,Value=v,HardwareType='GpuAmd',Device=self.name,Identifier=f'/gpu-amd/{self.index}/{i}') for i,(n,k,v) in enumerate(rows)]
    def close(self):
        if self.dll and self.context.value:
            try:self.call('ADL2_Main_Control_Destroy',[P],self.context)
            finally:self.context=P()
        self.index=None;self._buffers.clear()
