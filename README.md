# ComfyUI Account Manager AGK

A customized fork of ComfyUI Account Manager, a custom node extension that adds
login, admin-managed registration, API tokens, IP filtering, and per-account
asset isolation to ComfyUI.

This README documents only the changes made in this fork, the configuration
options they introduce, and how to install and update it. This fork is not
published to the Comfy Registry: it is installed and updated from Git.

## Changes in this fork

### Stable per-user output folders

With `separate_users` enabled, newly generated files are saved in one folder per
user instead of one folder per day and user:

```text
Before: ComfyUI/output/YYYY-MM-DD/<username>/...
Now:    ComfyUI/output/<username>/...
```

Each user's outputs stay together across days and logins, making them easier to
browse, back up, and clean up.

Backward compatibility:

- Existing files in `ComfyUI/output/YYYY-MM-DD/<username>/` are not moved or
  deleted and remain accessible to their owner and to administrators.
- Saved workflows whose filename prefix still contains the old
  `YYYY-MM-DD/<username>` path are recognized as belonging to that user.
- Ordinary users still cannot access other users' folders.

Implementation: `utils/access_control.py`. Tests:
`tests/test_access_control_paths.py`.

### Optional persistence of history assets

By default, when a job completes, temporary preview images, videos, and audio
referenced by its history are linked or copied into the user's output folder
(`history_assets`) and registered in ComfyUI's asset database. This keeps Job
Queue previews and Media Assets available after temporary files are cleared,
but it uses extra disk space and can duplicate files on filesystems where hard
links are not possible.

The new `persist_history_assets` option controls this behavior:

- `true` (default, also used when the option is missing): temporary media
  referenced by history is preserved as before.
- `false`: no new `history_assets` files are created. Job history and normally
  saved outputs are unaffected, but previews and other temporary media may
  disappear when ComfyUI clears its temp directory.

Existing `history_assets` folders are never deleted automatically. Review and
back them up before removing them manually.

Implementation: option parsing in `utils/config.py`, bypass in
`utils/access_control.py`. Tests: `tests/test_history_assets.py`.

### Compatibility with ComfyUI builds without workflow checkpoints

The `comfy_execution.checkpoint` module is not available in every ComfyUI
release. Its import in `account_manager.py` and `utils/agent_workflow.py` is
now optional:

- If the module exists, the workflow dispatcher is registered and workflow
  pause/resume works normally.
- If it is missing, the extension still starts, logs the warning
  `ComfyUI core has no comfy_execution.checkpoint: workflow pause/resume
  disabled.`, and disables only pause/resume.

### Database retention and compaction

The original extension never removes finished jobs from `scheduler.sqlite3`.
With the distributed queue, every submitted prompt stores its full workflow
(often around 100 KB), so the file grows with every generation. History entries
in `history.sqlite3` also contain the full workflow (often around 250 KB each)
and are kept up to ComfyUI's limit of 10,000. SQLite does not shrink a file
when rows are deleted: freed space is only reused.

Three options, all disabled by default, add periodic maintenance:

- `scheduler_retention_days` deletes finished jobs (`completed`, `failed`,
  `cancelled`, `worker_lost`) older than the given number of days, together
  with their saved job logs and API call logs. Jobs that are queued, running,
  or waiting are never deleted, nor are jobs still needed by API task recovery,
  delivery retry, cloud upload, or disk accounting. Asset ownership records are
  kept, so users keep access to their outputs. Old jobs lose only their stored
  details (`job-logs`, admin monitor details).
- `history_max_items` lowers the number of history entries kept in memory and
  in `history.sqlite3`. The oldest entries are removed first. Output files are
  not deleted.
- `database_vacuum` runs SQLite `VACUUM` to shrink a file when at least 25% of
  it (and at least 16 MB) is free space. On the scheduler it runs only when no
  job is queued or running (a `running` row without a heartbeat for 10 minutes
  is considered a leftover of a dead worker). Writers wait during the vacuum,
  which takes about a second on a 350 MB file.

Maintenance runs in a background thread 2 minutes after ComfyUI starts and then
every 24 hours. With multiple ComfyUI instances a lock file
(`database_maintenance.lock`) ensures that only one instance runs it at a time.
Results are written to the ComfyUI log.

