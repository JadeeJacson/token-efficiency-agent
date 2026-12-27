"""Per-user operating-system credential storage for API keys."""

import hashlib
import sys
from urllib.parse import urlsplit, urlunsplit


class CredentialError(RuntimeError):
    """The platform credential store could not complete an operation."""


def validate_api_key(secret):
    """Reject values that cannot safely form a Bearer header without echoing them."""
    if secret and (len(secret) > 2560 or any(ord(char) < 33 or ord(char) > 126 for char in secret)):
        raise ValueError("API Key 包含空白、非 ASCII 字符或长度超限，请检查输入")


def credential_id(name, url):
    """Bind credentials to both the profile and its exact normalized API endpoint."""
    parts = urlsplit(url.strip())
    if not parts.scheme or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("服务地址无效，无法关联密钥")
    endpoint = urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), "", ""))
    digest = hashlib.sha256((name + "\0" + endpoint).encode("utf-8")).hexdigest()
    return "ControlCode/" + digest


class UnavailableCredentialStore:
    available = False

    def get(self, name, url):
        return None

    def set(self, name, url, secret):
        raise CredentialError("此平台的系统凭据存储暂不可用")

    def delete(self, name, url):
        raise CredentialError("此平台的系统凭据存储暂不可用")


class WindowsCredentialStore:
    available = True

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        self.ctypes = ctypes

        class Credential(ctypes.Structure):
            _fields_ = [
                ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
                ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
                ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)), ("Persist", wintypes.DWORD),
                ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR),
            ]

        self.Credential = Credential
        self.win = ctypes.WinDLL("Advapi32.dll", use_last_error=True)
        self.win.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                      ctypes.POINTER(ctypes.POINTER(Credential))]
        self.win.CredReadW.restype = wintypes.BOOL
        self.win.CredWriteW.argtypes = [ctypes.POINTER(Credential), wintypes.DWORD]
        self.win.CredWriteW.restype = wintypes.BOOL
        self.win.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        self.win.CredDeleteW.restype = wintypes.BOOL
        self.win.CredFree.argtypes = [ctypes.c_void_p]
        self.win.CredFree.restype = None

    def get(self, name, url):
        pointer = self.ctypes.POINTER(self.Credential)()
        if not self.win.CredReadW(credential_id(name, url), 1, 0, self.ctypes.byref(pointer)):
            if self.ctypes.get_last_error() == 1168:  # ERROR_NOT_FOUND
                return None
            raise CredentialError("无法读取 Windows 凭据管理器")
        try:
            cred = pointer.contents
            return self.ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize).decode("utf-8")
        except UnicodeError:
            raise CredentialError("已保存的凭据格式无效") from None
        finally:
            self.win.CredFree(pointer)

    def set(self, name, url, secret):
        data = secret.encode("utf-8")
        if not data or len(data) > 2560:
            raise CredentialError("API Key 为空或超出系统凭据长度限制")
        blob = (self.ctypes.c_ubyte * len(data)).from_buffer_copy(data)
        cred = self.Credential()
        cred.Type = 1  # CRED_TYPE_GENERIC
        cred.TargetName = credential_id(name, url)
        cred.CredentialBlobSize = len(data)
        cred.CredentialBlob = self.ctypes.cast(blob, self.ctypes.POINTER(self.ctypes.c_ubyte))
        cred.Persist = 2  # CRED_PERSIST_LOCAL_MACHINE
        cred.UserName = "ControlCode"
        if not self.win.CredWriteW(self.ctypes.byref(cred), 0):
            raise CredentialError("无法写入 Windows 凭据管理器")

    def delete(self, name, url):
        if not self.win.CredDeleteW(credential_id(name, url), 1, 0):
            if self.ctypes.get_last_error() == 1168:
                return False
            raise CredentialError("无法删除 Windows 凭据")
        return True


def platform_store():
    if sys.platform == "win32":
        try:
            return WindowsCredentialStore()
        except (OSError, AttributeError):
            pass
    return UnavailableCredentialStore()


def endpoint_for(data):
    import os
    return (os.getenv(data.get("base_url_env", "")) or data.get("base_url", "")).rstrip("/")


def resolve_key(name, data, store, session_keys=None):
    """One-run input, environment, stored credential, then legacy config."""
    import os
    url = endpoint_for(data)
    identity = credential_id(name, url)
    key = (session_keys or {}).get(identity, "")
    env = data.get("api_key_env", "")
    key = key or (os.getenv(env, "") if env else "")
    if not key:
        key = store.get(name, url) or ""
    return key or data.get("api_key", "")
