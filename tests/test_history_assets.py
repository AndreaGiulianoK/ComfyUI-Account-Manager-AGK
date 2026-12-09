import importlib
import importlib.util
import os
import shutil
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


module_path = Path(__file__).parents[1] / "utils" / "history_assets.py"
spec = importlib.util.spec_from_file_location("history_assets", module_path)
history_assets = importlib.util.module_from_spec(spec)
spec.loader.exec_module(history_assets)
persist_temp_assets = history_assets.persist_temp_assets


def persisted_paths(persisted_assets):
    return [path for _, path in persisted_assets]


def load_access_control_with_config(settings):
    package_name = "history_asset_config_tests"
    package = types.ModuleType(package_name)
    package.__path__ = [str(module_path.parent)]

    aiohttp = types.ModuleType("aiohttp")
    setattr(aiohttp, "web", types.SimpleNamespace(middleware=lambda handler: handler))
    server = types.ModuleType("server")
    setattr(server, "PromptServer", object)
    execution = types.ModuleType("execution")
    setattr(execution, "PromptQueue", object)
    setattr(execution, "MAXIMUM_HISTORY_SIZE", 10000)
    users_db = types.ModuleType(f"{package_name}.users_db")
    setattr(users_db, "UsersDB", object)

    modules = {
        package_name: package,
        "aiohttp": aiohttp,
        "folder_paths": types.ModuleType("folder_paths"),
        "server": server,
        "execution": execution,
        users_db.__name__: users_db,
    }
    environment = {"SECRET_KEY": "history-assets-test", "ACCOUNT_MANAGER_INSTANCE_LOG": ""}
    with patch.dict(sys.modules, modules), patch.dict(os.environ, environment), \
            patch("json.load", return_value=settings):
        return importlib.import_module(f"{package_name}.access_control")


class HistoryAssetsTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.temp_root = self.root / "temp"
        self.output_root = self.root / "output"
        self.source_dir = self.temp_root / "alice" / "2026-07-17" / "alice"
        self.source_dir.mkdir(parents=True)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_temp_reference_is_made_durable_and_rewritten(self):
        source = self.source_dir / "preview.png"
        source.write_bytes(b"preview-data")
        item = {
            "outputs": {
                "1": {
                    "images": [
                        {
                            "filename": "preview.png",
                            "subfolder": "2026-07-17/alice",
                            "type": "temp",
                        }
                    ]
                }
            }
        }

        paths = persist_temp_assets(
            item,
            str(self.temp_root),
            str(self.output_root),
            "alice",
            "2026-07-17/alice/history_assets/prompt-1",
        )

        reference = item["outputs"]["1"]["images"][0]
        destination = self.output_root / reference["subfolder"] / reference["filename"]
        self.assertEqual([str(destination)], persisted_paths(paths))
        self.assertEqual("output", reference["type"])
        self.assertTrue(destination.is_file())
        self.assertEqual(b"preview-data", destination.read_bytes())

        shutil.rmtree(self.temp_root)
        self.assertEqual(b"preview-data", destination.read_bytes())

    def test_missing_temp_file_keeps_original_reference(self):
        reference = {
            "filename": "missing.mp4",
            "subfolder": "2026-07-17/alice",
            "type": "temp",
        }
        item = {"outputs": {"1": {"videos": [reference]}}}

        paths = persist_temp_assets(
            item,
            str(self.temp_root),
            str(self.output_root),
            "alice",
            "2026-07-17/alice/history_assets/prompt-2",
        )

        self.assertEqual([], paths)
        self.assertEqual("temp", reference["type"])

    def test_unowned_base_temp_path_is_not_copied(self):
        foreign_dir = self.temp_root / "2026-07-17" / "bob"
        foreign_dir.mkdir(parents=True)
        (foreign_dir / "foreign.png").write_bytes(b"foreign")
        reference = {
            "filename": "foreign.png",
            "subfolder": "2026-07-17/bob",
            "type": "temp",
        }
        item = {"outputs": {"1": {"images": [reference]}}}

        paths = persist_temp_assets(
            item,
            str(self.temp_root),
            str(self.output_root),
            "alice",
            "2026-07-17/alice/history_assets/prompt-3",
        )

        self.assertEqual([], paths)
        self.assertEqual("temp", reference["type"])

    def test_public_temp_path_for_owned_subfolder_is_persisted(self):
        public_dir = self.temp_root / "public" / "2026-07-17" / "alice"
        public_dir.mkdir(parents=True)
        (public_dir / "preview.png").write_bytes(b"public-preview")
        reference = {
            "filename": "preview.png",
            "subfolder": "2026-07-17/alice",
            "type": "temp",
        }
        item = {"outputs": {"1": {"images": [reference]}}}

        paths = persist_temp_assets(
            item,
            str(self.temp_root),
            str(self.output_root),
            "alice",
            "2026-07-17/alice/history_assets/prompt-4",
        )

        destination = self.output_root / reference["subfolder"] / "preview.png"
        self.assertEqual([str(destination)], persisted_paths(paths))
        self.assertEqual("output", reference["type"])
        self.assertEqual(b"public-preview", destination.read_bytes())

    def test_cached_temp_root_from_another_node_instance_is_found(self):
        cached_dir = self.temp_root / "cached-owner" / "2026-07-17" / "alice"
        cached_dir.mkdir(parents=True)
        (cached_dir / "preview.png").write_bytes(b"cached-preview")
        reference = {
            "filename": "preview.png",
            "subfolder": "2026-07-17/alice",
            "type": "temp",
        }
        item = {"outputs": {"1": {"images": [reference]}}}

        paths = persist_temp_assets(
            item,
            str(self.temp_root),
            str(self.output_root),
            "alice",
            "2026-07-17/alice/history_assets/prompt-5",
        )

        destination = self.output_root / reference["subfolder"] / "preview.png"
        self.assertEqual([str(destination)], persisted_paths(paths))
        self.assertEqual("output", reference["type"])
        self.assertEqual(b"cached-preview", destination.read_bytes())

    def test_registered_external_temp_path_is_used(self):
        external_dir = self.root / "latentsync-temp" / "2026-07-17" / "alice"
        external_dir.mkdir(parents=True)
        source = external_dir / "preview.png"
        source.write_bytes(b"latentsync-preview")
        reference = {
            "id": "asset-reference-1",
            "filename": "preview.png",
            "subfolder": "2026-07-17/alice",
            "type": "temp",
        }
        item = {"outputs": {"1": {"images": [reference]}}}

        assets = persist_temp_assets(
            item,
            str(self.temp_root),
            str(self.output_root),
            "alice",
            "2026-07-17/alice/history_assets/prompt-6",
            {"asset-reference-1": str(source)},
        )

        destination = self.output_root / reference["subfolder"] / "preview.png"
        self.assertEqual([str(destination)], persisted_paths(assets))
        self.assertEqual("output", reference["type"])
        self.assertEqual(b"latentsync-preview", destination.read_bytes())


class HistoryAssetConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)

    def complete_job(self, module, prompt_id):
        temp_root = self.root / "temp"
        output_root = self.root / "output"
        source = temp_root / "alice" / "alice" / f"{prompt_id}.png"
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(b"preview-data")
        saved_output = output_root / "alice" / "saved.png"
        saved_output.parent.mkdir(parents=True, exist_ok=True)
        saved_output.write_bytes(b"normal-output")

        reference = {
            "id": f"asset-{prompt_id}",
            "filename": source.name,
            "subfolder": "alice",
            "type": "temp",
        }
        queue = types.SimpleNamespace(
            mutex=threading.RLock(),
            currently_running={0: (0, prompt_id, {}, {}, [], {}, "user-id")},
            history={},
        )
        access = module.AccessControl.__new__(module.AccessControl)
        access.users_db = types.SimpleNamespace(
            get_user=lambda user_id: (user_id, {"username": "alice"})
        )
        access.server = types.SimpleNamespace(queue_updated=Mock())
        access.scheduler = Mock()
        access.instance_port = 8188
        access.agent_workflow = None
        access.cloud_archive = None
        access._AccessControl__prompt_queue = queue
        access._AccessControl__history_store = module.HistoryStore(
            str(self.root / "history.sqlite3")
        )
        access._AccessControl__get_temp_directory = lambda: str(temp_root)
        access._AccessControl__get_output_directory = lambda: str(output_root)
        access._get_registered_temp_paths = Mock(return_value={})
        access._register_history_assets = Mock()

        access.user_queue_task_done(
            0, {"outputs": {"1": {"images": [reference]}}}, None
        )

        access.scheduler.upsert_asset.assert_called_once_with(
            reference["id"], "user-id", prompt_id, 8188, reference
        )
        access.scheduler.complete.assert_called_once()
        stored = access._AccessControl__history_store.load(100)[prompt_id]
        self.assertEqual(b"normal-output", saved_output.read_bytes())
        self.assertEqual(b"preview-data", source.read_bytes())
        destination = output_root / "alice" / "history_assets" / prompt_id / source.name
        return access, stored["outputs"]["1"]["images"][0], destination

    def test_disabled_persistence_keeps_history_and_existing_files(self):
        module = load_access_control_with_config({"persist_history_assets": False})
        access, reference, destination = self.complete_job(module, "disabled")

        self.assertEqual("temp", reference["type"])
        self.assertEqual("alice", reference["subfolder"])
        self.assertFalse(destination.parents[1].exists())
        access._get_registered_temp_paths.assert_not_called()
        access._register_history_assets.assert_not_called()

        old_asset = destination.parents[1] / "older-job" / "older.png"
        old_asset.parent.mkdir(parents=True)
        old_asset.write_bytes(b"older-preview")
        _, _, next_destination = self.complete_job(module, "disabled-again")
        self.assertFalse(next_destination.exists())
        self.assertEqual(b"older-preview", old_asset.read_bytes())

    def test_enabled_and_missing_setting_keep_existing_behavior(self):
        for prompt_id, settings in (
            ("enabled", {"persist_history_assets": True}),
            ("default", {}),
        ):
            with self.subTest(settings=settings):
                module = load_access_control_with_config(settings)
                access, reference, destination = self.complete_job(module, prompt_id)
                self.assertEqual("output", reference["type"])
                self.assertEqual(
                    f"alice/history_assets/{prompt_id}", reference["subfolder"]
                )
                self.assertEqual(b"preview-data", destination.read_bytes())
                access._register_history_assets.assert_called_once()

    def test_non_boolean_setting_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "persist_history_assets.*boolean"):
            load_access_control_with_config({"persist_history_assets": "false"})


if __name__ == "__main__":
    unittest.main()
