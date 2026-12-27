"""Opt-in published POD snapshots, using Windows query/read permissions only.

Locator is a named window property deliberately published by the owner process.
It supplies an ASLR-safe address, never target state. The versioned POD is
little-endian: magic[16], u32 ABI, u32 capacity, u64 seqlock, u32 length,
u32 reserved, then capacity bytes of UTF-8 JSON. No pointers in the payload ABI.
No scanning, retries, debug privilege, writes, injection or input authority.
"""
from __future__ import annotations
import ctypes as C
from ctypes import wintypes as W
import hashlib
import json
from pathlib import Path
import struct
import sys
import time

READ_ACCESS = 0x1000 | 0x0010  # QUERY_LIMITED_INFORMATION | VM_READ
HEADER = struct.Struct('<16sIIQII')


def validate_process_config(config):
    required={'pid','creation_time_filetime','exe_path','exe_sha256','architecture','window_hwnd',
              'locator_property','authorization','layout'}
    if not isinstance(config,dict) or set(config)!=required:
        raise ValueError('PROCESS_OBSERVATION_CONFIG_FIELDS_REQUIRED')
    if config['authorization']!='READ_ONLY_PUBLISHED_SNAPSHOT':
        raise ValueError('PROCESS_OBSERVATION_EXPLICIT_READ_GRANT_REQUIRED')
    if any(type(config[k]) is not int or config[k]<=0 for k in ('pid','creation_time_filetime','window_hwnd')):
        raise ValueError('PROCESS_OBSERVATION_IDENTITY_INVALID')
    if config['architecture'] not in ('x86','x64') or not Path(config['exe_path']).is_absolute():
        raise ValueError('PROCESS_OBSERVATION_ARCH_OR_PATH_INVALID')
    if len(config['exe_sha256'])!=64 or not str(config['locator_property']).strip():
        raise ValueError('PROCESS_OBSERVATION_HASH_OR_LOCATOR_REQUIRED')
    layout=config['layout']
    if set(layout)!={'schema','magic','abi_version','capacity'} or layout['schema']!='seqlock_utf8_json_v1':
        raise ValueError('PROCESS_OBSERVATION_LAYOUT_UNSUPPORTED')
    if (not 1<=len(layout['magic'].encode('ascii'))<=16 or type(layout['abi_version']) is not int
            or layout['abi_version']<=0 or type(layout['capacity']) is not int or not 1<=layout['capacity']<=1_000_000):
        raise ValueError('PROCESS_OBSERVATION_LAYOUT_INVALID')
    return dict(config)


class WindowsReadProcess:
    def __init__(self):
        if sys.platform!='win32':raise OSError('WINDOWS_PROCESS_OBSERVATION_REQUIRED')
        self.k=C.WinDLL('kernel32',use_last_error=True);self.u=C.WinDLL('user32',use_last_error=True)
        signatures={
            'OpenProcess':([W.DWORD,W.BOOL,W.DWORD],W.HANDLE),
            'CloseHandle':([W.HANDLE],W.BOOL),
            'ReadProcessMemory':([W.HANDLE,C.c_void_p,C.c_void_p,C.c_size_t,C.POINTER(C.c_size_t)],W.BOOL),
            'GetProcessTimes':([W.HANDLE,C.c_void_p,C.c_void_p,C.c_void_p,C.c_void_p],W.BOOL),
            'QueryFullProcessImageNameW':([W.HANDLE,W.DWORD,W.LPWSTR,C.POINTER(W.DWORD)],W.BOOL),
            'IsWow64Process2':([W.HANDLE,C.POINTER(W.WORD),C.POINTER(W.WORD)],W.BOOL),
        }
        for name,(args,result) in signatures.items():
            f=getattr(self.k,name);f.argtypes=args;f.restype=result
        self.u.GetPropW.argtypes=[W.HWND,W.LPCWSTR];self.u.GetPropW.restype=W.HANDLE
        self.u.GetWindowThreadProcessId.argtypes=[W.HWND,C.POINTER(W.DWORD)];self.u.GetWindowThreadProcessId.restype=W.DWORD
    def checked(self,value):
        if not value:raise C.WinError(C.get_last_error())
        return value
    def identity(self,handle):
        buf=C.create_unicode_buffer(32768);n=W.DWORD(len(buf));self.checked(self.k.QueryFullProcessImageNameW(handle,0,buf,C.byref(n)))
        times=[C.c_uint64() for _ in range(4)];self.checked(self.k.GetProcessTimes(handle,*[C.byref(v) for v in times]))
        machine,native=W.WORD(),W.WORD();self.checked(self.k.IsWow64Process2(handle,C.byref(machine),C.byref(native)))
        actual=machine.value or native.value
        if actual not in (0x14c,0x8664):raise ValueError('PROCESS_ARCH_UNSUPPORTED')
        return dict(exe_path=str(Path(buf.value).resolve()),creation_time_filetime=times[0].value,
                    architecture='x64' if actual==0x8664 else 'x86')
    def read(self,handle,address,size):
        buf=C.create_string_buffer(size);n=C.c_size_t()
        self.checked(self.k.ReadProcessMemory(handle,C.c_void_p(address),buf,size,C.byref(n)))
        if n.value!=size:raise ValueError('PROCESS_MEMORY_PARTIAL_READ')
        return buf.raw


