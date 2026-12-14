"""Optional Chat Completions client; configuring it never sends a request."""

import argparse
import base64
import ctypes
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class ConfigurationError(ValueError):
    pass


class ServiceError(RuntimeError):
    pass


def config_path():
    directory = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / ".config")))
    return directory / "XiaziYouju" / "maas.json"


def normalize_endpoint(value):
    if not isinstance(value, str) or len(value) > 2048 or any(c.isspace() for c in value):
        raise ConfigurationError("请复制 API 示例中的 HTTPS 请求地址或 base_url。")
    try:
        parts = urlsplit(value)
        valid_port = parts.port
    except ValueError:
        raise ConfigurationError("请求地址格式无效。") from None
    if (parts.scheme != "https" or not parts.hostname or parts.username is not None
            or parts.password is not None or parts.query or parts.fragment
            or valid_port not in (None, 443)):
        raise ConfigurationError("请使用不含密钥、账号、查询参数的 HTTPS 地址（443 端口）。")
    path = parts.path.rstrip("/")
    if not path.endswith("/chat/completions"):
        path += "/chat/completions"
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


@dataclass(frozen=True)
class Configuration:
    endpoint: str
    model: str
    api_key: str = field(repr=False)

    def __post_init__(self):
        object.__setattr__(self, "endpoint", normalize_endpoint(self.endpoint))
        for value, name, maximum in ((self.model, "模型 ID", 200), (self.api_key, "API Key", 8192)):
            if (not isinstance(value, str) or not value or value != value.strip()
                    or len(value) > maximum or any(ord(c) < 32 or ord(c) == 127 for c in value)):
                raise ConfigurationError(f"请填写有效的{name}。")

    def public_status(self):
        return {"configured": True, "endpoint": self.endpoint, "model": self.model,
                "api_key_present": True, "network_used": False}


def _dpapi(data, decrypt=False):
    """Encrypt for the current Windows user, without third-party dependencies."""
    if os.name != "nt":
        raise ConfigurationError("本机加密配置需要 Windows；云端请使用环境变量配置。")

    class Blob(ctypes.Structure):
        _fields_ = [("size", ctypes.c_ulong), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    destination = Blob()
    library = ctypes.WinDLL("crypt32", use_last_error=True)
    function = getattr(library, "CryptUnprotectData" if decrypt else "CryptProtectData")
    function.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                         ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(Blob)]
    function.restype = ctypes.c_int
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(destination)):
        raise ConfigurationError("Windows 密钥加密或解密失败，请在当前账户重新配置。")
    try:
        return ctypes.string_at(destination.data, destination.size)
    finally:
        release = ctypes.WinDLL("kernel32", use_last_error=True).LocalFree
        release.argtypes = [ctypes.c_void_p]
        release.restype = ctypes.c_void_p
        release(ctypes.cast(destination.data, ctypes.c_void_p))


def save_config(configuration, path=None):
    path = Path(path) if path is not None else config_path()
    protected = base64.b64encode(_dpapi(configuration.api_key.encode("utf-8"))).decode("ascii")
    contents = {"schema": "xiazi-maas-config-v1", "endpoint": configuration.endpoint,
                "model": configuration.model, "key_protected": protected}
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".maas-", suffix=".tmp", delete=False) as file:
            pending = Path(file.name)
            json.dump(contents, file, ensure_ascii=False, indent=2)
            file.write("\n")
        os.replace(pending, path)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def load_config(path=None, environ=None):
    environment = os.environ if environ is None else environ
    names = ("XIAZI_MAAS_URL", "XIAZI_MAAS_MODEL", "XIAZI_MAAS_API_KEY")
    values = [environment.get(name, "") for name in names]
    if any(values):
        if not all(values):
            raise ConfigurationError("环境变量配置不完整：URL、MODEL、API_KEY 三项需同时设置。")
        return Configuration(*values)
    path = Path(path) if path is not None else config_path()
    if not path.exists():
        raise ConfigurationError("尚未配置，请运行配置窗口并粘贴接口地址、模型 ID 和密钥。")
    try:
        if path.stat().st_size > 65536:
            raise ValueError()
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("schema") != "xiazi-maas-config-v1":
            raise ValueError()
        key = _dpapi(base64.b64decode(data["key_protected"], validate=True), decrypt=True).decode("utf-8")
        return Configuration(data["endpoint"], data["model"], key)
    except (ValueError, KeyError, TypeError, UnicodeError, OSError):
        raise ConfigurationError("本机配置无法读取，请在当前 Windows 账户重新保存。") from None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, file, code, message, headers, new_url):
        return None


