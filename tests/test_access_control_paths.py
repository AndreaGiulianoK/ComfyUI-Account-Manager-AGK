import contextvars
import importlib
import pathlib
import sys
import types
import unittest


plugin_root = pathlib.Path(__file__).parents[1]
package_name = "account_manager_access_control_tests"
package = types.ModuleType(package_name)
package.__path__ = [str(plugin_root)]
sys.modules[package_name] = package

utils_package = types.ModuleType(f"{package_name}.utils")
utils_package.__path__ = [str(plugin_root / "utils")]
sys.modules[utils_package.__name__] = utils_package

AccessControl = importlib.import_module(
    f"{package_name}.utils.access_control"
).AccessControl


class FakeUsersDB:
    @staticmethod
    def get_user(user_id=None):
        return user_id, {"username": "alice"}


def make_access_control():
    access_control = AccessControl.__new__(AccessControl)
    access_control.users_db = FakeUsersDB()
    access_control._current_user = contextvars.ContextVar(
        "access_control_test_user", default="user-id"
    )
    access_control.__current_user_id = None
    access_control._AccessControl__get_output_directory = lambda: "/ComfyUI/output"
    return access_control


class AccessControlPathTests(unittest.TestCase):
    def setUp(self):
        self.access_control = make_access_control()

    def test_user_output_path_is_stable_without_a_date(self):
        self.assertEqual("alice", self.access_control._get_user_path_prefix())
        self.assertEqual(
            "/ComfyUI/output/alice",
            self.access_control.get_user_output_directory(),
        )

    def test_new_filename_prefix_uses_the_stable_user_folder(self):
        self.assertEqual(
            "alice/checkpoints/model",
            self.access_control._with_user_prefix("checkpoints/model"),
        )

    def test_saved_date_prefixed_workflows_remain_recognized(self):
        legacy_prefix = "2026-10-05/alice/checkpoints/model"
        self.assertTrue(
            self.access_control._is_current_user_prefix(legacy_prefix)
        )
        self.assertEqual(
            legacy_prefix,
            self.access_control._with_user_prefix(legacy_prefix),
        )
        self.assertTrue(
            self.access_control._can_access_output_subfolder(
                "2026-10-05/alice/checkpoints", "user-id"
            )
        )

    def test_output_access_accepts_stable_user_folder_only(self):
        self.assertTrue(
            self.access_control._can_access_output_subfolder(
                "alice/checkpoints", "user-id"
            )
        )
        self.assertFalse(
            self.access_control._can_access_output_subfolder(
                "bob/checkpoints", "user-id"
            )
        )


if __name__ == "__main__":
    unittest.main()
