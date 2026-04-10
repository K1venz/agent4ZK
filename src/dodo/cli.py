from __future__ import annotations

import asyncio
import json
from pathlib import Path

import typer

from dodo.core.container import AppContainer
from dodo.core.types import RunInput, RunMode
from dodo.storage.repositories import HybridRuntimeStore, SqliteRuntimeStore

app = typer.Typer(help="Dodo CLI")
inspect_app = typer.Typer(help="Inspect Dodo resources")
config_app = typer.Typer(help="Manage project configuration")
env_app = typer.Typer(help="Manage environment variables")
app.add_typer(inspect_app, name="inspect")
app.add_typer(config_app, name="config")
app.add_typer(env_app, name="env")

_container = AppContainer()


@app.command()
def run(
    input_text: str,
    session_id: str | None = typer.Option(default=None),
    mode: RunMode = typer.Option(default=RunMode.AUTO),
) -> None:
    asyncio.run(_run(input_text=input_text, session_id=session_id, mode=mode))


async def _run(*, input_text: str, session_id: str | None, mode: RunMode) -> None:
    session = (
        await _container.run_service.create_session()
        if session_id is None
        else await _container.runtime_store.get_session(session_id)
    )
    if session is None:
        raise typer.BadParameter(f"unknown session_id: {session_id}")
    result = await _container.run_service.create_run(
        RunInput(
            session_id=session.session_id,
            input_text=input_text,
            mode=mode,
        )
    )
    typer.echo(json.dumps(result.model_dump(mode="json"), ensure_ascii=False, indent=2))


@app.command()
def approve(
    run_id: str,
    approved: bool = typer.Option(True, "--approved/--reject"),
    operator: str = typer.Option("user"),
) -> None:
    result = asyncio.run(
        _container.run_service.approve_run(
            run_id,
            approved=approved,
            operator=operator,
        )
    )
    typer.echo(json.dumps(result.model_dump(mode="json"), ensure_ascii=False, indent=2))


@app.command("init-db")
def init_db() -> None:
    runtime_store = _container.runtime_store
    database_path = _database_path_for_store(runtime_store)
    if database_path is None:
        raise typer.BadParameter(
            "Current runtime store backend is not SQLite-backed. "
            "Set DODO_RUNTIME_STORE_BACKEND=sqlite or hybrid first."
        )
    typer.echo(
        json.dumps(
            {
                "status": "ok",
                "runtime_store_backend": _container.settings.runtime_store_backend,
                "database_path": str(database_path),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


@config_app.command("show")
def config_show() -> None:
    typer.echo(
        json.dumps(
            {
                "config": _container.config_service.load_project_config(),
                "version": _container.config_service.version(),
                "active_settings": _container.settings.model_dump(mode="json"),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


@config_app.command("reload")
def config_reload() -> None:
    settings = _container.reload_configuration()
    typer.echo(
        json.dumps(
            {
                "status": "ok",
                "version": _container.config_service.version(),
                "active_settings": settings.model_dump(mode="json"),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


@env_app.command("list")
def env_list(reveal: bool = typer.Option(False, "--reveal")) -> None:
    typer.echo(
        json.dumps(
            _container.env_service.list_entries(reveal=reveal),
            ensure_ascii=False,
            indent=2,
        )
    )


@env_app.command("set")
def env_set(
    key: str,
    value: str,
    sensitive: bool = typer.Option(False, "--sensitive", help="Encrypt the value with the app master key."),
) -> None:
    typer.echo(
        json.dumps(
            _container.env_service.set_entry(key, value, sensitive=sensitive),
            ensure_ascii=False,
            indent=2,
        )
    )


@env_app.command("delete")
def env_delete(key: str) -> None:
    _container.env_service.delete_entry(key)
    typer.echo(json.dumps({"status": "ok", "key": key}, ensure_ascii=False, indent=2))


@inspect_app.command("run")
def inspect_run(run_id: str) -> None:
    asyncio.run(_inspect_run(run_id))


async def _inspect_run(run_id: str) -> None:
    run = await _container.run_service.get_run(run_id)
    if run is None:
        raise typer.BadParameter(f"unknown run_id: {run_id}")
    events = await _container.run_service.list_events(run_id)
    typer.echo(
        json.dumps(
            {
                "run": run.model_dump(mode="json"),
                "events": [event.model_dump(mode="json") for event in events],
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def main() -> None:
    app()


def _database_path_for_store(runtime_store) -> Path | None:
    if isinstance(runtime_store, SqliteRuntimeStore):
        return runtime_store.database_path
    if isinstance(runtime_store, HybridRuntimeStore):
        return runtime_store.database_path
    return None
