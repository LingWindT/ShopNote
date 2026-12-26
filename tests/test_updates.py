"""离线更新和数据迁移。测试不接触真实设置、站点或密钥。"""
import hashlib
import io
import json
from pathlib import Path
import threading
import unittest
from unittest.mock import patch
import zipfile

from shopnote import config, installation, updates
from shopnote.publish import PresetStore
from shopnote.settings import Settings, load_settings, save_settings
from tests.test_features import WorkspaceTempDir


def archive(extra=None):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as z:
        for name in ["app.py", "shopnote/config.py", "shopnote/ui.py"]:
            z.writestr(name, "pass")
        if extra:
            z.writestr(extra, "blocked")
    return stream.getvalue()


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(WorkspaceTempDir()))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("不允许联网")))
        self.root = self.home / "bundles" / "r1-0123456789abcdef0123"
        self.current = self.root / "apps" / config.APP_VERSION
        self.current.mkdir(parents=True)
        self.enterContext(patch.object(config, "ROOT_DIR", self.current))
        self.enterContext(patch.object(config, "SINGLE", True))
        self.cancel = threading.Event()
        self.data = self.home / "data"
        self.content = archive()
        self.version = "3.10.0"
        self.manifest = dict(version=self.version, runtime=self.root.name, size=len(self.content),
                             sha256=hashlib.sha256(self.content).hexdigest(), signature="x"*512)
        self.latest = dict(tag_name="v" + self.version, assets=[{"name": updates.MANIFEST},
                                                              {"name": updates.PACKAGE}])
        self.exe = self.home / "downloads/ShopNote.exe"
        self.old = self.exe.parent / "ShopNote/app/data"
        self.old.mkdir(parents=True)
        (self.old.parent / "app.py").touch()
        (self.old.parent / "shopnote").mkdir()
        (self.old.parent / "shopnote/config.py").touch()
        save_settings(Settings(theme="night", capture_hotkey="Alt+6", short_limit=1), self.old / "settings.json")
        (self.old / "presets.json").write_text(json.dumps({"presets": [
            {"star_code": "ABC12345", "uid": "123456789", "nickname": "示例"}]}), "utf8")

    def check(self, ok=True):
        with patch.object(updates, "fetch", side_effect=[json.dumps(self.latest), json.dumps(self.manifest)]), \
                patch.object(updates, "verify", return_value=ok):
            return updates.check(self.cancel)

    def test_keep_data_across_update_and_commit_only_after_ready(self):
        installation.migrate(self.home, self.exe)
        before = {p.name: p.read_bytes() for p in self.data.iterdir()}
        self.assertEqual(load_settings(self.data / "settings.json").capture_hotkey, "Alt+6")
        self.assertEqual(PresetStore(self.data / "presets.json").presets[0].nickname, "示例")
        item = self.check()
        with patch.object(updates, "fetch", return_value=self.content) as fetch:
            updates.stage(item, self.cancel)
            self.assertEqual(fetch.call_count, 1)
            self.assertTrue(fetch.call_args.args[0].endswith("/ShopNote-App.zip"))
        self.assertFalse((self.root / "active.txt").exists())
        (self.root / "pending.txt").rename(self.root / "trial.txt")
        installation.confirm_start(self.root, config.APP_VERSION)
        self.assertFalse((self.root / "active.txt").exists())
        installation.confirm_start(self.root, item.number)
        self.assertEqual((self.root / "active.txt").read_text(), item.number)
        self.assertEqual({p.name: p.read_bytes() for p in self.data.iterdir()}, before)

    def test_first_migration_does_not_merge_or_overwrite(self):
        (self.old / "client.json").write_text("{}")
        (self.old / "unrelated.json").write_text("{}")
        installation.migrate(self.home, self.exe)
        self.assertTrue((self.data / "client.json").is_file())
        self.assertFalse((self.data / "unrelated.json").exists())
        save_settings(Settings(theme="day"), self.data / "settings.json")
        installation.migrate(self.home, self.exe)
        self.assertEqual(load_settings(self.data / "settings.json").theme, "day")
        self.assertEqual(load_settings(self.old / "settings.json").theme, "night")

    def test_manual_import_backs_up_and_validates(self):
        save_settings(Settings(theme="day"), self.data / "settings.json")
        installation.import_preferences(self.old, self.home)
        self.assertEqual(load_settings(self.data / "settings.json").theme, "night")
        self.assertEqual(load_settings(next(self.home.glob("before-import-*/settings.json"))).theme, "day")
        (self.old / "presets.json").write_text("invalid")
        save_settings(Settings(theme="day"), self.old / "settings.json")
        with self.assertRaises(ValueError):
            installation.import_preferences(self.old, self.home)
        self.assertEqual(load_settings(self.data / "settings.json").theme, "night")

    def test_old_version_or_source_checkout_does_not_fetch_package(self):
        self.assertGreater(updates.version("0.10.0"), updates.version("0.9.10"))
        for bad in ["1.1", "1.2.3-test", "../2", "2.0.0/.", "01.2.3"]:
            with self.assertRaises(updates.UpdateError):
                updates.version(bad)
        self.latest["tag_name"] = "v0.9.10"
        self.assertIsNone(self.check())
        self.latest["tag_name"] = "v3.10.0"
        with patch.object(config, "SINGLE", False):
            self.assertFalse(self.check().runtime)

    def test_mismatch_cancel_invalid_and_interrupted(self):
        with self.assertRaises(updates.UpdateError):
            self.check(False)
        item = self.check()
        with patch.object(updates, "fetch", return_value=b"invalid"):
            with self.assertRaises(updates.UpdateError):
                updates.stage(item, self.cancel)
        with patch.object(updates, "fetch", side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                updates.stage(item, self.cancel)
        with patch.object(updates, "fetch") as fetch:
            with self.assertRaises(updates.UpdateError):
                updates.stage(item._replace(runtime="r2-test"), self.cancel)
            fetch.assert_not_called()
        self.cancel.set()
        with patch.object(updates, "fetch", return_value=self.content):
            updates.stage(item, self.cancel)
        self.assertFalse((self.root / "pending.txt").exists())
        self.assertEqual(list(self.current.parent.iterdir()), [self.current])

    def test_disallowed_paths(self):
        for extra in ["data/settings.json", "shopnote/../../app.py", "shopnote/C:info",
                      "shopnote/.. /filename", "assets/CON.txt", "assets/..\\b"]:
            with self.subTest(path=extra), self.assertRaises(updates.UpdateError):
                updates.extract_app(archive(extra), self.home / str(len(list(self.home.iterdir()))))

    def test_engine_resume_and_hash(self):
        path = self.root / "engine.tar.xz"
        path.write_bytes(b"damaged")
        with self.assertRaises(ValueError):
            installation.prepare_engine(self.root, "0"*64, lambda *_: None, self.cancel)
        self.assertFalse(path.exists())
        self.assertFalse((self.root / "engine").exists())
        self.assertFalse(list(self.root.glob("engine-*")))
