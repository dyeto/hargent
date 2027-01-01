"""`hargent --version`, `init`, `db upgrade`, `admin create-user`."""

from __future__ import annotations

import asyncio
import io

import pytest

from hargent import Hargent
from hargent.cli import main
from hargent.config.loader import load_config
from hargent.config.settings import Settings
from tests.conftest import running

PASSWORD = "correct-horse-battery"


def test_version(capsys):
    from hargent import __version__

    with pytest.raises(SystemExit) as exit_:
        main(["--version"])
    assert exit_.value.code == 0
    assert capsys.readouterr().out == f"hargent {__version__}\n"


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HARGENT_DATA_DIR", str(tmp_path / "data"))
    return tmp_path


def test_init_writes_files_once(folder, capsys):
    main(["init"])
    assert "created" in capsys.readouterr().out
    env = (folder / ".env").read_text()
    assert "HARGENT_SECRET_KEY=" in env and oct((folder / ".env").stat().st_mode)[-3:] == "600"
    assert [a.name for a in load_config(folder / "hargent.yaml").agents] == ["assistant"]
    (folder / "hargent.yaml").write_text("agents: []\n")
    main(["init"])
    assert "kept" in capsys.readouterr().out
    assert (folder / "hargent.yaml").read_text() == "agents: []\n"
    assert (folder / ".env").read_text() == env


def test_db_upgrade(folder, capsys):
    main(["db", "upgrade"])
    assert "Database is up to date" in capsys.readouterr().out
    assert (folder / "data" / "hargent.db").exists()


async def test_created_admin_signs_in_without_setup(folder, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))
    await asyncio.to_thread(
        main, ["admin", "create-user", "--email", "ops@example.com", "--admin", "--password-stdin"]
    )
    assert "Created admin ops@example.com" in capsys.readouterr().out
    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))
    with pytest.raises(SystemExit, match="already exists"):
        await asyncio.to_thread(
            main, ["admin", "create-user", "--email", "ops@example.com", "--password-stdin"]
        )

    h = Hargent(settings=Settings(_env_file=None))
    async with running(h, setup=False) as (api, _):
        assert h.services.auth.setup_token is None
        r = await api.post("/auth/local/login", {"email": "ops@example.com", "password": PASSWORD})
        assert r.status_code == 200, r.text
        me = (await api.get("/api/v1/me")).json()
        assert me["roles"] == ["admin"]


def test_short_password_is_refused(folder, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("short\n"))
    with pytest.raises(SystemExit, match="at least"):
        main(["admin", "create-user", "--email", "a@example.com", "--password-stdin"])


def test_health(folder, monkeypatch, capsys):
    main(["health"])  # SQLite in the data folder answers
    monkeypatch.setenv("HARGENT_DATABASE_URL", "postgresql://hargent:x@127.0.0.1:1/none")
    with pytest.raises(SystemExit) as exc:
        main(["health"])
    assert exc.value.code == 1 and "hargent health: database:" in capsys.readouterr().err

    monkeypatch.delenv("HARGENT_DATABASE_URL")
    monkeypatch.setenv("HARGENT_EXECUTOR", "worker")
    monkeypatch.setenv("HARGENT_REDIS_URL", "redis://127.0.0.1:1/0")
    with pytest.raises(SystemExit) as exc:
        main(["health"])
    assert exc.value.code == 1 and "hargent health: redis:" in capsys.readouterr().err


def test_health_with_postgres_and_redis(folder, monkeypatch, backends):
    if backends is None:
        pytest.skip("needs Postgres and Redis")
    monkeypatch.setenv("HARGENT_DATABASE_URL", backends.database_url)
    monkeypatch.setenv("HARGENT_EXECUTOR", "worker")
    monkeypatch.setenv("HARGENT_REDIS_URL", backends.redis_url)
    main(["health"])