class MaaSClient:
    def __init__(self, configuration, opener=None):
        self.configuration = configuration
        self.opener = opener if opener is not None else build_opener(_NoRedirect())

    def complete(self, messages, max_tokens=128):
        text_size, image_size, image_count = 0, 0, 0
        if not isinstance(messages, list) or not 1 <= len(messages) <= 20:
            raise ValueError("messages 必须包含1至20条消息。")
        for row in messages:
            if not isinstance(row, dict) or row.get('role') not in {'system', 'user', 'assistant'}:
                raise ValueError('消息角色无效。')
            content = row.get('content')
            if isinstance(content, str) and content:
                text_size += len(content)
                continue
            if row['role'] != 'user' or not isinstance(content, list) or not 1 <= len(content) <= 9:
                raise ValueError('消息需包含文字或用户图片。')
            for part in content:
                if not isinstance(part, dict):
                    raise ValueError('图片消息格式无效。')
                if part.get('type') == 'text' and isinstance(part.get('text'), str) and part['text']:
                    text_size += len(part['text'])
                elif part.get('type') == 'image_url' and isinstance(part.get('image_url'), dict):
                    url = part['image_url'].get('url')
                    if not isinstance(url, str) or not url.startswith(('data:image/jpeg;base64,', 'data:image/png;base64,')):
                        raise ValueError('仅支持本次上传的PNG/JPEG图片，不接受远程图片地址。')
                    encoded = url.split(',', 1)[1]
                    if not encoded or len(encoded) > 2 * 1024 * 1024:
                        raise ValueError('云端单张图片超过大小限制。')
                    try:
                        raw = base64.b64decode(encoded, validate=True)
                    except ValueError:
                        raise ValueError('图片编码无效。') from None
                    if not raw.startswith((b'\xff\xd8\xff', b'\x89PNG\r\n\x1a\n')):
                        raise ValueError('图片内容不是PNG或JPEG。')
                    image_size += len(encoded); image_count += 1
                else:
                    raise ValueError('不支持的消息内容。')
        if text_size > 24000 or image_size > 4 * 1024 * 1024 or image_count > 4:
            raise ValueError('本批文字或图片过多，请分批处理。')
        # Cited study answers include paragraph-level quotes as well as prose.
        token_limit = 4096
        if type(max_tokens) is not int or not 1 <= max_tokens <= token_limit:
            raise ValueError(f'max_tokens 必须在 1 至 {token_limit} 之间。')
        configuration = self.configuration
        parameters = {"model": configuration.model, "messages": messages,
                      "max_tokens": max_tokens, "stream": False}
        if image_count and configuration.model.lower().startswith('deepseek-v4'):
            parameters['thinking'] = {'type': 'disabled'}
        body = json.dumps(parameters, ensure_ascii=False).encode("utf-8")
        request = Request(configuration.endpoint, data=body, method="POST", headers={
            "Authorization": "Bearer " + configuration.api_key,
            "Content-Type": "application/json", "Accept": "application/json"})
        try:
            with self.opener.open(request, timeout=60 if image_count else 30) as response:
                raw = response.read(262145)
            if len(raw) > 262144:
                raise ServiceError("模型响应超过允许大小。")
            payload = json.loads(raw)
            answer = payload["choices"][0]["message"]["content"]
            if not isinstance(answer, str) or not answer.strip():
                raise ValueError()
            usage = payload.get("usage", {})
            usage = ({name: count for name, count in usage.items()
                      if name in {"prompt_tokens", "completion_tokens", "total_tokens"}
                      and type(count) is int and count >= 0} if isinstance(usage, dict) else {})
            return {"content": answer, "usage": usage, "model": configuration.model,
                    "external_network_used": True}
        except HTTPError as error:
            # Never display a server error body: it may echo request credentials.
            code = error.code
            error.close()
            hints = {400: "请核对当前模型是否支持图片输入及调用参数。", 401: "请检查密钥是否正确。", 403: "请检查密钥的模型权限和服务开通状态。",
                     404: "请核对接口地址及模型 ID。", 429: "请检查额度或稍后手动重试。"}
            raise ServiceError(f"模型服务返回 HTTP {code}。" + hints.get(code, "请在控制台核对服务状态。")) from None
        except (URLError, TimeoutError, OSError):
            raise ServiceError("模型服务连接失败或超时；未自动重试。") from None
        except (ValueError, KeyError, IndexError, TypeError):
            raise ServiceError("未收到兼容的 Chat Completions 文本响应，请核对调用示例。") from None


