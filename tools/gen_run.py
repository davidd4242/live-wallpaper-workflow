"""split generate：按生图设置逐件生图，写入 gen/<id>.png（或 .webp）。

每次提交前先把记录写进 gen/.tasks.json，所以中断、断网或重开之后，
已经提交的只会继续等待，不会重复提交和扣费。
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from PIL import Image

from gen_settings import RESOLUTIONS, GenError, Settings, ToolError, clean_text, image_type

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]

NAMES = {"updream": "UPdream", "tapnow": "TapNow", "api": "自定义 API"}
WAIT_SECONDS = 20 * 60
POLL_SECONDS = 4.0
DONE = {"completed", "complete", "succeeded", "success", "successful", "done", "finished"}
FAILED = {"failed", "failure", "error", "errored", "cancelled", "canceled", "timeout", "timed_out", "expired", "rejected", "aborted"}
# 服务明确拒绝了请求，可以确定没有开始生成。
REFUSED = {"AUTH_INVALID", "PERMISSION_DENIED", "NOT_FOUND", "RATE_LIMITED", "INVALID_ARGUMENT"}
OPAQUE_NOTE = "\n\n这个工具不能输出透明背景，背景改为均匀的纯白色，不要画棋盘格。"


@dataclass
class Item:
    id: str
    name: str
    ratio: str
    ratio_value: float
    transparent: bool
    prompt: str
    images: List[Path]
    refs: List[str] = field(default_factory=list)


class TaskFailed(GenError):
    """任务已经结束并失败，再次运行会重新提交。"""


# ---------------------------------------------------------------------------
# 提交记录与结果文件
# ---------------------------------------------------------------------------


class Ledger:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.rows: Dict[str, Dict[str, Any]] = {}
        if path.is_file():
            try:
                rows = json.loads(path.read_text(encoding="utf-8"))
                self.rows = {k: v for k, v in rows.items() if isinstance(v, dict)}
            except (ValueError, AttributeError):
                # 不能当作没有记录，否则可能重复扣费。
                raise GenError("BAD_LEDGER", f"无法读取提交记录 {path}。请先在生图平台核对已有任务，再移走这个文件。") from None

    def put(self, jid: str, row: Dict[str, Any]) -> None:
        self.rows[jid] = row
        self._save()

    def drop(self, jid: str) -> None:
        if self.rows.pop(jid, None) is not None:
            self._save()

    def _save(self) -> None:
        write_atomic(self.path, json.dumps(self.rows, ensure_ascii=False, indent=2).encode("utf-8"))


def write_atomic(path: Path, data: bytes) -> None:
    handle, temporary = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o644)
        os.replace(temporary, str(path))
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


@contextlib.contextmanager
def only_one(gen_dir: Path) -> Iterator[None]:
    """同一个文件夹同时只能有一个程序生图，避免重复提交。"""
    with (gen_dir / ".lock").open("a") as stream:
        if fcntl:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise GenError("BUSY", "另一个 split generate 正在处理这个文件夹，请等它完成。") from None
        yield


def existing(gen_dir: Path, jid: str) -> List[Path]:
    return [p for p in (gen_dir / (jid + ext) for ext in (".png", ".webp", ".opaque.png")) if p.is_file()]


def save_result(gen_dir: Path, item: Item, data: bytes) -> Tuple[Path, List[str]]:
    """核对图片后写入。需要透明背景而结果没有时，存成 .opaque.png，不会被 place 误用。"""
    kind, _ = image_type(data)
    notes = []
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            width, height = image.size
            clear = image.convert("RGBA").getchannel("A").getextrema()[0] < 255
            if kind == "jpg" or (item.transparent and not clear and kind != "png"):
                buffer = io.BytesIO()
                image.convert("RGB").save(buffer, format="PNG")
                kind, data = "png", buffer.getvalue()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise GenError("BAD_IMAGE", "收到的图片已损坏，无法读取。") from None
    if abs(width / height / item.ratio_value - 1) > 0.03:
        notes.append(f"比例是 {width}x{height}，与要求的 {item.ratio} 不同，对位可能不准")
    opaque = item.transparent and not clear
    target = gen_dir / (item.id + (".opaque.png" if opaque else "." + kind))
    old = existing(gen_dir, item.id)
    if old:
        backup = gen_dir / "old"
        backup.mkdir(exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
        for path in old:
            path.rename(backup / f"{item.id}-{stamp}{path.name[len(item.id):]}")
    write_atomic(target, data)
    return target, notes


# ---------------------------------------------------------------------------
# 三个来源
# ---------------------------------------------------------------------------


class Source:
    """prepare 与 problem、price 不会提交任务；make 才会。"""

    transparent: Optional[bool] = None  # 模型能否输出透明背景，None 表示不知道

    def __init__(self, settings: Settings, model: str, resolution: str) -> None:
        self.settings, self.model, self.resolution = settings, model, resolution
        self.scope = ""
        self.ratios: Optional[List[str]] = None
        self.resolutions: Optional[List[str]] = None
        self.references: Optional[int] = None

    def prepare(self) -> None:
        """联网核对登录与模型。"""

    def problem(self, item: Item) -> str:
        if self.resolutions and self.resolution not in self.resolutions:
            return f"{self.model} 不支持 {self.resolution}，可以用：{'、'.join(self.resolutions)}"
        if self.ratios and item.ratio not in self.ratios:
            return f"{self.model} 不支持比例 {item.ratio}"
        count = len(item.images) + len(item.refs)
        if isinstance(self.references, int) and count > self.references:
            return f"{self.model} 最多接受 {self.references} 张参考图，这件有 {count} 张"
        return ""

    def price(self, item: Item) -> Optional[float]:
        return None

    def prompt(self, item: Item) -> str:
        return item.prompt + (OPAQUE_NOTE if item.transparent and self.transparent is False else "")

    def pictures(self, item: Item) -> List[Tuple[str, bytes]]:
        found = [(path.name, path.read_bytes()) for path in item.images]
        for index, ref in enumerate(item.refs):
            data = self.settings.net.download(ref, "参考图") if ref.startswith(("http://", "https://")) else Path(ref).read_bytes()
            found.append((f"{item.id}_ref{index + 1}.{image_type(data)[0]}", data))
        return found

    def fingerprint(self, item: Item) -> str:
        """内容相同才算同一次提交。"""
        digest = hashlib.sha256()
        sizes = [self.scope, self.model, self.resolution, item.ratio, str(item.transparent), self.prompt(item)]
        for text in sizes:
            digest.update(text.encode("utf-8") + b"\0")
        for name in [str(p) for p in item.images] + item.refs:
            digest.update(name.encode() if name.startswith(("http://", "https://")) else hashlib.sha256(Path(name).read_bytes()).digest())
        return digest.hexdigest()

    def make(self, item: Item, row: Dict[str, Any], keep: Any) -> bytes:
        raise NotImplementedError


class UpdreamSource(Source):
    def prepare(self) -> None:
        cli, config = self.settings.updream, self.settings.store.config()["updream"]
        found = cli.check()
        if found["outdated"]:
            raise GenError("UPGRADE_REQUIRED", f"updream {found['version']} 版本过旧，请升级到 0.2.0 或以上。")
        if found["colorActive"]:
            raise GenError("COLOR_ACTIVE", "updream 设置了预发染色，会请求测试环境。请运行 updream debug color --clear，并取消环境变量 UPDREAM_COLOR。")
        if not found["authenticated"]:
            raise GenError(found["code"] or "AUTH_INVALID", found["message"] or "UPdream 没有登录。")
        if not config["projectId"]:
            raise GenError("INVALID_ARGUMENT", "还没有选择 UPdream 项目，请先在生图设置中选择。")
        self.scope = config["projectId"]
        detail = cli.read("model", "get", self.model, "--type=image").get("model")
        if not isinstance(detail, dict):
            raise GenError("NOT_FOUND", f"UPdream 没有模型 {self.model}，请重新选择。")
        self.transparent = detail.get("supports_transparency") is True
        self.ratios = [x for x in detail.get("ratios") or [] if isinstance(x, str)] or None
        self.resolutions = [x for x in detail.get("resolutions") or [] if isinstance(x, str)] or None
        limit = detail.get("max_reference_images", detail.get("max_ref_images"))
        self.references = limit if type(limit) is int and limit >= 0 else None
        self.png = "png" in (detail.get("output_formats") or [])

    def _upload(self, name: str, data: bytes) -> str:
        with tempfile.TemporaryDirectory(prefix="lww-") as folder:
            path = Path(folder) / name
            path.write_bytes(data)
            unique = f"{path.stem}-{uuid.uuid4().hex[:8]}{path.suffix}"  # 同一目录重名会失败
            reply = self.settings.updream.run("asset", "upload", str(path), "--type=image", f"--name={unique}",
                                              f"--project={self.scope}", timeout=240)
        asset = reply.get("asset")
        url = asset.get("url") if isinstance(asset, dict) else None
        if not isinstance(url, str) or not url.startswith("https://"):
            raise GenError("BAD_REPLY", "UPdream 没有返回上传后的地址。", 502)
        return url

    def make(self, item: Item, row: Dict[str, Any], keep: Any) -> bytes:
        cli = self.settings.updream
        if not row.get("task_id"):
            if not row.get("key"):
                urls = [self._upload(path.name, path.read_bytes()) for path in item.images]
                urls += [ref if ref.startswith(("http://", "https://")) else self._upload(Path(ref).name, Path(ref).read_bytes()) for ref in item.refs]
                params: Dict[str, Any] = {"num_images": 1, "ratio": item.ratio, "image_resolution": self.resolution, "reference_images": urls}
                if item.transparent and self.transparent:
                    params["transparent_background"] = True
                    if self.png:
                        params["output_format"] = "png"
                # 幂等键与参数在提交前存好：没有收到确认时，用同一个键重试不会重复扣费。
                row.update(key=str(uuid.uuid4()), params=params)
                keep(row)
            with tempfile.TemporaryDirectory(prefix="lww-") as folder:
                path = Path(folder) / "params.json"
                path.write_text(json.dumps(row["params"], ensure_ascii=False), encoding="utf-8")
                try:
                    reply = cli.run("generate", "image", f"--project={self.scope}", f"--model={self.model}", f"--prompt={self.prompt(item)}",
                                    f"--params-json={path}", f"--idempotency-key={row['key']}", timeout=150)
                except GenError as error:
                    if str(error.data.get("status") or "").lower() in FAILED:
                        raise TaskFailed("TASK_FAILED", str(error)) from None
                    if error.code not in ("NETWORK_ERROR", "UPSTREAM_ERROR", "INTERRUPTED", "BAD_REPLY", "CONFLICT"):
                        raise TaskFailed(error.code, str(error)) from None  # 明确拒绝，没有开始
                    raise GenError(error.code, f"{error}没有收到提交确认，重新运行会用同一个编号继续，不会重复扣费。") from None
            task = reply.get("task") if isinstance(reply.get("task"), dict) else reply
            self._failed(task)
            task_id = task.get("task_id")
            if not isinstance(task_id, (str, int)) or not str(task_id):
                raise GenError("BAD_REPLY", "UPdream 没有返回任务编号，重新运行会用同一个编号继续。", 502)
            row["task_id"] = str(task_id)
            keep(row)
        return self.settings.net.download(self._wait(row["task_id"]))

    @staticmethod
    def _failed(task: Dict[str, Any]) -> None:
        if str(task.get("status") or "").lower() not in FAILED:
            return
        message = clean_text(task.get("error") if isinstance(task.get("error"), str) else task.get("error_message"))
        if task.get("error_code") == "SERVICE_UNAVAILABLE" and "繁忙" in message:
            # UPdream 查不到任务时也会这样回应，不能当作失败后重新提交。
            raise GenError("TASK_UNKNOWN", "UPdream 说“图片生成繁忙”，也可能是任务已过期。请到 UPdream 核对；确认没有生成后，加 --resubmit 重新提交。")
        raise TaskFailed("TASK_FAILED", "UPdream 任务失败。" + (f"原因：{message}" if message else ""))

    def _wait(self, task_id: str) -> str:
        deadline, trouble = time.monotonic() + WAIT_SECONDS, 0
        while time.monotonic() < deadline:
            try:
                reply = self.settings.updream.run("task", "get", task_id)
                task, trouble = reply.get("task") if isinstance(reply.get("task"), dict) else reply, 0
            except GenError as error:
                self._failed(error.data)
                trouble += 1
                if error.code not in ("NETWORK_ERROR", "UPSTREAM_ERROR") or trouble >= 5:
                    raise
                task = {}
            self._failed(task)
            if str(task.get("status") or "").lower() in DONE:
                urls = [x for x in task.get("result_urls") or [] if isinstance(x, str)]
                if not urls:
                    raise GenError("BAD_REPLY", "UPdream 显示已完成，但没有返回图片。请到项目中查看。", 502)
                return urls[0]
            time.sleep(POLL_SECONDS)
        raise GenError("TASK_TIMEOUT", "UPdream 仍在生成，重新运行会继续等待。", 504)


class TapNowSource(Source):
    transparent = False
    # 这些回复都表示没有受理，也没有扣费。
    REFUSED = ("common.invalid_input", "common.rate_limited", "capability.", "billing.", "auth.", "org.", "task.backend_busy")

    def prepare(self) -> None:
        limits = self.settings.tapnow.model_limits(self.model)
        self.fields = limits["fields"]
        self.ratios, self.resolutions, self.references = limits["ratios"], limits["resolutions"], limits["references"]
        self.prices: Dict[str, Optional[float]] = {}

    def problem(self, item: Item) -> str:
        return super().problem(item) if "reference_images" in self.fields else f"{self.model} 不支持参考图"

    def _input(self, item: Item) -> Dict[str, Any]:
        wanted = {"prompt": self.prompt(item), "aspect_ratio": item.ratio, "resolution": self.resolution, "num_outputs": 1}
        return {key: value for key, value in wanted.items() if key in self.fields}

    def price(self, item: Item) -> Optional[float]:
        if item.ratio not in self.prices:
            reply = self.settings.tapnow.call("get_pricing", {"capability": self.model, "input": self._input(item)})
            value = (reply.get("estimate") or {}).get("amount")
            self.prices[item.ratio] = float(value) if isinstance(value, (int, float)) else None
        return self.prices[item.ratio]

    def make(self, item: Item, row: Dict[str, Any], keep: Any) -> bytes:
        tapnow = self.settings.tapnow
        if not row.get("task_id"):
            if not row.get("key"):
                images = [tapnow.upload(name, data) for name, data in self.pictures(item)]
                # 编号与参数在提交前存好：没有收到确认时，用同一个编号重试不会重复扣费。
                row.update(key=str(uuid.uuid4()), params={**self._input(item), "reference_images": images})
                keep(row)
            try:
                reply = tapnow.call("submit_task", {"capability": self.model, "input": row["params"], "idempotency_key": row["key"]}, timeout=120)
            except GenError as error:
                if isinstance(error, ToolError) and error.remote.startswith(self.REFUSED) or error.code == "AUTH_INVALID":
                    raise TaskFailed(error.code, str(error)) from None
                raise GenError(error.code, f"{error}没有收到提交确认，重新运行会用同一个编号继续，不会重复扣费。") from None
            self._ended(reply)
            task_id = reply.get("task_id")
            if not isinstance(task_id, str) or not task_id:
                raise GenError("BAD_REPLY", "TapNow 没有返回任务编号，重新运行会用同一个编号继续。", 502)
            row["task_id"] = task_id
            keep(row)
        return self.settings.net.download(self._wait(row["task_id"]))

    @staticmethod
    def _ended(task: Dict[str, Any]) -> None:
        status = str(task.get("status") or "").lower()
        if status == "input_required":
            question = task.get("question") if isinstance(task.get("question"), dict) else {}
            raise TaskFailed("CONFIRM", "TapNow 要求先确认花费，没有提交，也没有扣费。" + clean_text(question.get("text")))
        if status in FAILED:
            error = task.get("error") if isinstance(task.get("error"), dict) else {}
            reason = clean_text(error.get("message"))
            raise TaskFailed("TASK_FAILED", "TapNow 任务失败。" + (f"原因：{reason}" if reason else ""))

    def _wait(self, task_id: str) -> str:
        deadline, trouble = time.monotonic() + WAIT_SECONDS, 0
        while time.monotonic() < deadline:
            try:
                task, trouble = self.settings.tapnow.call("get_task", {"task_id": task_id, "wait_seconds": 25}, timeout=60), 0
            except GenError as error:
                if isinstance(error, ToolError) and error.remote == "task.not_found":
                    raise GenError("TASK_UNKNOWN", "当前 TapNow 账号找不到这个任务，可能换了账号或团队。请打开 TapNow 核对；确认没有生成后，加 --resubmit 重新提交。") from None
                trouble += 1
                if error.code == "AUTH_INVALID" or trouble >= 5:
                    raise
                time.sleep(POLL_SECONDS)
                continue
            self._ended(task)
            if str(task.get("status") or "").lower() in DONE:
                for entry in task.get("artifacts") or []:
                    if isinstance(entry, dict) and isinstance(entry.get("url"), str) and entry.get("type", "image") == "image":
                        return entry["url"]
                raise GenError("BAD_REPLY", "TapNow 显示已完成，但没有返回图片。请打开 TapNow 查看。", 502)
            time.sleep(POLL_SECONDS)
        raise GenError("TASK_TIMEOUT", "TapNow 仍在生成，重新运行会继续等待。", 504)


class ApiSource(Source):
    def prepare(self) -> None:
        self.scope = self.settings.store.config()["api"]["baseUrl"]
        if not self.scope:
            raise GenError("INVALID_ARGUMENT", "还没有填写接口地址。")
        if not self.settings.store.api_key():
            raise GenError("AUTH_INVALID", "还没有保存 API Key。")

    def _size(self, item: Item) -> str:
        """各比例的像素尺寸，边长取 16 的倍数。"""
        common = {"1:1": "1024x1024", "3:2": "1536x1024", "2:3": "1024x1536"}
        if self.resolution == "1K" and item.ratio in common:
            return common[item.ratio]
        edge = {"512P": 512, "1K": 1024, "1.5K": 1536, "2K": 2048, "3K": 3072, "4K": 3840, "8K": 7680}[self.resolution]
        other = max(16, int(round(edge * min(item.ratio_value, 1 / item.ratio_value) / 16)) * 16)
        return f"{edge}x{other}" if item.ratio_value >= 1 else f"{other}x{edge}"

    def make(self, item: Item, row: Dict[str, Any], keep: Any) -> bytes:
        pictures = self.pictures(item)
        row["submitting"] = True
        keep(row)
        return self.settings.api.edit(self.model, self.prompt(item), self._size(item), pictures, item.transparent)


SOURCES = {"updream": UpdreamSource, "tapnow": TapNowSource, "api": ApiSource}


# ---------------------------------------------------------------------------
# 执行
# ---------------------------------------------------------------------------


def run(
    items: List[Item], gen_dir: Path, settings: Settings, *, provider: Optional[str] = None, model: Optional[str] = None,
    resolution: Optional[str] = None, yes: bool = False, force: bool = False, resubmit: bool = False,
) -> int:
    config = settings.store.config()
    provider = provider or config["provider"]
    if not provider:
        raise GenError("INVALID_ARGUMENT", "还没有选择生图来源。请运行 python3 tools/wallpaper.py studio，在右上角的生图设置中选择。")
    model = model or config[provider]["model"]
    resolution = (resolution or config[provider]["resolution"]).upper()
    if not model:
        raise GenError("INVALID_ARGUMENT", f"还没有选择 {NAMES[provider]} 的模型，请先在生图设置中选择。")
    if resolution not in RESOLUTIONS:
        raise GenError("INVALID_ARGUMENT", f"不支持分辨率 {resolution}，可以用：{'、'.join(RESOLUTIONS)}")

    waiting = [item for item in items if force or not existing(gen_dir, item.id)]
    print(f"[generate] 来源：{NAMES[provider]}｜模型：{model}｜分辨率：{resolution}")
    print(f"  共 {len(items)} 件，已有结果 {len(items) - len(waiting)} 件，需要生成 {len(waiting)} 件。")
    if not waiting:
        _remind(gen_dir, items)
        return 0

    source = SOURCES[provider](settings, model, resolution)
    checked = True
    try:
        source.prepare()
    except GenError as error:
        if yes:
            raise
        checked = False
        print(f"  [警告] 暂时无法核对登录和模型：{error}")
    problems = [f"{item.id}：{text}" for item in waiting for text in [source.problem(item)] if text] if checked else []
    if source.transparent is False and any(item.transparent for item in waiting):
        print("  [警告] 这个模型不提供透明背景。结果会存成 <id>.opaque.png，要先去背，再存为 <id>.png 才能对位。")
    for text in problems:
        print(f"  [错误] {text}")
    if problems and yes:
        raise GenError("INVALID_ARGUMENT", "以上问题解决之前不会开始，没有提交任何一件。")

    if not yes:
        ledger = Ledger(gen_dir / ".tasks.json")
        prices: List[Optional[float]] = []
        for item in waiting:
            price = None
            if checked and not problems:
                try:
                    price = source.price(item)
                except GenError as error:
                    checked = False
                    print(f"  [警告] 查不到预估费用：{error}")
            prices.append(price)
            extra = f"  约 {price:g} Tapies" if price is not None else ""
            extra += "  （之前提交过，会先核对）" if item.id in ledger.rows else ""
            print(f"  - {item.id:<16} {item.name}  {item.ratio}{extra}")
        if all(price is not None for price in prices):
            print(f"  预估共约 {sum(p for p in prices if p is not None):g} Tapies，以平台实际扣费为准。")
        else:
            print("  费用：无法在这里查询，请以平台的价格为准。")
        print("  以上只是清单，没有上传或生成。确认后加 --yes 开始，会消耗积分或额度。")
        return 0

    gen_dir.mkdir(parents=True, exist_ok=True)
    with only_one(gen_dir):
        return _run_all(waiting, items, gen_dir, source, provider, resubmit)


def _run_all(waiting: List[Item], items: List[Item], gen_dir: Path, source: Source, provider: str, resubmit: bool) -> int:
    ledger = Ledger(gen_dir / ".tasks.json")
    finished: List[str] = []
    for number, item in enumerate(waiting, start=1):
        print(f"  [{number}/{len(waiting)}] {item.id} {item.name} …", flush=True)
        fingerprint = source.fingerprint(item)
        row = ledger.rows.get(item.id)
        if row and (row.get("fingerprint") != fingerprint or row.get("provider") != provider):
            print("    内容或设置已改变，作为新的一次提交。")
            row = None
        elif row and resubmit:
            row = None
        try:
            if row and row.get("submitting"):
                raise GenError("UNSURE", f"上次提交后没有收到确认，可能已经生成并扣费。请先到 {NAMES[provider]} 核对；确认没有生成后，加 --resubmit 重新提交。")
            row = dict(row or {"provider": provider, "fingerprint": fingerprint})
            if row.get("task_id"):
                print("    继续等待上次提交的任务。", flush=True)
            data = source.make(item, row, lambda value, jid=item.id: ledger.put(jid, dict(value)))
            target, notes = save_result(gen_dir, item, data)
        except KeyboardInterrupt:
            print("\n[generate] 已中断。重新运行同一条命令会接着处理，已提交的不会重复提交。")
            _summary(finished, waiting)
            return 130
        except (GenError, OSError) as error:
            # 明确失败或被拒绝的清除记录，下次可以重新提交；其余保留，避免重复扣费。
            code = error.code if isinstance(error, GenError) else ""
            sent = ledger.rows.get(item.id) or {}
            if isinstance(error, TaskFailed) or (sent.get("submitting") and code in REFUSED):
                ledger.drop(item.id)
            print(f"    [错误] {error}")
            if sent.get("submitting") and item.id in ledger.rows and code != "UNSURE":
                print("    没有收到确认，可能已经生成并扣费。重新提交之前，请先到平台核对。")
            _summary(finished, waiting)
            return 1
        ledger.drop(item.id)
        finished.append(item.id)
        print(f"    已存为 gen/{target.name}")
        for note in notes:
            print(f"    [警告] {note}")
    print(f"[generate] 完成：{len(finished)} 件。")
    _remind(gen_dir, items)
    return 0


def _summary(finished: List[str], waiting: List[Item]) -> None:
    left = [item.id for item in waiting if item.id not in finished]
    print(f"  已完成 {len(finished)} 件：{', '.join(finished) or '无'}")
    print(f"  未完成 {len(left)} 件：{', '.join(left)}")


def _remind(gen_dir: Path, items: List[Item]) -> None:
    opaque = [item.id for item in items if (gen_dir / f"{item.id}.opaque.png").is_file()
              and not any((gen_dir / (item.id + ext)).is_file() for ext in (".png", ".webp"))]
    if opaque:
        print(f"  {len(opaque)} 件没有透明背景，去背后存为 gen/<id>.png，再运行 split place：{', '.join(opaque)}")
    else:
        print("  可以运行 split place 对位。")
