"""真实 RapidOCR 端到端测试：合成商店列表 → OCRWorker → 商品名列表。"""

from __future__ import annotations

import queue
import time
import unittest

from tests.test_extract import NAMES, build_scene, build_single


class OcrWorkerIntegrationTests(unittest.TestCase):
    def test_worker_recognizes_full_list(self):
        try:
            import rapidocr  # noqa: F401
        except ImportError:
            self.skipTest("未安装 rapidocr")
        from shopnote.ocr import OcrJobResult, OcrWorker

        image, _lines = build_scene()
        worker = OcrWorker()
        worker.start()
        try:
            deadline = time.time() + 90
            ready = False
            while time.time() < deadline and not ready:
                try:
                    kind, payload = worker.results.get(timeout=1.0)
                except queue.Empty:
                    continue
                if kind == "ready":
                    ready = True
                elif kind == "fatal":
                    self.fail(f"OCR 引擎加载失败: {payload}")
            self.assertTrue(ready, "OCR 引擎加载超时")

            worker.submit(image)
            result = None
            deadline = time.time() + 90
            while time.time() < deadline and result is None:
                try:
                    kind, payload = worker.results.get(timeout=1.0)
                except queue.Empty:
                    continue
                if kind == "result":
                    result = payload
                elif kind == "fatal":
                    self.fail(f"OCR 引擎异常: {payload}")
            self.assertIsInstance(result, OcrJobResult)
            self.assertTrue(result.ok, result.error)
            self.assertEqual([item.text for item in result.names], NAMES)
            self.assertGreater(result.line_count, len(NAMES))
            self.assertFalse(hasattr(result, "raw_texts"))
            self.assertLess(result.elapsed, 15.0, "单张识别耗时过长")

            # 回归：货架上的单个名称是深色背景上的浅色字，必须能被真实 OCR 正常收录。
            single_image, _ = build_single("星愿水晶", bg=(24, 28, 38), fg=(248, 243, 232))
            worker.submit(single_image)
            single_result = None
            deadline = time.time() + 90
            while time.time() < deadline and single_result is None:
                try:
                    kind, payload = worker.results.get(timeout=1.0)
                except queue.Empty:
                    continue
                if kind == "result":
                    single_result = payload
                elif kind == "fatal":
                    self.fail(f"OCR 引擎异常: {payload}")
            self.assertIsInstance(single_result, OcrJobResult)
            self.assertTrue(single_result.ok, single_result.error)
            self.assertEqual([item.text for item in single_result.names], ["星愿水晶"])
        finally:
            worker.stop()


if __name__ == "__main__":
    unittest.main()
