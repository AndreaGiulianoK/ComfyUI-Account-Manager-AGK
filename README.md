<p align="center">
  <img src="icon.png" alt="ComfyUI Account Manager AGK" width="120">
</p>

<h1 align="center">ComfyUI Account Manager AGK</h1>

<p align="center">
  A customized fork of ComfyUI Account Manager: login, admin-managed
  registration, API tokens, IP filtering, and per-account asset isolation for
  ComfyUI.
</p>

<p align="center">
  <img alt="License GPL-3.0" src="https://img.shields.io/badge/license-GPL--3.0-blue">
  <img alt="ComfyUI custom node" src="https://img.shields.io/badge/ComfyUI-custom%20node-6f42c1">
  <img alt="Install from Git" src="https://img.shields.io/badge/install-Git%20URL-2ea44f">
  <img alt="aiohttp 3.14 compatible" src="https://img.shields.io/badge/aiohttp-3.14%20ready-orange">
</p>

This README documents only what this fork changes, the configuration options
it introduces, and how to install, migrate, and update it.

> [!NOTE]
> The fork is not published to the Comfy Registry. It is installed and updated
> from Git, through ComfyUI Manager or manually.

## 📑 Contents

- [✨ Changes at a glance](#changes)
- [📂 Outputs and media](#outputs-and-media)
- [🗄️ Database maintenance](#database-maintenance)
- [🧩 Compatibility](#compatibility)
- [⚙️ Configuration](#configuration)
- [📦 Install](#install)
- [🔁 Migrating from the original extension](#migrating)
- [⬆️ Update](#update)
- [📜 License](#license)

<a id="changes"></a>
## ✨ Changes at a glance

**📂 Outputs and media**

- [Stable per-user output folders](#per-user-output-folders):
  `output/<username>/` instead of `output/YYYY-MM-DD/<username>/`.
- [Optional persistence of history assets](#history-assets-persistence):
  the `persist_history_assets` option.

**🗄️ Database maintenance**

- [Scheduler job retention](#scheduler-retention): the
  `scheduler_retention_days` option.
- [Lower history limit](#history-limit): the `history_max_items` option.
- [Cleanup of orphaned history assets](#history-assets-cleanup): the
  `history_assets_cleanup` option.
- [Automatic database compaction](#database-vacuum): the `database_vacuum`
  option.

**🧩 Compatibility**

- [ComfyUI builds without workflow checkpoints](#checkpoint-compatibility).
- [Queued jobs start immediately on newer ComfyUI](#queue-wakeup), with a
  startup cleanup of jobs left running by a dead process.
- [aiohttp 3.14](#aiohttp-compatibility).
- [Own fork identity for ComfyUI Manager](#fork-identity).

---

<a id="outputs-and-media"></a>
## 📂 Outputs and media

<a id="per-user-output-folders"></a>
### 🗂️ Stable per-user output folders

With `separate_users` enabled, newly generated files are saved in one folder
per user instead of one folder per day and user:

```text
Before: ComfyUI/output/YYYY-MM-DD/<username>/...
Now:    ComfyUI/output/<username>/...
```

Each user's outputs stay together across days and logins, so they are easier
to browse, back up, and clean up.

Backward compatibility:

- ✅ Existing files in `ComfyUI/output/YYYY-MM-DD/<username>/` are not moved or
  deleted and remain accessible to their owner and to administrators.
- ✅ Saved workflows whose filename prefix still contains the old
  `YYYY-MM-DD/<username>` path are recognized as belonging to that user.
- 🔒 Ordinary users still cannot access other users' folders.

Code: `utils/access_control.py`. Tests: `tests/test_access_control_paths.py`.

<a id="history-assets-persistence"></a>
### 🖼️ Optional persistence of history assets

When a job completes, the original extension links or copies the temporary
preview images, videos, and audio referenced by its history into
`output/<username>/history_assets/<prompt_id>/` and registers them in ComfyUI's
asset database. Job Queue previews and Media Assets therefore survive the
cleanup of ComfyUI's temp folder, at the cost of extra disk space and of
duplicate files where hard links are not possible.

The `persist_history_assets` option controls this behavior:

| Value | Effect |
| --- | --- |
| `true` (default, also when missing) | Temporary media referenced by history is preserved, as in the original. |
| `false` | No new `history_assets` files are created. History and normally saved outputs are unaffected, but previews and other temporary media may disappear when ComfyUI clears its temp folder. |

> [!TIP]
> Deleting history entries does not delete their `history_assets` folders.
> Enable [`history_assets_cleanup`](#history-assets-cleanup) to remove them
> automatically.

Code: `utils/config.py`, `utils/access_control.py`. Tests:
`tests/test_history_assets.py`.

---

<a id="database-maintenance"></a>
## 🗄️ Database maintenance

<a id="why-databases-grow"></a>
### 📈 Why the databases grow

| Database | What it stores | Original behavior |
| --- | --- | --- |
| `scheduler.sqlite3` | One row per submitted job with its full workflow (often about 100 KB), plus job and API logs | Finished jobs are never deleted. |
| `history.sqlite3` | One entry per completed job with its full workflow and outputs (often about 250 KB) | Up to ComfyUI's limit of 10,000 entries. |

SQLite also never shrinks a file when rows are deleted: the freed space is only
reused. The fork adds four maintenance options, all disabled by default, that
can be combined freely.

<a id="scheduler-retention"></a>
### 🧹 Scheduler job retention: `scheduler_retention_days`

Deletes finished jobs (`completed`, `failed`, `cancelled`, `worker_lost`) older
than the given number of days, together with their job logs and API call logs.

Never deleted:

- 🛡️ jobs that are queued, waiting, or running;
- 🛡️ jobs still needed by API task recovery, delivery retry, cloud upload, or
  disk accounting.

Asset ownership records are kept, so users keep access to their outputs. Old
jobs lose only their stored details (`job-logs`, admin monitor details).

<a id="history-limit"></a>
### 🕘 Lower history limit: `history_max_items`

Lowers the number of history entries kept in memory and in `history.sqlite3`.
The oldest entries are removed first. Values above 10,000 have no effect.

- At startup only the newest entries are loaded.
- The database is trimmed at the next completed job or maintenance run,
  whichever comes first.
- Output files are not deleted; for `history_assets` folders see the next
  option.

<a id="history-assets-cleanup"></a>
### 🗑️ Cleanup of orphaned history assets: `history_assets_cleanup`

Deletes `output/<username>/history_assets/<prompt_id>/` folders whose
`prompt_id` is no longer in `history.sqlite3`, whatever removed the entry:

- the `history_max_items` limit;
- deleting one entry or clearing the history in the UI;
- folders left over from earlier.

Their records in ComfyUI's asset database (Media Assets) and in the scheduler
asset index are removed too, so no entry points to a missing file. The option
works whatever the value of `persist_history_assets`.

> [!NOTE]
> Folders changed in the last hour are skipped, because media is copied before
> the history entry is saved. Normal outputs outside `history_assets` are never
> touched.

<a id="database-vacuum"></a>
### 📦 Automatic compaction: `database_vacuum`

Runs SQLite `VACUUM` to shrink a database file when at least 25% of it, and at
least 16 MB, is free space.

- On `history.sqlite3` it runs whenever that threshold is met.
- On `scheduler.sqlite3` it runs only when no job is queued or running. A
  `running` row without a heartbeat for 10 minutes is treated as a leftover of
  a dead worker and does not block it.
- Writers wait during the vacuum, which takes about one second on a 350 MB
  file.

<a id="maintenance-schedule"></a>
### ⏱️ When maintenance runs

```mermaid
flowchart LR
    A[ComfyUI starts] -->|after 2 minutes| B[Prune old scheduler jobs]
    B --> C[Trim history]
    C --> D[Remove orphaned history_assets]
    D --> E[VACUUM fragmented databases]
    E -->|every 24 hours| B
```

Maintenance runs in a background thread. Each step runs only if its option is
enabled. With multiple ComfyUI instances, the lock file
`database_maintenance.lock` ensures that only one instance runs it at a time.
Results are written to the ComfyUI log, for example
`Removed 1270 finished scheduler jobs older than 30 days` or
`Compacted …/scheduler.sqlite3`.

> [!WARNING]
> Deletions cannot be undone. Back up `scheduler.sqlite3`, `history.sqlite3`,
> and the `history_assets` folders before enabling these options for the first
> time on an existing installation.

Code: `utils/db_maintenance.py`, `utils/history_store.py`,
`utils/access_control.py`. Tests: `tests/test_db_maintenance.py`.

---

<a id="compatibility"></a>
## 🧩 Compatibility

<a id="checkpoint-compatibility"></a>
### 🧷 ComfyUI builds without workflow checkpoints

The `comfy_execution.checkpoint` module is not available in every ComfyUI
release. Its import in `account_manager.py`, `utils/agent_workflow.py`, and
`utils/wan_workflow.py` is optional:

- ✅ If the module exists, the workflow dispatcher is registered and workflow
  pause/resume works normally.
- ⚠️ If it is missing, the extension still starts, logs
  `ComfyUI core has no comfy_execution.checkpoint: workflow pause/resume
  disabled.`, and disables only pause/resume.

<a id="queue-wakeup"></a>
### ⏰ Queued jobs stuck as pending

Newer ComfyUI releases no longer poll the queue: when idle, the prompt worker
sleeps until the queue signals a change, and otherwise wakes up only every
1000 seconds. The shared scheduler queue did not send that signal, so a job
could stay **pending** for up to about 16 minutes. The fork now:

- 🔔 wakes the ComfyUI worker on every enqueue;
- 🔁 wakes it again at each heartbeat (`worker_heartbeat_seconds`) while the
  scheduler holds queued jobs, so jobs added by other instances or by recovery
  start too;
- 🧹 at startup, runs the heartbeat check at once and closes as `worker_lost`
  any `running` job that no live worker owns and that has been silent for
  longer than the stale timeout, instead of waiting the usual 10 minutes.
  Jobs owned by a live instance are never touched.

Older ComfyUI releases, which poll the queue, are not affected by the extra
signal.

> [!NOTE]
> `scheduler.sqlite3`, its `-wal` file, and `scheduler.sqlite3.recovery.lock`
> change every few seconds even when nothing runs. This is expected: the
> worker heartbeat writes to the database every `worker_heartbeat_seconds`, and
> the API result recovery thread takes the lock every 5 seconds.

<a id="aiohttp-compatibility"></a>
### 🌐 aiohttp 3.14

aiohttp 3.14 removed `aiohttp.streams.AsyncStreamReaderMixin`, which the
upload monitor used, and the extension failed to load. `utils/upload_monitor.py`
now uses an equivalent local implementation when the class is missing, and
keeps using the original class on older aiohttp versions.

<a id="fork-identity"></a>
### 🏷️ Fork identity

`pyproject.toml` uses the package name `comfyui-account-manager-agk`, its own
repository URL and icon, and no `PublisherId`. ComfyUI Manager therefore treats
the fork as a Git-installed node and never replaces it with the Registry
package.

> [!CAUTION]
> Internal routes and node names are unchanged: never install the original
> extension and this fork at the same time.

---

<a id="configuration"></a>
## ⚙️ Configuration

Settings are read from `config.json` in the extension folder. Restart ComfyUI
after every change; with multiple ComfyUI instances, restart all of them.

<a id="new-options"></a>
### 🆕 New options

| Option | Type | Default | Purpose | Details |
| --- | --- | --- | --- | --- |
| `persist_history_assets` | boolean | `true` | Preserve temporary media referenced by history in `history_assets`. | [↗](#history-assets-persistence) |
| `scheduler_retention_days` | integer | `0` (disabled) | Delete finished scheduler jobs older than this number of days. | [↗](#scheduler-retention) |
| `history_max_items` | integer | `0` (ComfyUI limit, 10,000) | Maximum number of history entries. | [↗](#history-limit) |
| `history_assets_cleanup` | boolean | `false` | Delete `history_assets` folders, and their Media Assets records, whose history entry no longer exists. | [↗](#history-assets-cleanup) |
| `database_vacuum` | boolean | `false` | Shrink the scheduler and history databases when they contain a lot of free space. | [↗](#database-vacuum) |

Use JSON booleans and integers without quotes. Invalid values (for example
`"false"` or `-1`) stop the extension at startup with an error such as
`persist_history_assets must be a boolean in config.json`.

<a id="shipped-values"></a>
### 🎛️ Values changed in the shipped `config.json`

| Option | Value | Purpose |
| --- | --- | --- |
| `persist_history_assets` | `false` | Avoid duplicate media files in user output folders. |
| `scheduler_retention_days` | `30` | Keep one month of finished jobs. |
| `history_max_items` | `200` | Keep the history database around 50 MB. |
| `database_vacuum` | `true` | Return the space freed by the options above to the disk. |
| `free_memory_on_logout` | `true` | Allow logout requests to free memory and unload models. |
| `manager_admin_only` | `false` | Allow non-admin users to open ComfyUI Manager. |

`history_assets_cleanup` is present with its default value `false`.

Notes on the last two options:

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
  "history_assets_cleanup": false,
  "scheduler_db": "scheduler.sqlite3",
  "scheduler_retention_days": 30,
  "database_vacuum": true,
  "free_memory_on_logout": true,
  "separate_users": true,
  "manager_admin_only": false
}
```

> [!IMPORTANT]
> `config.json` is tracked in this public repository: never put secrets in it.
> Keys, users, and databases (`secret_key.txt`, `users_db.json`, `*.sqlite3`)
> are ignored by Git and created locally.

---

<a id="install"></a>
## 📦 Install

**From ComfyUI Manager:** choose **Install via Git URL** and enter:

```text
https://github.com/AndreaGiulianoK/ComfyUI-Account-Manager-AGK.git
```

This Manager feature requires a permissive `security_level` (for example
`weak`, or `normal-` when ComfyUI listens only on localhost).

**Manually:**

```bash
cd ComfyUI/custom_nodes
git clone https://github.com/AndreaGiulianoK/ComfyUI-Account-Manager-AGK.git
cd ComfyUI-Account-Manager-AGK
pip install -r requirements.txt
```

Restart ComfyUI, open the Web UI, and register the first account. The first
registered account becomes the administrator.

> [!TIP]
> Replacing the original extension? Follow
> [Migrating from the original extension](#migrating) before the first start
> to keep existing users and data.

---

<a id="migrating"></a>
## 🔁 Migrating from the original extension

The fork reads the same data files as the original extension, so existing
accounts, passwords, API tokens, history, and queue data can be reused by
copying them into the new folder. Generated files in `ComfyUI/output/` and
per-user workflows and settings in `ComfyUI/user/` are managed by ComfyUI and
are not touched by the migration.

```mermaid
flowchart LR
    A[Stop ComfyUI] --> B[Move the original out of custom_nodes]
    B --> C[Install the fork]
    C --> D[Copy users, keys, databases]
    D --> E[Merge config.json]
    E --> F[Start and verify]
```

**1. Stop every ComfyUI instance**, including those started by
`manage_comfyui.sh`. SQLite databases must not be in use while copying.

**2. Move the original extension out of `custom_nodes`** so that it is no
longer loaded, and keep it as a backup. Its folder is usually
`ComfyUI-Account-Manager` (Git install) or `comfyui-account-manager`
(Registry install):

```bash
cd ComfyUI/custom_nodes
mv ComfyUI-Account-Manager ../account-manager-original-backup
```

> [!CAUTION]
> Do not just disable it in ComfyUI Manager: the two extensions must never be
> loaded together.

**3. Install the fork** as described in [Install](#install), but do not start
ComfyUI yet.

**4. Copy the local data** from the backup into the fork folder:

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

Copy the `-wal` and `-shm` files together with each database (the `sqlite3*`
patterns do this). If the secret key is provided through the `SECRET_KEY`
environment variable instead of `secret_key.txt`, keep that variable unchanged.

**5. Merge `config.json`.** Do not copy the old file over the fork's one.
Compare them and transfer your own values (paths, limits, `gpu_node_types`, IP
and HTTPS settings), then review the options described in
[Configuration](#configuration):

```bash
diff "$OLD"/config.json config.json
```

> [!WARNING]
> The shipped `config.json` enables [database maintenance](#database-maintenance).
> On the first start it deletes finished jobs older than 30 days and history
> beyond 200 entries. Back up the databases, or adjust these values, first.

**6. Install the dependencies** in ComfyUI's Python environment if the Manager
did not already do it (`pip install -r requirements.txt`), then start ComfyUI.

**7. Verify** that you can log in with an existing account, that the history
and existing outputs are visible, and that new outputs are saved in
`ComfyUI/output/<username>/`. Old outputs remain in their date folders.

**Rollback:** keep the backup folder outside `custom_nodes` until everything
works. To roll back, stop ComfyUI, move the fork out of `custom_nodes`, and
move the backup back to its original name.

---

<a id="update"></a>
## ⬆️ Update

This fork is not in the ComfyUI Manager catalog or in the Comfy Registry, so
the **Custom Nodes Manager** list does not show it, not even under
*Installed*. The Manager still detects the Git checkout and can update it.
Use one of these methods, then restart ComfyUI:

- 🖱️ **Update All** in ComfyUI Manager: it also runs `git pull` on Git
  installs that are not in the catalog, including this fork.
- ⌨️ ComfyUI Manager CLI, to update only this extension:

  ```bash
  cd ComfyUI/custom_nodes/comfyui-manager
  python cm-cli.py update ComfyUI-Account-Manager-AGK
  ```

- 🔧 Plain Git:

  ```bash
  cd ComfyUI/custom_nodes/ComfyUI-Account-Manager-AGK
  git pull --ff-only
  ```

> [!NOTE]
> The catalog entry *ComfyUI-Account-Manager* is the original extension
> (`magicwang1111`), not this fork. Do not install it next to the fork.

> [!WARNING]
> Do not edit tracked files inside `custom_nodes`, otherwise the pull can fail.
> Make changes in a separate clone, run the tests, push them to this
> repository, and then update from the Manager.

Ignored local data (keys, users, databases) is kept across updates; back it up
before updating.

---

<a id="license"></a>
## 📜 License

GPL-3.0, see [`LICENSE`](LICENSE).
