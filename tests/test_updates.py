"""离线模拟更新和版本清理。测试不接触真实设置、站点或密钥。"""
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
        self.enterContext(patch.object(config, "APP_VERSION", "1.0.0"))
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
        self.data.mkdir()
        (self.current / ".shopnote-app").write_text(config.APP_VERSION)
        (self.current / "app.py").touch()
        save_settings(Settings(theme="night", capture_hotkey="Alt+6", short_limit=1), self.data / "settings.json")
        (self.data / "presets.json").write_text(json.dumps({"presets": [
            {"star_code": "ABC12345", "uid": "123456789", "nickname": "示例"}]}), "utf8")

    def check(self, ok=True):
        with patch.object(updates, "fetch", side_effect=[json.dumps(self.latest), json.dumps(self.manifest)]), \
                patch.object(updates, "verify", return_value=ok):
            return updates.check(self.cancel)

    def test_keep_data_across_update_and_commit_only_after_ready(self):
        before = {p.name: p.read_bytes() for p in self.data.iterdir()}
        self.assertEqual(load_settings(self.data / "settings.json").capture_hotkey, "Alt+6")
        self.assertEqual(PresetStore(self.data / "presets.json").presets[0].nickname, "示例")
        item = self.check()
        with patch.object(updates, "fetch", return_value=self.content) as fetch:
            updates.stage(item, self.cancel)
            self.assertEqual(fetch.call_count, 1)
            self.assertTrue(fetch.call_args.args[0].endswith("/ShopNote-Update-Only.zip"))
        self.assertFalse((self.root / "active.txt").exists())
        (self.root / "pending.txt").rename(self.root / "trial.txt")
        installation.confirm_start(self.root, config.APP_VERSION)
        self.assertFalse((self.root / "active.txt").exists())
        installation.confirm_start(self.root, item.number)
        self.assertEqual((self.root / "active.txt").read_text(), item.number)
        self.assertEqual({p.name: p.read_bytes() for p in self.data.iterdir()}, before)

    def test_only_keep_two_confirmed_versions_and_pending(self):
        apps = self.current.parent
        for version in ["1.0.1", "1.2.3", "1.4.0", "1.6.0"]:
            folder = apps / version
            folder.mkdir()
            (folder / ".shopnote-app").write_text(version)
            (folder / "app.py").touch()
        (self.root / "pending.txt").write_text("1.6.0")
        (self.root / "active.txt").write_text(self.current.name)
        (self.root / "trial.txt").write_text("1.0.1")
        installation.confirm_start(self.root, "1.0.1")
        self.assertEqual({p.name for p in apps.iterdir()}, {self.current.name, "1.0.1", "1.6.0"})
        (self.root / "pending.txt").rename(self.root / "trial.txt")
        installation.confirm_start(self.root, "1.6.0")
        installation.confirm_start(self.root, "1.6.0")
        self.assertEqual({p.name for p in apps.iterdir()}, {"1.0.1", "1.6.0"})
        self.assertEqual((self.root / "previous.txt").read_text(), "1.0.1")

    def test_keep_unmanaged_and_data_directories(self):
        for name in ["incoming-aaa", "0.4.0", "0.2.0", "temp", "0.1.0"]:
            (self.current.parent / name).mkdir()
        (self.current.parent / "0.4.0/.shopnote-app").write_text("1.0.0")
        (self.current.parent / "0.2.0/.shopnote-app").write_text("0.2.0")
        (self.current.parent / "0.2.0/data").mkdir()
        before = set(self.current.parent.iterdir())
        installation.confirm_start(self.root, self.current.name)
        self.assertEqual(set(self.current.parent.iterdir()), before)
        self.assertTrue((self.data / "settings.json").exists())

    def test_cleanup_error_does_not_undo_successful_update(self):
        with patch.object(installation, "_prune_apps", side_effect=PermissionError):
            installation.confirm_start(self.root, self.current.name)
        self.assertEqual((self.root / "active.txt").read_text(), self.current.name)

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

    def test_old_client_offers_full_download_after_package_rename(self):
        with patch.object(updates, "PACKAGE", "ShopNote-App.zip"), \
                patch.object(updates, "fetch", return_value=json.dumps(self.latest)) as fetch:
            item = updates.check(self.cancel)
            self.assertEqual(item.number, self.version)
            self.assertFalse(item.runtime)
            fetch.assert_called_once_with(updates.LATEST, 512 * 1024, self.cancel)

    def test_fetch_uses_verified_tls_with_or_without_optional_roots(self):
        import ssl
        for available in (True, False):
            context = ssl.create_default_context()
            with patch.object(updates.ssl, "create_default_context", return_value=context), \
                    patch.object(updates.urllib.request, "urlopen") as open_url, \
                    patch("certifi.where", side_effect=None if available else ImportError) as roots:
                if available:
                    import certifi
                    roots.return_value = str(Path(certifi.__file__).with_name("cacert.pem"))
                response = open_url.return_value.__enter__.return_value
                response.geturl.return_value = updates.LATEST
                response.read.side_effect = [b"ok", b""]
                self.assertEqual(updates.fetch(updates.LATEST, 2, self.cancel), b"ok")
                self.assertIs(open_url.call_args.kwargs["context"], context)
                self.assertTrue(context.check_hostname)
                self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
                roots.assert_called_once_with()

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