Example on a real installation: with `scheduler_retention_days: 30` the
scheduler went from 351 MB to 210 MB; with `history_max_items: 100` the history
went from 48 MB to 23 MB.

Implementation: `utils/db_maintenance.py`, `utils/history_store.py`, and
`utils/access_control.py`. Tests: `tests/test_db_maintenance.py`.

### Compatibility with aiohttp 3.14

aiohttp 3.14 removed `aiohttp.streams.AsyncStreamReaderMixin`, which the upload
monitor used, and the extension failed to load. `utils/upload_monitor.py` now
uses an equivalent local implementation when the class is missing, and keeps
using the original class on older aiohttp versions.

### Fork identity

`pyproject.toml` uses the package name `comfyui-account-manager-agk`, its own
repository URL and icon, and no `PublisherId`. ComfyUI Manager therefore treats
the fork as a Git-installed node and never replaces it with the Registry
package. Internal routes and node names are unchanged, so do not install the
original extension and this fork at the same time.

## Configuration

Settings are read from `config.json` in the extension folder. Restart ComfyUI
after every change; with multiple ComfyUI instances, restart all of them.

### New options

| Option | Type | Default | Purpose |
| --- | --- | --- | --- |
| `persist_history_assets` | boolean | `true` | Preserve temporary media referenced by job history in `history_assets` (`true`) or skip it to save disk space (`false`). |
| `scheduler_retention_days` | integer | `0` (disabled) | Delete finished scheduler jobs older than this number of days. |
| `history_max_items` | integer | `0` (ComfyUI limit, 10,000) | Maximum number of history entries; values above 10,000 have no effect. |
| `database_vacuum` | boolean | `false` | Periodically shrink the scheduler and history databases when they contain a lot of free space. |

Use JSON booleans and integers without quotes. Invalid values (for example
`"false"` or `-1`) stop the extension at startup with an error such as
`persist_history_assets must be a boolean in config.json`.

### Values changed in the shipped `config.json`

| Option | Value | Purpose |
| --- | --- | --- |
| `persist_history_assets` | `false` | Avoid duplicate media files in user output folders. |
| `scheduler_retention_days` | `30` | Keep one month of finished jobs. |
| `history_max_items` | `200` | Keep the history database around 50 MB. |
| `database_vacuum` | `true` | Return space freed by the two options above to the disk. |
| `free_memory_on_logout` | `true` | Allow logout requests to free memory and unload models. |
| `manager_admin_only` | `false` | Allow non-admin users to open ComfyUI Manager. |

Notes:

- `free_memory_on_logout: true` alone does not free memory. The `/logout`
  request must also include `free_memory=true` and/or `unload_models=true`
  (for example `/logout?free_memory=true&unload_models=true`). The default
  logout button does not send these parameters.
- `manager_admin_only: false` removes this extension's admin-only restriction
  on ComfyUI Manager routes; ComfyUI Manager's own `security_level` still
  applies. On a shared installation, set it to `true` so that only
  administrators can install or update custom nodes.

Relevant excerpt:

```json
{
  "history_db": "history.sqlite3",
  "history_max_items": 200,
  "persist_history_assets": false,
  "scheduler_db": "scheduler.sqlite3",
  "scheduler_retention_days": 30,
  "database_vacuum": true,
  "free_memory_on_logout": true,
  "separate_users": true,
  "manager_admin_only": false
}
```

`config.json` is tracked in this public repository: never put secrets in it.
Keys, users, and databases (`secret_key.txt`, `users_db.json`, `*.sqlite3`)
are ignored by Git and created locally.

## Install

From ComfyUI Manager, choose **Install via Git URL** and enter:

```text
https://github.com/AndreaGiulianoK/ComfyUI-Account-Manager-AGK.git
```

This Manager feature requires a permissive `security_level` (for example
`weak`, or `normal-` when ComfyUI listens only on localhost). Alternatively,
install manually:

```bash
cd ComfyUI/custom_nodes
git clone https://github.com/AndreaGiulianoK/ComfyUI-Account-Manager-AGK.git
cd ComfyUI-Account-Manager-AGK
pip install -r requirements.txt
```

