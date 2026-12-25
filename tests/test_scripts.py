"""Скрипты сервера с подменёнными docker, ssh и curl: копия вне сервера и проверка восстановления."""
import gzip
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

DOCKER = """#!/usr/bin/env bash
args="$*"
case "$args" in
  *pg_dump*) echo DUMPDATA ;;
  *"pg_restore -f -"*) cat > /dev/null; printf 'CREATE TABLE users ();\n--\n-- PostgreSQL database dump complete\n--\n' ;;
  *pg_restore*) cat > /dev/null; [ -z "$FAIL_RESTORE" ] ;;
  *"FROM users"*) echo "${USERS:-3}" ;;
  *"FROM alerts"*) echo 2 ;;
  *"FROM rate_history"*) echo 100 ;;
  *alembic_version*) echo 0009 ;;
  *) cat > /dev/null 2>&1 || true ;;
esac
"""

SSH = """#!/usr/bin/env bash
echo "$@" > "$LOG_DIR/ssh-args"
cat > "$LOG_DIR/ssh-stdin"
[ -z "$FAIL_SSH" ]
"""

CURL = """#!/usr/bin/env bash
echo "$@" >> "$LOG_DIR/curl"
"""


def _bin(dir_: Path, name: str, body: str) -> None:
    path = dir_ / name
    path.write_text(body)
    path.chmod(0o755)


@pytest.fixture
def repo(tmp_path):
    if shutil.which("bash") is None:
        pytest.skip("нет bash")
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    for name in ("backup.sh", "restore-check.sh"):
        shutil.copy(ROOT / "scripts" / name, root / "scripts" / name)
    stubs = tmp_path / "bin"
    stubs.mkdir()
    _bin(stubs, "docker", DOCKER)
    _bin(stubs, "ssh", SSH)
    _bin(stubs, "curl", CURL)
    backups = tmp_path / "backups"
    env = {**os.environ, "PATH": f"{stubs}:{os.environ['PATH']}", "LOG_DIR": str(tmp_path), "HOME": str(tmp_path)}
    (root / ".env").write_text(f"BACKUP_DIR={backups}\nBACKUP_TELEGRAM=off\n")
    return root, env, backups, tmp_path


def run(root: Path, script: str, env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(root / "scripts" / script)], env=env, capture_output=True, text=True, timeout=60)


def test_scripts_parse():
    for script in (ROOT / "scripts").glob("*.sh"):
        subprocess.run(["bash", "-n", str(script)], check=True)


def test_backup_without_offsite(repo):
    root, env, backups, logs = repo
    res = run(root, "backup.sh", env)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "OK" in (root / "run" / "backup-status").read_text() and not (logs / "ssh-args").exists()


def test_backup_sends_copy_offsite(repo):
    root, env, backups, logs = repo
    with open(root / ".env", "a") as f:
        f.write("BACKUP_OFFSITE_HOST=root@backup.example\nBACKUP_OFFSITE_KEY=/root/.ssh/contabo_backup\n")
    res = run(root, "backup.sh", env)
    assert res.returncode == 0, res.stdout + res.stderr
    args = (logs / "ssh-args").read_text().split()
    assert args[:2] == ["-i", "/root/.ssh/contabo_backup"] and args[-2] == "root@backup.example"
    # Имя и формат, которые принимает приёмник на сервере для копий: сегодняшняя дата по UTC, SQL в gzip
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    assert re.fullmatch(rf"bankinfo-{today}_[0-9]{{6}}\.sql\.gz", args[-1])
    assert "PostgreSQL database dump complete" in gzip.decompress((logs / "ssh-stdin").read_bytes()).decode()
    assert not list(backups.glob(".offsite-*"))  # временный файл убран
    assert "копия вне сервера OK" in (root / "run" / "backup-status").read_text()


def test_backup_reports_failed_offsite_copy(repo):
    root, env, backups, logs = repo
    with open(root / ".env", "a") as f:
        f.write("BACKUP_OFFSITE_HOST=root@backup.example\nHC_BACKUP_URL=https://hc.example/x\n")
    res = run(root, "backup.sh", {**env, "FAIL_SSH": "1"})
    assert res.returncode == 1
    assert list(backups.glob("bankinfo-*.dump"))  # локальная копия осталась
    assert "НЕ УДАЛАСЬ" in (root / "run" / "backup-status").read_text()
    assert "https://hc.example/x/fail" in (logs / "curl").read_text()