def process_identity(pid):
    api=WindowsReadProcess();h=api.checked(api.k.OpenProcess(0x1000,False,int(pid)))
    try:
        result=api.identity(h);result['exe_sha256']=hashlib.sha256(Path(result['exe_path']).read_bytes()).hexdigest()
        return result
    finally:api.k.CloseHandle(h)


def validate_observed_process(source):
    """Revalidate the observed process at issue; do not reread its snapshot."""
    pinned=source['process'];api=WindowsReadProcess();pid=W.DWORD()
    api.checked(api.u.GetWindowThreadProcessId(int(source['window_hwnd']),C.byref(pid)))
    if pid.value!=pinned['pid']:raise ValueError('PROCESS_WINDOW_PID_MISMATCH')
    handle=api.checked(api.k.OpenProcess(0x1000,False,pid.value))
    try:
        current=api.identity(handle)
        for key in ('creation_time_filetime','architecture'):
            if current[key]!=pinned[key]:raise ValueError('PROCESS_IDENTITY_CHANGED:'+key)
    finally:api.k.CloseHandle(handle)


def read_published_snapshot(config):
    c=validate_process_config(config);api=WindowsReadProcess();pid=W.DWORD()
    api.checked(api.u.GetWindowThreadProcessId(c['window_hwnd'],C.byref(pid)))
    if pid.value!=c['pid']:raise ValueError('PROCESS_WINDOW_PID_MISMATCH')
    h=api.checked(api.k.OpenProcess(READ_ACCESS,False,c['pid']))
    started=time.monotonic()
    try:
        identity=api.identity(h)
        for k in ('exe_path','creation_time_filetime','architecture'):
            left=identity[k];right=c[k]
            mismatch = str(Path(left)).casefold()!=str(Path(right)).casefold() if k=='exe_path' else left!=right
            if mismatch:
                raise ValueError('PROCESS_IDENTITY_CHANGED:'+k)
        if identity['architecture']=='x64' and C.sizeof(C.c_void_p)!=8:raise ValueError('PROCESS_READER_ARCH_INCOMPATIBLE')
        if hashlib.sha256(Path(identity['exe_path']).read_bytes()).hexdigest()!=c['exe_sha256']:
            raise ValueError('PROCESS_EXECUTABLE_HASH_MISMATCH')
        address=api.checked(api.u.GetPropW(c['window_hwnd'],c['locator_property']))
        header=api.read(h,address,HEADER.size);magic,abi,capacity,sequence,length,reserved=HEADER.unpack(header)
        l=c['layout']
        if magic.rstrip(b'\0')!=l['magic'].encode('ascii') or abi!=l['abi_version'] or capacity!=l['capacity'] or reserved!=0:
            raise ValueError('PROCESS_LAYOUT_MISMATCH')
        if sequence%2 or length>capacity or length==0:raise ValueError('PROCESS_SNAPSHOT_INCONSISTENT')
        payload=api.read(h,address+HEADER.size,length)
        if api.read(h,address,HEADER.size)!=header:raise ValueError('PROCESS_SNAPSHOT_INCONSISTENT')
        data=json.loads(payload.decode('utf-8'))
        from automation_studio.structured_state_provider import _snapshot_read_clock
        read_clock=_snapshot_read_clock()
        return dict(snapshot=data,sha256=hashlib.sha256(payload).hexdigest(),read_clock=read_clock,process_provenance=dict(
            pid=c['pid'],creation_time_filetime=c['creation_time_filetime'],executable_sha256=c['exe_sha256'],
            architecture=identity['architecture'],locator_property=c['locator_property'],layout_schema=l['schema'],
            abi_version=abi,seqlock_sequence=sequence,read_access_mask=READ_ACCESS,
            read_started_monotonic=started,read_completed_monotonic=read_clock['monotonic'],input_authority=False))
    finally:api.k.CloseHandle(h)


def _respond(raw):
    from automation_studio.external_integration import EXTERNAL_INTEGRATION_WORKER_RESULT_SCHEMA,EXTERNAL_OPERATION_INVOKE
    request=json.loads(raw.decode('utf-8'))
    response=dict(schema=EXTERNAL_INTEGRATION_WORKER_RESULT_SCHEMA,provider_id=request['provider_id'],
        adapter_id=request['adapter_id'],request_id=request['request_id'],operation=request['operation'],ok=False)
    try:
        if request['operation']!=EXTERNAL_OPERATION_INVOKE or (request['payload']['side_effect_class']!='OBSERVE' or request['payload']['capability_id']!='snapshot.read'):
            raise ValueError('PROCESS_READ_OPERATION_REQUIRED')
        result=read_published_snapshot(request['payload']['arguments']['process'])
        response.update(ok=True,result=dict(status='SUCCEEDED',structured_content=result))
    except (OSError,ValueError,KeyError,TypeError) as exc:
        response.update(error_code='AUTHORIZED_PROCESS_READ_FAILED',detail=f'{type(exc).__name__}:{exc}')
    return json.dumps(response,ensure_ascii=False,allow_nan=False).encode('utf-8')


def _main():
    if '--serve' in sys.argv[1:]:
        for request_line in sys.stdin.buffer:
            if request_line.strip():
                sys.stdout.buffer.write(_respond(request_line) + b'\n')
                sys.stdout.buffer.flush()
    else:
        sys.stdout.buffer.write(_respond(sys.stdin.buffer.read()))


if __name__=='__main__':_main()
