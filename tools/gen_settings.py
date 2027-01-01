"""生图设置：来源与模型、登录凭证，以及 UPdream、TapNow、自定义 API 的连接。

只用标准库，`studio` 不需要安装 numpy 等依赖也能运行。
设置放在 ~/.live-wallpaper（可用 LIVE_WALLPAPER_HOME 指定）：
  config.json       来源、模型等，不含任何秘密
  credentials.json  TapNow 登录凭证与自定义 API 的 Key，仅当前用户可读
UPdream 的 Key 不由这里保存，经标准输入交给 updream 命令行。
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple
from urllib.parse import urlencode, urljoin, urlsplit

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]

PROVIDERS = ("updream", "tapnow", "api")
RESOLUTIONS = ("512P", "1K", "1.5K", "2K", "3K", "4K", "8K")
UPDREAM_MIN_VERSION = (0, 2, 0)
TAPNOW_MCP = "https://platform.tapnow.ai/mcp"
TAPNOW_ISSUER = "https://oauth.tapnow.ai"
TAPNOW_SCOPE = "mcp.tools.read mcp.tools.invoke"
MCP_VERSION = "2025-03-26"
LOGIN_SECONDS = 600
MAX_REPLY = 16 * 1024 * 1024
MAX_IMAGE = 64 * 1024 * 1024
USER_AGENT = "live-wallpaper-workflow"

DEFAULTS: Dict[str, Any] = {
    "provider": None,
    "updream": {"cliPath": "", "projectId": "", "projectName": "", "model": "", "resolution": "2K"},
    "tapnow": {"model": "", "resolution": "2K"},
    "api": {"baseUrl": "", "model": "", "resolution": "2K"},
}


class GenError(Exception):
    """可以直接给用户看的错误。status 供本机服务作为 HTTP 状态码。"""

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.data: Dict[str, Any] = {}  # 命令行随错误返回的任务状态，不显示


def clean_text(value: Any, limit: int = 300) -> str:
    """来自外部的文字：去掉控制字符、密钥、网址和用户目录后才显示。"""
    if not isinstance(value, str):
        return ""
    text = re.sub(r"[\x00-\x1f\x7f\s]+", " ", value).strip()
    text = re.sub(r"https?://[^\s\"'<>，。；（）]+", "[地址]", text)
    text = re.sub(r"(?i)\bbearer\s+\S+", "[凭证]", text)
    text = re.sub(r"\bsk-[A-Za-z0-9_.*-]+", "sk-***", text)
    home = str(Path.home())
    if len(home) > 1:
        text = text.replace(home, "~")
    return text[:limit].strip()


def origin_of(url: str) -> str:
    parts = urlsplit(url)
    port = parts.port or {"https": 443, "http": 80}.get(parts.scheme, 0)
    return f"{parts.scheme}://{(parts.hostname or '').lower()}:{port}"


# ---------------------------------------------------------------------------
# 网络
# ---------------------------------------------------------------------------


_LOOPBACK = ("127.0.0.1", "localhost", "::1")
# 常见代理软件会把域名解析到这一段保留地址，再由代理转发，因此视为可用。
_PROXY_RANGE = ipaddress.ip_network("198.18.0.0/15")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class Net:
    """HTTP 请求。不自动跟随重定向，避免把凭证带到别的主机。

    trusted 列出免去“https 公网地址”检查的来源，仅供测试指向本机假服务。
    """

    def __init__(self, trusted: Sequence[str] = ()) -> None:
        self.trusted = {origin_of(item) for item in trusted}

    def require_public(self, url: str, what: str) -> None:
        try:
            parts, origin = urlsplit(url), origin_of(url)
        except ValueError:
            raise GenError("BAD_URL", f"{what}的地址无效。", 502) from None
        if origin in self.trusted:
            return
        host = parts.hostname or ""
        if parts.scheme != "https" or not host or parts.username is not None or parts.password is not None:
            raise GenError("BAD_URL", f"{what}的地址不是有效的 https 地址。", 502)
        if urllib.request.getproxies().get("https"):
            # 由代理解析域名，本机查到的结果没有意义；直接写 IP 的仍然要检查。
            with contextlib.suppress(ValueError):
                self._require_global(ipaddress.ip_address(host), what)
            return
        try:
            found = {item[4][0] for item in socket.getaddrinfo(host, parts.port or 443, type=socket.SOCK_STREAM)}
        except OSError:
            raise GenError("NETWORK_ERROR", f"连接不到{what}，请检查网络。", 502) from None
        for address in found:
            self._require_global(ipaddress.ip_address(address.split("%")[0]), what)

    @staticmethod
    def _require_global(address: Any, what: str) -> None:
        address = getattr(address, "ipv4_mapped", None) or address
        if address.version == 4 and address in _PROXY_RANGE:
            return
        if not address.is_global or address.is_multicast:
            raise GenError("BAD_URL", f"{what}的地址指向本机或内网，已停止。", 502)

    def send(
        self,
        method: str,
        url: str,
        *,
        headers: Optional[Dict[str, str]] = None,
        body: Optional[bytes] = None,
        timeout: float = 30,
        limit: int = MAX_REPLY,
        what: str = "服务",
    ) -> Tuple[int, Dict[str, str], bytes]:
        request = urllib.request.Request(url, data=body, method=method, headers={"User-Agent": USER_AGENT, **(headers or {})})
        handlers: List[Any] = [_NoRedirect()]
        if (urlsplit(url).hostname or "") in _LOOPBACK:
            handlers.append(urllib.request.ProxyHandler({}))
        deadline = time.monotonic() + timeout
        try:
            try:
                response = urllib.request.build_opener(*handlers).open(request, timeout=timeout)
            except urllib.error.HTTPError as error:
                response = error
            with response:
                chunks, size = [], 0
                while True:
                    chunk = response.read(65536)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > limit:
                        raise GenError("TOO_LARGE", f"{what}返回的内容过大。", 502)
                    if time.monotonic() > deadline:
                        raise GenError("TIMEOUT", f"等待{what}超时。", 504)
                    chunks.append(chunk)
                return response.status, {k.lower(): v for k, v in response.headers.items()}, b"".join(chunks)
        except (socket.timeout, TimeoutError):
            raise GenError("TIMEOUT", f"等待{what}超时。", 504) from None
        except urllib.error.URLError as error:
            if isinstance(error.reason, (socket.timeout, TimeoutError)):
                raise GenError("TIMEOUT", f"等待{what}超时。", 504) from None
            raise GenError("NETWORK_ERROR", f"连接不到{what}，请检查网络。", 502) from None
        except (OSError, ValueError):
            raise GenError("NETWORK_ERROR", f"与{what}的连接中断。", 502) from None
        except Exception as error:  # http.client 的各种协议错误
            if isinstance(error, GenError):
                raise
            raise GenError("NETWORK_ERROR", f"{what}的回应无法读取。", 502) from None

    def download(self, url: str, what: str = "生成结果") -> bytes:
        """下载图片：不带任何凭证，每次跳转都重新检查地址。"""
        for _ in range(4):
            self.require_public(url, what)
            status, headers, data = self.send("GET", url, timeout=180, limit=MAX_IMAGE, what=what)
            if status in (301, 302, 303, 307, 308) and headers.get("location"):
                url = urljoin(url, headers["location"])
                continue
            if status != 200 or not data:
                raise GenError("DOWNLOAD_FAILED", f"{what}下载失败（HTTP {status}）。", 502)
            return data
        raise GenError("DOWNLOAD_FAILED", f"{what}跳转次数过多。", 502)


def _json(data: bytes, what: str) -> Any:
    try:
        return json.loads(data)
    except (ValueError, RecursionError):
        raise GenError("BAD_REPLY", f"{what}返回了无法读取的内容。", 502) from None


# ---------------------------------------------------------------------------
# 设置与凭证
# ---------------------------------------------------------------------------


def settings_home() -> Path:
    configured = os.environ.get("LIVE_WALLPAPER_HOME")
    return Path(configured).expanduser() if configured else Path.home() / ".live-wallpaper"


class Store:
    """两个 JSON 文件。每次修改都先加锁重读，studio 与命令行可以同时运行。"""

    def __init__(self, home: Optional[Path] = None) -> None:
        self.home = Path(home) if home else settings_home()
        self._thread_lock = threading.RLock()
        self._depth = 0

    @contextlib.contextmanager
    def lock(self) -> Iterator[None]:
        with self._thread_lock:
            if self._depth:
                yield
                return
            self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
            with contextlib.suppress(OSError):
                self.home.chmod(0o700)
            handle = os.open(str(self.home / ".lock"), os.O_RDWR | os.O_CREAT, 0o600)
            try:
                if fcntl:
                    fcntl.flock(handle, fcntl.LOCK_EX)
                self._depth += 1
                try:
                    yield
                finally:
                    self._depth -= 1
            finally:
                os.close(handle)

    def _read(self, name: str) -> Dict[str, Any]:
        try:
            data = json.loads((self.home / name).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            raise GenError("BAD_SETTINGS", f"无法读取设置文件 {name}，请检查或移走它后重试。", 500) from None
        return data if isinstance(data, dict) else {}

    def _write(self, name: str, data: Dict[str, Any]) -> None:
        handle, temporary = tempfile.mkstemp(prefix="." + name, dir=str(self.home))  # 建立时即为 0600
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2)
            os.replace(temporary, str(self.home / name))
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(temporary)
            raise

    def config(self) -> Dict[str, Any]:
        saved = self._read("config.json")
        config: Dict[str, Any] = {"provider": saved.get("provider") if saved.get("provider") in PROVIDERS else None}
        for name in PROVIDERS:
            part = saved.get(name) if isinstance(saved.get(name), dict) else {}
            config[name] = {k: part[k] if isinstance(part.get(k), str) else v for k, v in DEFAULTS[name].items()}
        return config

    def credentials(self) -> Dict[str, Any]:
        return self._read("credentials.json")

    def save_credentials(self, data: Dict[str, Any]) -> None:
        self._write("credentials.json", data)

    def update(self, patch: Any) -> Dict[str, Any]:
        """局部更新设置。未知字段一律拒绝。"""
        if not isinstance(patch, dict):
            raise GenError("INVALID_ARGUMENT", "设置内容无效。")
        with self.lock():
            config = self.config()
            for name, value in patch.items():
                if name == "provider":
                    if value not in PROVIDERS:
                        raise GenError("INVALID_ARGUMENT", "不支持这个生图来源。")
                    config["provider"] = value
                    continue
                if name not in PROVIDERS or not isinstance(value, dict):
                    raise GenError("INVALID_ARGUMENT", f"未知的设置：{clean_text(str(name), 40)}。")
                for key, item in value.items():
                    if key not in DEFAULTS[name]:
                        raise GenError("INVALID_ARGUMENT", f"未知的设置：{name}.{clean_text(str(key), 40)}。")
                    config[name][key] = _checked_field(name, key, item)
            base = config["api"]["baseUrl"]
            credentials = self.credentials()
            bound = credentials.get("api")
            # Key 只属于保存它时的那个主机，换了主机就清除。
            if isinstance(bound, dict) and (not base or bound.get("origin") != origin_of(base)):
                credentials.pop("api")
                self.save_credentials(credentials)
            self._write("config.json", config)
            return config

    def set_api_key(self, key: Any) -> None:
        if not isinstance(key, str) or len(key) > 4096 or re.search(r"[^\x21-\x7e]", key):
            raise GenError("INVALID_ARGUMENT", "API Key 格式无效，请重新复制。")
        with self.lock():
            credentials = self.credentials()
            base = self.config()["api"]["baseUrl"]
            if key:
                if not base:
                    raise GenError("INVALID_ARGUMENT", "请先填写接口地址。")
                credentials["api"] = {"key": key, "origin": origin_of(base)}
            else:
                credentials.pop("api", None)
            self.save_credentials(credentials)

    def api_key(self) -> str:
        bound, base = self.credentials().get("api"), self.config()["api"]["baseUrl"]
        if isinstance(bound, dict) and base and bound.get("origin") == origin_of(base):
            return str(bound.get("key") or "")
        return ""


def _checked_field(provider: str, key: str, value: Any) -> str:
    if not isinstance(value, str) or len(value) > 2048 or re.search(r"[\x00-\x1f\x7f]", value):
        raise GenError("INVALID_ARGUMENT", "设置内容无效。")
    value = value.strip()
    if key == "cliPath" and value:
        path = Path(value).expanduser()
        if path.name.lower() not in ("updream", "updream.exe"):
            raise GenError("INVALID_ARGUMENT", "请填写 updream 命令行文件的完整路径，文件名应为 updream。")
        if not path.is_absolute() or not path.is_file() or not os.access(str(path), os.X_OK):
            raise GenError("INVALID_ARGUMENT", "这个位置没有可以运行的 updream。")
        return str(path)
    if key == "projectId" and value and not re.fullmatch(r"[0-9]{1,24}", value):
        raise GenError("INVALID_ARGUMENT", "项目编号无效。")
    if key == "projectName":
        return value[:200]
    if key == "model" and value and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/@-]{0,199}", value):
        raise GenError("INVALID_ARGUMENT", "模型名称无效。")
    if key == "resolution" and value.upper() not in RESOLUTIONS:
        raise GenError("INVALID_ARGUMENT", "不支持这个分辨率。")
    if key == "resolution":
        return value.upper()
    if key == "baseUrl" and value:
        return _checked_base_url(value)
    return value


def _checked_base_url(value: str) -> str:
    try:
        parts = urlsplit(value)
        parts.port  # noqa: B018 端口无效时在这里报错
    except ValueError:
        raise GenError("INVALID_ARGUMENT", "接口地址无效。") from None
    host = parts.hostname or ""
    if not host or parts.username is not None or parts.password is not None or "?" in value or "#" in value or " " in value:
        raise GenError("INVALID_ARGUMENT", "接口地址无效，请填写类似 https://api.openai.com/v1 的地址。")
    if parts.scheme != "https" and not (parts.scheme == "http" and host in _LOOPBACK):
        raise GenError("INVALID_ARGUMENT", "接口地址必须以 https:// 开头，只有本机地址可以用 http://。")
    return value.rstrip("/")


# ---------------------------------------------------------------------------
# UPdream：本机命令行
# ---------------------------------------------------------------------------


_UPDREAM_ERRORS = {
    "AUTH_INVALID": (401, "UPdream 没有登录，或 API Key 已失效。"),
    "INVALID_ARGUMENT": (400, "UPdream 没有接受这些参数。"),
    "INSUFFICIENT_CREDIT": (402, "UPdream 积分或模型额度不足。"),
    "PERMISSION_DENIED": (403, "当前 UPdream 账号没有这个权限，或会员等级不足。"),
    "NOT_FOUND": (404, "找不到 UPdream 的项目、任务或模型。"),
    "CONFLICT": (409, "UPdream 提示这次提交与之前的冲突。"),
    "NETWORK_ERROR": (502, "现在连接不到 UPdream。"),
    "UPSTREAM_ERROR": (502, "UPdream 服务暂时出错。"),
    "TASK_TIMEOUT": (504, "UPdream 任务仍在处理。"),
    "INTERRUPTED": (502, "UPdream 命令被中断。"),
    "UPGRADE_REQUIRED": (503, "UPdream 不再支持当前的命令行版本，请先升级。"),
}


class Updream:
    def __init__(self, store: Store) -> None:
        self.store = store

    def path(self) -> Optional[str]:
        configured = self.store.config()["updream"]["cliPath"]
        if configured:
            return configured if os.access(configured, os.X_OK) else None
        return shutil.which("updream") or shutil.which(str(Path.home() / ".local" / "bin" / "updream"))

    def _start(self, args: Sequence[str], stdin: Optional[str], timeout: float) -> Tuple[int, str]:
        binary = self.path()
        if not binary:
            raise GenError("NOT_INSTALLED", "没有找到 updream，请先安装，或在设置中填写它的位置。", 503)
        try:
            done = subprocess.run(
                [binary, *args], input=(stdin or "").encode("utf-8"), stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, timeout=timeout, check=False,
            )
        except subprocess.TimeoutExpired:
            raise GenError("NETWORK_ERROR", "等待 UPdream 超时。", 504) from None
        except OSError:
            raise GenError("NOT_INSTALLED", "无法启动 updream，请检查它的位置。", 503) from None
        return done.returncode, done.stdout.decode("utf-8", "replace")

    def run(self, *args: str, stdin: Optional[str] = None, timeout: float = 60) -> Dict[str, Any]:
        """运行一条命令并读取它的 JSON 信封。"""
        _, output = self._start(args, stdin, timeout)
        envelope: Any = None
        with contextlib.suppress(ValueError, RecursionError):
            envelope = json.loads(output)
        if not isinstance(envelope, dict) or envelope.get("schema") != "updream.cli/v1":
            raise GenError("BAD_REPLY", "updream 返回了无法读取的结果。", 502)
        data = envelope.get("data")
        if envelope.get("ok") is True and isinstance(data, dict):
            return data
        error = envelope.get("error") if isinstance(envelope.get("error"), dict) else {}
        code = str(error.get("code") or "")
        if code not in _UPDREAM_ERRORS:
            raise GenError("BAD_REPLY", "updream 返回了无法确认的错误。", 502)
        status, text = _UPDREAM_ERRORS[code]
        if code in ("INVALID_ARGUMENT", "PERMISSION_DENIED", "INSUFFICIENT_CREDIT", "CONFLICT", "NOT_FOUND"):
            detail = clean_text(error.get("message"))
            if detail:
                text += f"原因：{detail}"
        failure = GenError(code, text, status)
        for extra in (data, error.get("data")):
            if isinstance(extra, dict):
                failure.data.update(extra)
        raise failure

    def read(self, *args: str) -> Dict[str, Any]:
        """只读查询：每次最多等 10 秒，连接失败时重试一次。上传和生成不能用它。"""
        args += ("--timeout-http=10s",)
        try:
            return self.run(*args)
        except GenError as error:
            if error.code != "NETWORK_ERROR":
                raise
            return self.run(*args)

    def check(self) -> Dict[str, Any]:
        result: Dict[str, Any] = {
            "installed": False, "version": "", "outdated": False, "authenticated": None,
            "code": None, "message": "", "colorActive": False,
        }
        if not self.path():
            return {**result, "code": "NOT_INSTALLED", "message": "没有找到 updream。"}
        try:
            _, output = self._start(["--version"], None, 20)
        except GenError as error:
            return {**result, "code": error.code, "message": str(error)}
        found = re.search(r"(\d+)\.(\d+)\.(\d+)", output)
        if not found:
            return {**result, "code": "BAD_REPLY", "message": "这个文件不是 updream 命令行。"}
        result.update(installed=True, version=found.group(0),
                      outdated=tuple(int(x) for x in found.groups()) < UPDREAM_MIN_VERSION)
        result["colorActive"] = self.color_active()
        try:
            self.read("auth", "status")
            result["authenticated"] = True
        except GenError as error:
            # 连接不到时不能当作没有登录。
            result["authenticated"] = False if error.code == "AUTH_INVALID" else None
            result["code"], result["message"] = error.code, str(error)
        return result

    def color_active(self) -> bool:
        """预发染色（debug color）生效时，请求会打到测试环境。"""
        if os.environ.get("UPDREAM_COLOR"):
            return True
        try:
            return bool(self.run("debug", "color", timeout=20).get("color"))
        except GenError:
            return False  # 旧版没有这个命令

    def login(self, key: Any) -> Dict[str, Any]:
        if not isinstance(key, str) or not re.fullmatch(r"sk-[A-Za-z0-9_-]{8,512}", key):
            raise GenError("INVALID_ARGUMENT", "API Key 应以 sk- 开头，请从 UPdream 网页重新复制。")
        try:
            self.run("auth", "login", "--api-key", "-", stdin=key)
        except GenError as error:
            if error.code == "AUTH_INVALID":
                raise GenError(error.code, "UPdream 没有接受这个 API Key，请检查是否复制完整。", 401) from None
            raise
        return self.check()

    def projects(self) -> List[Dict[str, str]]:
        found: List[Dict[str, str]] = []
        for page in range(1, 11):  # 每页 100 个，最多列 1000 个
            rows = self.read("project", "list", f"--page={page}", "--size=100").get("projects")
            rows = rows if isinstance(rows, list) else []
            for row in rows:
                # 团队项目需要另外指定团队，这里只列个人空间的项目。
                if isinstance(row, dict) and re.fullmatch(r"[0-9]{1,24}", str(row.get("project_id"))) and str(row.get("team_id") or "0") == "0":
                    found.append({"id": str(row["project_id"]), "name": str(row.get("name") or row["project_id"])[:200]})
            if len(rows) < 100:
                break
        return found

    def models(self) -> List[Dict[str, Any]]:
        rows = self.read("model", "list", "--type", "image").get("models")
        if not isinstance(rows, list):
            raise GenError("BAD_REPLY", "UPdream 没有返回模型清单。", 502)
        return [{
            "id": row["value"], "name": str(row.get("label") or row["value"]),
            "transparent": row.get("supports_transparency") is True,
            "resolutions": _sizes(row.get("resolutions")), "note": "",
        } for row in rows if isinstance(row, dict) and isinstance(row.get("value"), str)]


def _strings(value: Any) -> List[str]:
    return [x for x in value if isinstance(x, str)] if isinstance(value, list) else []


# ---------------------------------------------------------------------------
# TapNow：官方远程 MCP，OAuth 登录
# ---------------------------------------------------------------------------


_TAPNOW_ERRORS = {
    "billing.insufficient_balance": "TapNow 余额不足。",
    "billing.plan_required": "这个模型需要 TapNow 付费方案。",
    "billing.budget_exceeded": "报价超过预算。",
    "common.invalid_input": "TapNow 没有接受这些参数。",
    "common.rate_limited": "TapNow 限制了请求次数，请稍后再试。",
    "common.unavailable": "TapNow 暂时不可用，请稍后再试。",
    "capability.not_found": "TapNow 没有这个模型，或没有对你的账号开放，请重新选择。",
    "auth.insufficient_scope": "当前 TapNow 授权没有这个权限。",
    "org.blocked": "TapNow 团队被停用，请联系 TapNow。",
    "task.not_found": "TapNow 找不到这个任务。",
    "task.backend_busy": "TapNow 正忙，没有开始生成，请稍后再试。",
    "idempotency.key_reused": "TapNow 提示这个提交编号已用于另一次请求。",
}


class ToolError(GenError):
    """TapNow 明确回复的错误。remote 是 TapNow 的错误代码，可能为空。"""

    def __init__(self, text: str) -> None:
        self.remote = ""
        detail = text
        with contextlib.suppress(ValueError):
            problem = json.loads(text)
            if isinstance(problem, dict):
                self.remote = str(problem.get("code") or "")
                detail = str(problem.get("detail") or "")
        detail = clean_text(detail)
        super().__init__("TOOL_ERROR", _TAPNOW_ERRORS.get(self.remote, "TapNow 没有接受请求。") + (f"原因：{detail}" if detail else ""))


class TapNow:
    def __init__(self, store: Store, net: Optional[Net] = None, endpoint: str = TAPNOW_MCP, issuer: str = TAPNOW_ISSUER) -> None:
        self.store, self.net, self.endpoint, self.issuer = store, net or Net(), endpoint, issuer
        self._pending: Optional[Dict[str, Any]] = None
        self._lock = threading.Lock()
        self._calling = threading.RLock()
        self._session: Optional[str] = None
        self._ready = False
        self._next_id = 0
        self.login_error: Optional[str] = None

    # ---- 登录 ----
    def connected(self) -> bool:
        return bool(self._tokens().get("access_token"))

    def _tokens(self) -> Dict[str, Any]:
        saved = self.store.credentials().get("tapnow")
        tokens = saved.get("tokens") if isinstance(saved, dict) else None
        return tokens if isinstance(tokens, dict) else {}

    def login_pending(self) -> bool:
        with self._lock:
            return bool(self._pending and self._pending["until"] > time.time())

    def _own(self, url: Any) -> str:
        """授权服务的各个地址都必须在 TapNow 自己的域名下。"""
        if isinstance(url, str):
            with contextlib.suppress(ValueError):
                if origin_of(url) in self.net.trusted:
                    return url
                parts = urlsplit(url)
                host = parts.hostname or ""
                if parts.scheme == "https" and (host == "tapnow.ai" or host.endswith(".tapnow.ai")) and parts.username is None:
                    return url
        raise GenError("BAD_REPLY", "TapNow 的登录资料不正确，已停止。", 502)

    def _metadata(self) -> Dict[str, Any]:
        status, _, data = self.net.send("GET", self.issuer + "/.well-known/oauth-authorization-server", what=" TapNow 登录服务")
        meta = _json(data, " TapNow 登录服务") if status == 200 else None
        if not isinstance(meta, dict) or meta.get("issuer") != self.issuer:
            raise GenError("BAD_REPLY", "无法取得 TapNow 的登录资料，请稍后重试。", 502)
        for name in ("authorization_endpoint", "token_endpoint", "registration_endpoint"):
            self._own(meta.get(name))
        if "S256" not in _strings(meta.get("code_challenge_methods_supported")):
            raise GenError("BAD_REPLY", "TapNow 的登录方式已改变，请更新本工具。", 502)
        return meta

    def _client(self, meta: Dict[str, Any], redirect_uri: str) -> str:
        saved = self.store.credentials().get("tapnow")
        client = saved.get("client") if isinstance(saved, dict) else None
        if isinstance(client, dict) and client.get("redirect_uri") == redirect_uri and client.get("issuer") == self.issuer:
            return str(client["client_id"])
        status, _, data = self.net.send(
            "POST", meta["registration_endpoint"], what=" TapNow 登录服务",
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            body=json.dumps({
                "client_name": "Live Wallpaper Workflow", "redirect_uris": [redirect_uri],
                "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
                "token_endpoint_auth_method": "none", "scope": TAPNOW_SCOPE,
            }).encode(),
        )
        reply = _json(data, " TapNow 登录服务") if status in (200, 201) else None
        client_id = reply.get("client_id") if isinstance(reply, dict) else None
        if not isinstance(client_id, str) or not client_id:
            raise GenError("LOGIN_FAILED", f"TapNow 没有接受登录请求（HTTP {status}）。", 502)
        with self.store.lock():
            credentials = self.store.credentials()
            entry = credentials.get("tapnow") if isinstance(credentials.get("tapnow"), dict) else {}
            entry["client"] = {"client_id": client_id, "redirect_uri": redirect_uri, "issuer": self.issuer}
            credentials["tapnow"] = entry
            self.store.save_credentials(credentials)
        return client_id

    def start_login(self, redirect_uri: str) -> str:
        meta = self._metadata()
        client_id = self._client(meta, redirect_uri)
        verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(32)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        with self._lock:
            self._pending = {
                "state": state, "verifier": verifier, "redirect_uri": redirect_uri, "client_id": client_id,
                "token_endpoint": meta["token_endpoint"], "until": time.time() + LOGIN_SECONDS,
                "iss": meta.get("authorization_response_iss_parameter_supported") is True,
            }
            self.login_error = None
        return meta["authorization_endpoint"] + "?" + urlencode({
            "response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri, "scope": TAPNOW_SCOPE,
            "state": state, "code_challenge": challenge, "code_challenge_method": "S256", "resource": self.endpoint,
        })

    def finish_login(self, query: Dict[str, str]) -> None:
        """处理浏览器带回来的授权结果。state 只能用一次。"""
        with self._lock:
            pending = self._pending
            if not pending or not secrets.compare_digest(query.get("state", "").encode(), pending["state"].encode()):
                # 不是这次登录的回应：不影响正在等待的登录。
                raise GenError("LOGIN_FAILED", "这个登录链接已经用过或已失效，请回到设置页重新登录。")
            self._pending = None
        try:
            if pending["until"] <= time.time():
                raise GenError("LOGIN_FAILED", "登录等待时间过长，请重新登录。")
            issuer = query.get("iss")
            if issuer != self.issuer and (issuer is not None or pending["iss"]):
                raise GenError("LOGIN_FAILED", "登录回应不是来自 TapNow，已停止。")
            if query.get("error"):
                denied = query["error"] == "access_denied"
                raise GenError("LOGIN_FAILED", "你没有同意授权，登录已取消。" if denied else "TapNow 没有完成授权，请重新登录。")
            if not query.get("code"):
                raise GenError("LOGIN_FAILED", "TapNow 没有返回授权结果，请重新登录。")
            tokens = self._token_request(pending["token_endpoint"], {
                "grant_type": "authorization_code", "code": query["code"], "redirect_uri": pending["redirect_uri"],
                "client_id": pending["client_id"], "code_verifier": pending["verifier"], "resource": self.endpoint,
            })
            tokens.update(token_endpoint=pending["token_endpoint"], client_id=pending["client_id"])
            self._save_tokens(tokens)
            self._ready = False
        except GenError as error:
            self.login_error = str(error)
            raise

    def _token_request(self, url: str, form: Dict[str, str]) -> Dict[str, Any]:
        status, _, data = self.net.send(
            "POST", self._own(url), body=urlencode(form).encode(), what=" TapNow 登录服务",
            headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        )
        if status in (400, 401, 403):
            raise GenError("AUTH_INVALID", "TapNow 登录已失效，请重新登录。", 401)
        reply = _json(data, " TapNow 登录服务") if status == 200 else None
        if not isinstance(reply, dict) or not isinstance(reply.get("access_token"), str) or str(reply.get("token_type", "")).lower() != "bearer":
            raise GenError("LOGIN_FAILED", f"TapNow 登录没有完成（HTTP {status}），请稍后重试。", 502)
        seconds = reply.get("expires_in")
        tokens = {"access_token": reply["access_token"],
                  "expires_at": time.time() + (seconds if isinstance(seconds, (int, float)) and seconds > 0 else 3600)}
        if isinstance(reply.get("refresh_token"), str):
            tokens["refresh_token"] = reply["refresh_token"]
        return tokens

    def _save_tokens(self, tokens: Optional[Dict[str, Any]]) -> None:
        with self.store.lock():
            credentials = self.store.credentials()
            entry = credentials.get("tapnow") if isinstance(credentials.get("tapnow"), dict) else {}
            if tokens:
                entry["tokens"] = tokens
            else:
                entry.pop("tokens", None)
            credentials["tapnow"] = entry
            self.store.save_credentials(credentials)

    def _access_token(self, rejected: Optional[str] = None) -> str:
        """取得可用的凭证，快到期或被拒绝时更新。更新时持锁，避免两个程序同时使用同一个 refresh token。"""
        tokens = self._tokens()
        if not tokens.get("access_token"):
            raise GenError("AUTH_INVALID", "还没有登录 TapNow，请先在生图设置中登录。", 401)
        if tokens["access_token"] != rejected and tokens.get("expires_at", 0) > time.time() + 60:
            return tokens["access_token"]
        with self.store.lock():
            tokens = self._tokens()
            if tokens.get("access_token") and tokens["access_token"] != rejected and tokens.get("expires_at", 0) > time.time() + 60:
                return tokens["access_token"]  # 另一个程序刚刚更新过
            if not tokens.get("refresh_token"):
                self._save_tokens(None)
                raise GenError("AUTH_INVALID", "TapNow 登录已到期，请重新登录。", 401)
            try:
                fresh = self._token_request(tokens["token_endpoint"], {
                    "grant_type": "refresh_token", "refresh_token": tokens["refresh_token"],
                    "client_id": tokens["client_id"], "resource": self.endpoint,
                })
            except GenError as error:
                if error.code == "AUTH_INVALID":
                    self._save_tokens(None)
                raise
            self._save_tokens({**tokens, **fresh})
            return fresh["access_token"]

    def logout(self) -> None:
        tokens = self._tokens()
        with self._lock:
            self._pending = None
            self.login_error = None
        self._save_tokens(None)
        self._ready = False
        with contextlib.suppress(GenError):  # 尽力通知 TapNow，本机凭证已经删除
            token = tokens.get("refresh_token") or tokens.get("access_token")
            if token:
                self.net.send("POST", self._own(self.issuer + "/revoke"), what=" TapNow 登录服务", timeout=10,
                              body=urlencode({"token": token, "client_id": tokens.get("client_id", "")}).encode(),
                              headers={"Content-Type": "application/x-www-form-urlencoded"})

    # ---- MCP ----
    def _post(self, message: Dict[str, Any], timeout: float) -> Any:
        rejected = None
        for _ in range(2):
            token = self._access_token(rejected)
            headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                       "Authorization": "Bearer " + token}
            if self._session and message["method"] != "initialize":
                headers["Mcp-Session-Id"] = self._session
            if message["method"] != "initialize":
                headers["MCP-Protocol-Version"] = MCP_VERSION
            status, reply_headers, data = self.net.send(
                "POST", self.endpoint, headers=headers, body=json.dumps(message, ensure_ascii=False).encode("utf-8"),
                timeout=timeout, what=" TapNow")
            if status != 401:
                break
            rejected = token
        if status == 401:
            raise GenError("AUTH_INVALID", "TapNow 登录已失效，请重新登录。", 401)
        if status == 404 and self._session:
            self._ready = False
        if status not in (200, 202, 204):
            raise GenError("RATE_LIMITED" if status == 429 else "UPSTREAM_ERROR", f"TapNow 暂时无法处理请求（HTTP {status}）。", 502)
        if message["method"] == "initialize":
            self._session = reply_headers.get("mcp-session-id")
        if "id" not in message:
            return None
        reply = self._find_reply(data, reply_headers.get("content-type", ""), message["id"])
        if isinstance(reply.get("error"), dict):
            raise ToolError(str(reply["error"].get("message") or ""))
        return reply.get("result")

    @staticmethod
    def _find_reply(data: bytes, kind: str, wanted: int) -> Dict[str, Any]:
        found = []
        if "text/event-stream" in kind:
            for event in re.split(r"\r?\n\r?\n", data.decode("utf-8", "replace")):
                lines = [line[5:].lstrip(" ") for line in event.splitlines() if line.startswith("data:")]
                if lines:
                    with contextlib.suppress(ValueError):
                        found.append(json.loads("\n".join(lines)))
        else:
            found.append(_json(data, " TapNow "))
        for item in found:
            if isinstance(item, dict) and item.get("id") == wanted and ("result" in item or "error" in item):
                return item
        raise GenError("BAD_REPLY", "TapNow 返回了无法读取的内容。", 502)

    def call(self, tool: str, arguments: Dict[str, Any], timeout: float = 60) -> Dict[str, Any]:
        with self._calling:
            return self._call(tool, arguments, timeout)

    def _call(self, tool: str, arguments: Dict[str, Any], timeout: float) -> Dict[str, Any]:
        if not self._ready:
            self._session = None
            self._next_id += 1
            self._post({"jsonrpc": "2.0", "id": self._next_id, "method": "initialize", "params": {
                "protocolVersion": MCP_VERSION, "capabilities": {},
                "clientInfo": {"name": USER_AGENT, "version": "1.0"}}}, 30)
            self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, 30)
            self._ready = True
        self._next_id += 1
        result = self._post({"jsonrpc": "2.0", "id": self._next_id, "method": "tools/call",
                             "params": {"name": tool, "arguments": arguments}}, timeout)
        if not isinstance(result, dict):
            raise GenError("BAD_REPLY", "TapNow 返回了无法读取的内容。", 502)
        content = result.get("content") if isinstance(result.get("content"), list) else []
        text = "\n".join(x["text"] for x in content if isinstance(x, dict) and isinstance(x.get("text"), str))
        if result.get("isError"):
            raise ToolError(text)
        if isinstance(result.get("structuredContent"), dict):
            return result["structuredContent"]
        reply = None
        with contextlib.suppress(ValueError):
            reply = json.loads(text)
        if not isinstance(reply, dict):
            raise GenError("BAD_REPLY", "TapNow 返回了无法读取的内容。", 502)
        return reply

    def models(self) -> List[Dict[str, Any]]:
        rows = self.call("search_capabilities", {"modality": "image", "kind": "model", "limit": 100}).get("capabilities")
        if not isinstance(rows, list):
            raise GenError("BAD_REPLY", "TapNow 没有返回模型清单。", 502)
        found = []
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("id"), str):
                continue
            quick = row.get("quick_input") if isinstance(row.get("quick_input"), dict) else {}
            fields = quick.get("fields") if isinstance(quick.get("fields"), dict) else {}
            found.append({"id": row["id"], "name": str(row.get("title") or row["id"]), "transparent": False,
                          "resolutions": _sizes(fields.get("resolution")),
                          "note": "需要付费方案" if "paid plan" in str(row.get("description")) else ""})
        return found

    def model_limits(self, model: str) -> Dict[str, Any]:
        """一个模型接受的参数、比例、分辨率和参考图数量；查不到的项目为 None。"""
        schema = self.call("get_capability_schema", {"capability": model}).get("input_schema")
        fields = schema.get("properties") if isinstance(schema, dict) else None
        if not isinstance(fields, dict):
            raise GenError("BAD_REPLY", "TapNow 没有返回这个模型的参数。", 502)

        def part(name: str, key: str) -> Any:
            return fields[name].get(key) if isinstance(fields.get(name), dict) else None

        return {"fields": set(fields), "ratios": _strings(part("aspect_ratio", "enum")) or None,
                "resolutions": _sizes(part("resolution", "enum")) or None, "references": part("reference_images", "maxItems")}

    def upload(self, name: str, data: bytes) -> str:
        """上传一张图，返回 TapNow 的图片地址。"""
        ticket = self.call("upload_file", {"local_file": {"filename": name, "size_bytes": len(data)}})
        # TapNow 另外附有一条 curl 命令。这里只用结构化的资料自行上传，不执行收到的命令。
        url, method, upload_id = ticket.get("upload_url"), ticket.get("method"), ticket.get("upload_id")
        if method not in ("PUT", "POST") or not isinstance(url, str) or not isinstance(upload_id, str):
            raise GenError("BAD_REPLY", "TapNow 没有返回可用的上传资料。", 502)
        allowed = {"content-type", "cache-control", "content-disposition"}
        given = ticket.get("headers") if isinstance(ticket.get("headers"), dict) else {}
        headers = {str(k): str(v) for k, v in given.items() if str(k).lower() in allowed or str(k).lower().startswith("x-goog-")}
        self.net.require_public(url, "TapNow 上传服务")
        status, _, _ = self.net.send(method, url, headers=headers, body=data, timeout=180, what=" TapNow 上传服务")
        if status not in (200, 201, 204, 412):  # 412 表示已经上传过
            raise GenError("UPLOAD_FAILED", f"裁图上传到 TapNow 失败（HTTP {status}）。", 502)
        image = self.call("upload_file", {"upload_id": upload_id}).get("url")
        if not isinstance(image, str) or not image:
            raise GenError("BAD_REPLY", "TapNow 没有确认上传的裁图。", 502)
        return image


def _sizes(value: Any) -> List[str]:
    """清单里可能同时有 2K 和 2k，只留一个。"""
    return [x for x in dict.fromkeys(y.upper() for y in _strings(value)) if x in RESOLUTIONS]


# ---------------------------------------------------------------------------
# 自定义 API（兼容 OpenAI）
# ---------------------------------------------------------------------------


class CustomApi:
    def __init__(self, store: Store, net: Optional[Net] = None) -> None:
        self.store, self.net = store, net or Net()

    def _send(self, method: str, path: str, body: Optional[bytes] = None, kind: str = "", timeout: float = 30) -> Any:
        base, key = self.store.config()["api"]["baseUrl"], self.store.api_key()
        if not base:
            raise GenError("INVALID_ARGUMENT", "还没有填写接口地址。")
        if not key:
            raise GenError("AUTH_INVALID", "还没有保存 API Key。", 401)
        headers = {"Authorization": "Bearer " + key, "Accept": "application/json"}
        if kind:
            headers["Content-Type"] = kind
        status, _, data = self.net.send(method, base + path, headers=headers, body=body, timeout=timeout, limit=MAX_IMAGE * 2, what="接口")
        if status in (200, 201):
            return _json(data, "接口")
        detail = ""
        with contextlib.suppress(ValueError, AttributeError):
            reply = json.loads(data)
            detail = clean_text((reply.get("error") or {}).get("message")).replace(key, "***")
        text, code = {
            401: ("接口没有接受这个 API Key。", "AUTH_INVALID"), 403: ("这个 API Key 没有权限。", "PERMISSION_DENIED"),
            404: ("接口没有这个功能，请检查地址是否包含 /v1。", "NOT_FOUND"), 429: ("接口额度不足或请求过多。", "RATE_LIMITED"),
        }.get(status, (f"接口返回了错误（HTTP {status}）。", "UPSTREAM_ERROR" if status >= 500 or status == 408 else "INVALID_ARGUMENT"))
        raise GenError(code, text + (f"原因：{detail}" if detail else ""), 502 if status >= 500 else 400)

    def models(self) -> List[Dict[str, Any]]:
        reply = self._send("GET", "/models")
        rows = reply.get("data") if isinstance(reply, dict) else None
        if not isinstance(rows, list):
            raise GenError("BAD_REPLY", "接口没有返回模型清单，可以直接填写模型名称。", 502)
        names = sorted({row["id"] for row in rows if isinstance(row, dict) and isinstance(row.get("id"), str)})
        return [{"id": name, "name": name, "transparent": None, "resolutions": [], "note": ""} for name in names]

    def test(self) -> Dict[str, Any]:
        """只读取模型清单，不生图。"""
        try:
            count = len(self.models())
        except GenError as error:
            return {"ok": False, "code": error.code, "message": str(error)}
        return {"ok": True, "code": None, "message": f"连接正常，接口列出了 {count} 个模型。"}

    def edit(self, model: str, prompt: str, size: str, images: Sequence[Tuple[str, bytes]], transparent: bool) -> bytes:
        fields = {"model": model, "prompt": prompt, "size": size, "n": "1", "output_format": "png"}
        if transparent:
            fields["background"] = "transparent"
        boundary = "----lww" + secrets.token_hex(16)
        parts: List[bytes] = []
        for name, value in fields.items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode("utf-8"))
        for name, data in images:
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="image[]"; filename="{name}"\r\n'
                         f"Content-Type: {image_type(data)[1]}\r\n\r\n".encode() + data + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        reply = self._send("POST", "/images/edits", b"".join(parts), "multipart/form-data; boundary=" + boundary, timeout=600)
        rows = reply.get("data") if isinstance(reply, dict) else None
        row = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else {}
        if isinstance(row.get("b64_json"), str):
            try:
                return base64.b64decode(row["b64_json"], validate=True)
            except ValueError:
                raise GenError("BAD_REPLY", "接口返回的图片无法读取。", 502) from None
        if isinstance(row.get("url"), str):
            return self.net.download(row["url"])
        raise GenError("BAD_REPLY", "接口没有返回图片。", 502)


def image_type(data: bytes) -> Tuple[str, str]:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg", "image/jpeg"
    raise GenError("BAD_IMAGE", "只支持 PNG、WebP 和 JPEG 图片。")


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------


class Settings:
    def __init__(self, store: Optional[Store] = None, tapnow: Optional[TapNow] = None, net: Optional[Net] = None) -> None:
        self.store = store or Store()
        self.net = net or Net()
        self.updream = Updream(self.store)
        self.tapnow = tapnow or TapNow(self.store, self.net)
        self.api = CustomApi(self.store, self.net)

    def state(self) -> Dict[str, Any]:
        """设置页显示的状态：不联网，不启动命令行，不含秘密。"""
        config, key = self.store.config(), self.store.api_key()
        return {
            "version": 1, "provider": config["provider"],
            "updream": {**config["updream"], "resolvedPath": self.updream.path()},
            "tapnow": {**config["tapnow"], "connected": self.tapnow.connected(),
                       "loginPending": self.tapnow.login_pending(), "loginError": self.tapnow.login_error},
            "api": {**config["api"], "hasKey": bool(key), "keyHint": key[-4:] if len(key) >= 12 else ""},
        }

    def models(self, provider: str) -> List[Dict[str, Any]]:
        if provider not in PROVIDERS:
            raise GenError("INVALID_ARGUMENT", "不支持这个生图来源。")
        return getattr(self, provider).models()
