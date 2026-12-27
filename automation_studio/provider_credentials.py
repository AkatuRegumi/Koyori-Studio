"""Current-user Windows credentials, bound to a Provider and official endpoint.

The UI can query presence, write or delete. The Provider Host reads the secret
for an allowlisted worker or a connection test against the same official endpoint.
"""
import ctypes
from ctypes import wintypes
from hashlib import sha256
import os

DEEPSEEK_PROVIDER = "provider.deepseek.api"
DEEPSEEK_ENDPOINT = "https://api.deepseek.com"
DEEPSEEK_ENV = "DEEPSEEK_API_KEY"
OPENAI_PROVIDER = "openai"
OPENAI_ENDPOINT = "https://api.openai.com/v1"
OPENAI_ENV = "OPENAI_API_KEY"
OPENAI_COMPATIBLE_CREDENTIALS = {
    OPENAI_PROVIDER: (OPENAI_ENDPOINT, OPENAI_ENV),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY"),
    "dashscope": ("https://dashscope.aliyuncs.com/compatible-mode/v1", "DASHSCOPE_API_KEY"),
}


def canonical_credential_endpoint(provider_id, endpoint):
    if provider_id in OPENAI_COMPATIBLE_CREDENTIALS:
        approved, _ = OPENAI_COMPATIBLE_CREDENTIALS[provider_id]
        if endpoint in (approved, approved + "/"):
            return approved
    if provider_id != DEEPSEEK_PROVIDER or endpoint not in {
        DEEPSEEK_ENDPOINT, DEEPSEEK_ENDPOINT + "/", DEEPSEEK_ENDPOINT + "/v1",
    }:
        raise ValueError("PROVIDER_CREDENTIAL_ENDPOINT_NOT_APPROVED")
    return DEEPSEEK_ENDPOINT


class _Credential(ctypes.Structure):
    _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)), ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]


class WindowsProviderCredentialStore:
    def __init__(self, *, namespace="Koyori/BrainProvider"):
        self.namespace = namespace

    def _target(self, provider_id, endpoint):
        endpoint = canonical_credential_endpoint(provider_id, endpoint)
        return self.namespace + "/" + provider_id + "/" + sha256(endpoint.encode()).hexdigest()

    @staticmethod
    def _api():
        if os.name != "nt":
            raise RuntimeError("WINDOWS_CREDENTIAL_MANAGER_REQUIRED")
        api = ctypes.WinDLL("advapi32", use_last_error=True)
        api.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
            ctypes.POINTER(ctypes.POINTER(_Credential))]
        api.CredReadW.restype = wintypes.BOOL
        api.CredWriteW.argtypes = [ctypes.POINTER(_Credential), wintypes.DWORD]
        api.CredWriteW.restype = wintypes.BOOL
        api.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        api.CredDeleteW.restype = wintypes.BOOL
        api.CredFree.argtypes = [ctypes.c_void_p]
        api.CredFree.restype = None
        return api

    def _fetch(self, provider_id, endpoint, *, presence_only):
        target = self._target(provider_id, endpoint)
        api = self._api()
        value = ctypes.POINTER(_Credential)()
        if not api.CredReadW(target, 1, 0, ctypes.byref(value)):
            code = ctypes.get_last_error()
            if code == 1168:
                return False if presence_only else None
            raise RuntimeError(f"CREDENTIAL_READ_FAILED:{code}")
        try:
            if presence_only:
                return value.contents.CredentialBlobSize > 0
            return ctypes.string_at(value.contents.CredentialBlob,
                value.contents.CredentialBlobSize).decode("utf8")
        finally:
            api.CredFree(value)

    def exists(self, provider_id, endpoint):
        return self._fetch(provider_id, endpoint, presence_only=True)

    def read(self, provider_id, endpoint):
        return self._fetch(provider_id, endpoint, presence_only=False)

    def save(self, provider_id, endpoint, secret):
        target = self._target(provider_id, endpoint)
        raw = secret.strip().encode("utf8")
        if not 1 <= len(raw) <= 2560 or b"\x00" in raw:
            raise ValueError("CREDENTIAL_VALUE_INVALID")
        blob = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
        value = _Credential(Type=1, TargetName=target, UserName=provider_id,
            CredentialBlobSize=len(raw), CredentialBlob=blob, Persist=2)
        try:
            if not self._api().CredWriteW(ctypes.byref(value), 0):
                raise RuntimeError(f"CREDENTIAL_WRITE_FAILED:{ctypes.get_last_error()}")
        finally:
            ctypes.memset(blob, 0, len(blob))

    def delete(self, provider_id, endpoint):
        target = self._target(provider_id, endpoint)
        if not self._api().CredDeleteW(target, 1, 0):
            code = ctypes.get_last_error()
            if code != 1168:
                raise RuntimeError(f"CREDENTIAL_DELETE_FAILED:{code}")