Restart ComfyUI, open the Web UI, and register the first account. The first
registered account becomes the administrator. If you are replacing the original
extension, follow [Migrating from the original extension](#migrating-from-the-original-extension)
before the first start to keep existing users and data.

## Migrating from the original extension

The fork reads the same data files as the original extension, so existing
accounts, passwords, API tokens, history, and queue data can be reused by
copying them into the new folder. Generated files in `ComfyUI/output/` and
per-user workflows and settings in `ComfyUI/user/` are managed by ComfyUI and
are not touched by the migration.

1. Stop every ComfyUI instance, including those started by
   `manage_comfyui.sh`. SQLite databases must not be in use while copying.
2. Move the original extension out of `custom_nodes` so that it is no longer
   loaded, and keep it as a backup. Its folder is usually
   `ComfyUI-Account-Manager` (Git install) or `comfyui-account-manager`
   (Registry install):

   ```bash
   cd ComfyUI/custom_nodes
   mv ComfyUI-Account-Manager ../account-manager-original-backup
   ```

   Do not just disable it in ComfyUI Manager: the two extensions must never be
   loaded together.
3. Install the fork as described in [Install](#install), but do not start
   ComfyUI yet.
4. Copy the local data from the backup into the fork folder:

   ```bash
   cd ComfyUI/custom_nodes/ComfyUI-Account-Manager-AGK
   OLD=../../account-manager-original-backup
   for item in users_db.json secret_key.txt scheduler_secret.txt \
       whitelist.txt blacklist.txt .env admin_bridge.key \
       history.sqlite3* scheduler.sqlite3* agent_tasks.sqlite3* \
       port_leases.sqlite3* monitor.sqlite3* \
       workflow_checkpoints cloud_upload_checkpoints logs; do
     for path in "$OLD"/$item; do
       if [ -e "$path" ]; then cp -a "$path" .; fi
     done
   done
   ```

   Files that do not exist in your installation are skipped. What they hold:

   | File | Content | If missing |
   | --- | --- | --- |
   | `users_db.json` | Accounts and password hashes | All accounts are lost; the first new registration becomes administrator. |
   | `secret_key.txt` | JWT signing key | Users must log in again and API tokens stop working. |
   | `scheduler_secret.txt` | Internal signing and encryption secret | Pending API task recoveries cannot be decrypted. |
   | `history.sqlite3*` | Job history | The Job Queue history starts empty. |
   | `scheduler.sqlite3*`, `agent_tasks.sqlite3*`, `port_leases.sqlite3*` | Distributed queue, job logs, recovery checkpoints | Queue and recovery state are lost. |
   | `whitelist.txt`, `blacklist.txt` | IP filters | No IP filtering. |
   | Other files and folders | Monitor data, workflow checkpoints, OSS upload state, logs | Optional. |

   Copy the `-wal` and `-shm` files together with each database (the
   `sqlite3*` patterns do this). If the secret key is provided through the
   `SECRET_KEY` environment variable instead of `secret_key.txt`, keep that
   variable unchanged.
5. Do not copy the old `config.json` over the fork's file. Compare them and
   transfer your own values (paths, limits, `gpu_node_types`, IP and HTTPS
   settings), then review the options described in
   [Configuration](#configuration):

   ```bash
   diff "$OLD"/config.json config.json
   ```

6. Install the dependencies in ComfyUI's Python environment if the Manager did
   not already do it (`pip install -r requirements.txt`), then start ComfyUI.
7. Verify that you can log in with an existing account, that the history and
   existing outputs are visible, and that new outputs are saved in
   `ComfyUI/output/<username>/`. Old outputs remain in their date folders.

Keep the backup folder outside `custom_nodes` until everything works. To roll
back, stop ComfyUI, move the fork out of `custom_nodes`, and move the backup
back to its original name.

## Update

Use **Update** in ComfyUI Manager, then restart ComfyUI. The Manager runs
`git pull` from this repository.

Do not edit tracked files inside `custom_nodes`, otherwise the pull can fail.
Make changes in a separate clone, run the tests, push them to this repository,
and then update from the Manager. Ignored local data (keys, users, databases)
is kept across updates; back it up before updating.

## License

GPL-3.0, see `LICENSE`.
