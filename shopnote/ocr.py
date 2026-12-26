"""后台 OCR 线程：加载模型、预热、串行识别，并把结果交回界面线程。"""

from __future__ import annotations

import logging
import os
from pathlib import Path
import sys
import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from . import config
from .extract import ExtractedName, TextLine, extract_names

logger = logging.getLogger(__name__)


@dataclass
class OcrJobResult:
    ok: bool
    names: list[ExtractedName] = field(default_factory=list)
    line_count: int = 0
    elapsed: float = 0.0
    error: str = ""


class OcrWorker:
    """单线程消费截图任务；所有回调都以消息形式放进 ``results`` 队列。"""

    def __init__(self) -> None:
        # ("ready", None) / ("fatal", message) / ("result", OcrJobResult)
        self.results: "queue.Queue[tuple[str, Any]]" = queue.Queue()
        self._jobs: "queue.Queue[Image.Image | None]" = queue.Queue()
        self._thread = threading.Thread(target=self._run, name="shopnote-ocr", daemon=True)
        self._started = False
        self._stop = threading.Event()

    def start(self) -> None:
        if not self._started:
            self._started = True
            self._thread.start()

    def submit(self, image: Image.Image) -> None:
        if image.mode != "RGB":
            image = image.convert("RGB")
        self._jobs.put(image)

    def stop(self) -> None:
        self._stop.set()
        if not self._started:
            return
        self._jobs.put(None)
        self._thread.join(timeout=1.0)

    # ---------------------------------------------------------------- worker
    def _run(self) -> None:
        def progress(label, value):
            if config.SINGLE:
                self.results.put(("progress", (label, value)))

        try:
            if config.SINGLE:
                from .installation import bundle, prepare_engine
                if not prepare_engine(bundle(), os.environ["SHOPNOTE_ENGINE_HASH"], progress, self._stop):
                    return
                progress("加载识别引擎", 80)
            from rapidocr import RapidOCR

            params = {
                "Global.log_level": "error",
                "Global.text_score": config.MIN_TEXT_SCORE,
                "Global.use_cls": config.OCR_USE_CLS,
            }
            if config.SINGLE or Path(sys.executable).parent == config.ROOT_DIR.parent / "runtime":
                # 便携包直接指定本机模型，文件缺失或损坏时也不尝试联网。
                import rapidocr
                models = Path(rapidocr.__file__).parent / "models"
                params.update({
                    "Det.model_path": str(models / "PP-OCRv6_det_small.onnx"),
                    "Rec.model_path": str(models / "PP-OCRv6_rec_small.onnx"),
                    "Cls.model_path": str(models / "ch_ppocr_mobile_v2.0_cls_mobile.onnx"),
                })
            progress("加载本地模型", 88)
            engine = RapidOCR(params=params)
            progress("正在预热", 96)
            self._warmup(engine)
            self.results.put(("ready", None))
        except Exception as exc:  # noqa: BLE001 - 需要把任何加载错误交给界面显示
            self.results.put(("fatal", f"{type(exc).__name__}: {exc}"))
            return

        while True:
            image = self._jobs.get()
            if image is None:
                return
            started = time.perf_counter()
            try:
                output = engine(image)
                lines: list[TextLine] = []
                if output is not None and output.txts:
                    for box, text, score in zip(output.boxes, output.txts, output.scores):
                        lines.append(TextLine.from_ocr(box, text, score))
                names = extract_names(image, lines)
                if not names and lines:
                    logger.info("未匹配到商品名，识别行数 %d", len(lines))
                elapsed = time.perf_counter() - started
                self.results.put(
                    (
                        "result",
                        OcrJobResult(
                            ok=True,
                            names=names,
                            line_count=len(lines),
                            elapsed=elapsed,
                        ),
                    )
                )
            except Exception as exc:  # noqa: BLE001 - 单张失败不能拖垮整个线程
                elapsed = time.perf_counter() - started
                self.results.put(
                    ("result", OcrJobResult(ok=False, elapsed=elapsed, error=f"{type(exc).__name__}: {exc}"))
                )
            finally:
                # 截图只在本次识别期间需要；处理完立即丢掉引用，不在后台线程里留底图。
                image = output = lines = None

    @staticmethod
    def _warmup(engine) -> None:
        """用一张带文字的假图跑一遍检测 + 识别，避免第一次真实框选时卡顿。"""
        image = Image.new("RGB", (420, 96), (245, 240, 230))
        draw = ImageDraw.Draw(image)
        font = None
        for font_path in (
            r"C:\Windows\Fonts\msyhbd.ttc",
            r"C:\Windows\Fonts\msyh.ttc",
            r"C:\Windows\Fonts\simhei.ttf",
        ):
            try:
                font = ImageFont.truetype(font_path, 36)
                break
            except OSError:
                continue
        if font is None:
            font = ImageFont.load_default()
        draw.text((20, 22), "小站速记 128", font=font, fill=(40, 30, 25))
        engine(image)