def configure_window():
    import tkinter as tk
    from tkinter import messagebox, ttk

    root = tk.Tk()
    root.title("夏字有据 · 华为云 MaaS 配置")
    root.geometry("760x430")
    root.resizable(False, False)
    panel = ttk.Frame(root, padding=24)
    panel.pack(fill="both", expand=True)
    ttk.Label(panel, text="粘贴华为云 API 调用示例中的信息", font=("Microsoft YaHei UI", 15)).pack(anchor="w")
    ttk.Label(panel, text="保存仅写入本机加密配置，不调用付费接口。密钥不用发到聊天中。", wraplength=690).pack(anchor="w", pady=(8, 16))
    variables = [tk.StringVar() for _ in range(3)]
    for index, label in enumerate(("请求完整地址或 base_url", "模型 ID（复制示例中 model 的值）", "API Key（仅在本机填写）")):
        ttk.Label(panel, text=label).pack(anchor="w", pady=(5, 3))
        ttk.Entry(panel, textvariable=variables[index], show="*" if index == 2 else "").pack(fill="x")
    try:
        existing = load_config(environ={})
        variables[0].set(existing.endpoint)
        variables[1].set(existing.model)
    except ConfigurationError:
        existing = None
    status = tk.StringVar(value="已有密钥时可留空以保留；首次配置请填写全部三项。" if existing else "首次配置请填写全部三项。")
    ttk.Label(panel, textvariable=status, wraplength=690).pack(anchor="w", pady=(12, 6))

    def save():
        nonlocal existing
        try:
            endpoint, model, key = (variable.get().strip() for variable in variables)
            if not key and existing is not None:
                key = existing.api_key
            configuration = Configuration(endpoint, model, key)
            save_config(configuration)
            existing = configuration
        except ConfigurationError as error:
            messagebox.showerror("请检查配置", str(error), parent=root)
            return
        except OSError:
            messagebox.showerror("保存失败", "无法写入本机配置目录，请检查磁盘空间或目录权限。", parent=root)
            return
        variables[2].set("")
        status.set("已保存到当前 Windows 账户的加密配置；尚未调用 API。")
        messagebox.showinfo("保存成功", "已保存本机配置，未调用 API。\n\n下一步可手动运行一次最小连接测试。", parent=root)

    buttons = ttk.Frame(panel)
    buttons.pack(fill="x", pady=(8, 0))
    ttk.Button(buttons, text="关闭", command=root.destroy).pack(side="right")
    ttk.Button(buttons, text="保存到本机（不调用 API）", command=save).pack(side="right", padx=8)
    root.mainloop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--configure", action="store_true", help="Open local configuration window; no network")
    action.add_argument("--status", action="store_true", help="Check configuration without displaying secrets or using network")
    action.add_argument("--test", action="store_true", help="Send ONE billable text request, max_tokens=32, no retries")
    args = parser.parse_args()
    try:
        if args.configure:
            configure_window()
        elif args.status:
            print(json.dumps(load_config().public_status(), ensure_ascii=False))
        else:
            result = MaaSClient(load_config()).complete([{"role": "user", "content": "请只回复OK。"}], max_tokens=32)
            print(json.dumps({"connected": True, "model": result["model"], "usage": result["usage"],
                              "response_text_present": bool(result["content"].strip()),
                              "request_count": 1, "ocr_accuracy_evaluated": False}, ensure_ascii=False))
    except (ConfigurationError, ServiceError) as error:
        print(json.dumps({"status": "not_ready", "message": str(error)}, ensure_ascii=False))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