def test_restore_check_ok(repo):
    root, env, backups, logs = repo
    backups.mkdir()
    (backups / "bankinfo-2026-12-01_0330.dump").write_text("x")
    (backups / "bankinfo-2026-12-02_0330-before-abc1234.dump").write_text("x")
    with open(root / ".env", "a") as f:
        f.write("BOT_TOKEN=1:x\nADMIN_IDS=5, 6\n")
    res = run(root, "restore-check.sh", env)
    assert res.returncode == 0, res.stdout + res.stderr
    status = (root / "run" / "restore-status").read_text()
    assert "OK: bankinfo-2026-12-01_0330.dump" in status and "пользователей 3" in status and "схема 0009" in status
    assert "chat_id=5" in (logs / "curl").read_text()


@pytest.mark.parametrize("case", ["no_dumps", "restore_fails", "empty"])
def test_restore_check_failures(repo, case):
    root, env, backups, logs = repo
    backups.mkdir()
    if case != "no_dumps":
        (backups / "bankinfo-2026-12-01_0330.dump").write_text("x")
    extra = {"restore_fails": {"FAIL_RESTORE": "1"}, "empty": {"USERS": "0"}}.get(case, {})
    res = run(root, "restore-check.sh", {**env, **extra})
    assert res.returncode == 1
    assert "НЕ УДАЛАСЬ" in (root / "run" / "restore-status").read_text()


def test_backup_survives_telegram_failure(repo):
    """Бэкап сделан, а Telegram не принял файл: это не «бэкап не удался»."""
    root, env, backups, logs = repo
    _bin(logs / "bin", "curl", "#!/usr/bin/env bash\necho \"$@\" >> \"$LOG_DIR/curl\"\n[[ \"$*\" != *sendDocument* ]]\n")
    (root / ".env").write_text(f"BACKUP_DIR={backups}\nBACKUP_TELEGRAM=daily\nBOT_TOKEN=t\nADMIN_IDS=1\n"
                               "HC_BACKUP_URL=https://hc.example/x\n")
    res = run(root, "backup.sh", env)
    status = (root / "run" / "backup-status").read_text()
    assert res.returncode == 0 and "OK" in status and "копия в Telegram НЕ УШЛА" in status
    assert "https://hc.example/x/fail" not in (logs / "curl").read_text()


DEPLOY_DOCKER = """#!/usr/bin/env bash
case "$*" in
  *State.Health*) echo "${HEALTH:-healthy}" ;;
  *"ps -q"*) echo cid ;;
  *inspect*) echo same-image ;;
esac
"""


def test_deploy_version_follows_running_image(repo):
    """run/version показывает работающую версию: после неудачного деплоя и после rollback это прежняя."""
    root, env, _backups, logs = repo
    _bin(logs / "bin", "docker", DEPLOY_DOCKER)
    shutil.copy(ROOT / "scripts" / "deploy.sh", root / "scripts" / "deploy.sh")
    _bin(root / "scripts", "server-setup.sh", "#!/usr/bin/env bash\n")
    origin = logs / "origin.git"

    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args], cwd=root,
                       check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    git("init", "-q", "--bare", str(origin))
    git("remote", "add", "origin", str(origin))

    def release(name, **extra):
        git("commit", "-q", "--allow-empty", "-m", name)
        git("push", "-q", "origin", "main")
        return run(root, "deploy.sh", {**env, **extra})

    version = root / "run" / "version"
    assert release("первая").returncode == 0 and "первая" in version.read_text()
    assert release("вторая").returncode == 0 and "вторая" in version.read_text()
    assert "первая" in (root / "run" / "version.previous").read_text()
    assert release("сломанная", HEALTH="unhealthy").returncode == 1 and "вторая" in version.read_text()
    res = subprocess.run(["bash", str(root / "scripts" / "deploy.sh"), "rollback"], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "вторая" in version.read_text() and "(откат)" in version.read_text()
