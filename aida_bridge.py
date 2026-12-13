"""Read only the official AIDA64 shared memory export. Never start or modify AIDA64."""
import os, ctypes, math, re, xml.etree.ElementTree as ET


def parse_values(raw):
    text = raw.split(b'\0', 1)[0].decode('utf-8', 'replace')
    out = {}
    for node in ET.fromstring('<root>'+text+'</root>'):
        ident = (node.findtext('id') or '').upper()
        value = node.findtext('value') or ''
        try: number = float(value.strip().replace(',', '.'))
        except ValueError: continue
        if ident and math.isfinite(number): out[ident] = number
    return out


def read_values():
    if os.name != 'nt': return {}
    from ctypes import wintypes as w
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.OpenFileMappingW.argtypes = [w.DWORD,w.BOOL,w.LPCWSTR]; k.OpenFileMappingW.restype = w.HANDLE
    k.MapViewOfFile.argtypes = [w.HANDLE,w.DWORD,w.DWORD,w.DWORD,ctypes.c_size_t]; k.MapViewOfFile.restype = ctypes.c_void_p
    k.UnmapViewOfFile.argtypes = [ctypes.c_void_p]; k.CloseHandle.argtypes = [w.HANDLE]
    class MBI(ctypes.Structure):
        _fields_ = [('BaseAddress',ctypes.c_void_p),('AllocationBase',ctypes.c_void_p),('AllocationProtect',w.DWORD),('PartitionId',w.WORD),('RegionSize',ctypes.c_size_t),('State',w.DWORD),('Protect',w.DWORD),('Type',w.DWORD)]
    k.VirtualQuery.argtypes = [ctypes.c_void_p,ctypes.POINTER(MBI),ctypes.c_size_t]; k.VirtualQuery.restype = ctypes.c_size_t
    h = k.OpenFileMappingW(4,False,'AIDA64_SensorValues')
    if not h: return {}
    try:
        p = k.MapViewOfFile(h,4,0,0,0)
        if not p: return {}
        try:
            info=MBI()
            if not k.VirtualQuery(p,ctypes.byref(info),ctypes.sizeof(info)): return {}
            if info.State != 0x1000 or info.Protect & 0x100 or info.Protect & 1: return {}
            size=min(info.RegionSize-(p-info.BaseAddress), 1024*1024)
            if size <= 0: return {}
            raw=ctypes.string_at(p,size)
            if b'\0' not in raw: return {}
            return parse_values(raw)
        finally: k.UnmapViewOfFile(p)
    finally: k.CloseHandle(h)


def readings(values):
    # IDs from AIDA64's published sensor list; no guessed units or totals.
    mapping=[('TCPUPKG','CPU Package','Temperature','Cpu'),('TCPUDIO','CPU (Tctl/Tdie)','Temperature','Cpu'),('TGPU1','GPU Core','Temperature','GpuAmd'),('SGPU1UTI','GPU Core','Load','GpuAmd'),('SGPU1CLK','GPU Core','Clock','GpuAmd')]
    return [dict(Name=name,SensorType=kind,Value=values[key],Identifier=('/gpu-amd/0/' if hw=='GpuAmd' else '/amdcpu/0/')+key,HardwareType=hw,Device='AIDA64 GPU1' if hw=='GpuAmd' else 'AIDA64 CPU') for key,name,kind,hw in mapping if key in values]
