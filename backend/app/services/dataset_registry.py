from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.config import settings
from app.services.demo_data import ensure_demo_warehouse
from app.services.ops_demo_data import ensure_ops_warehouse


@dataclass(frozen=True)
class DatasetSpec:
    id: str
    name: str
    description: str
    database_url: str
    semantic_path: str
    starter_questions: list[str]
    bootstrap: str = ""


def _sqlite_url(path: Path) -> str:
    return f"sqlite:///{path.resolve().as_posix()}"


def _abs_path(path_value: str, base_dir: Path) -> Path:
    path = Path(path_value)
    return path if path.is_absolute() else (base_dir / path).resolve()


def _parse_dataset_item(item: dict[str, Any], base_dir: Path) -> DatasetSpec:
    dataset_id = str(item.get("id", "")).strip()
    if not dataset_id:
        raise ValueError("dataset.id is required")

    name = str(item.get("name") or dataset_id).strip()
    description = str(item.get("description") or "").strip()
    starter_questions = [str(x).strip() for x in (item.get("starter_questions") or []) if str(x).strip()]

    database_url = str(item.get("database_url") or "").strip()
    sqlite_path = str(item.get("sqlite_path") or "").strip()
    if not database_url:
        if not sqlite_path:
            raise ValueError(f"dataset {dataset_id}: either database_url or sqlite_path is required")
        database_url = _sqlite_url(_abs_path(sqlite_path, base_dir))

    semantic_path = str(item.get("semantic_path") or "").strip()
    if not semantic_path:
        raise ValueError(f"dataset {dataset_id}: semantic_path is required")
    semantic_path = str(_abs_path(semantic_path, base_dir))

    return DatasetSpec(
        id=dataset_id,
        name=name,
        description=description,
        database_url=database_url,
        semantic_path=semantic_path,
        starter_questions=starter_questions,
        bootstrap=str(item.get("bootstrap") or "").strip(),
    )


def _load_specs_from_config() -> dict[str, DatasetSpec]:
    config_path = Path(settings.datasets_config_path).resolve()
    if not config_path.exists():
        raise ValueError(f"datasets config not found: {config_path}")

    payload = json.loads(config_path.read_text(encoding="utf-8-sig"))
    datasets = payload.get("datasets", [])
    if not isinstance(datasets, list):
        raise ValueError(f"invalid datasets config: {config_path}")

    specs: dict[str, DatasetSpec] = {}
    for raw in datasets:
        if not isinstance(raw, dict):
            continue
        spec = _parse_dataset_item(raw, config_path.parent)
        specs[spec.id] = spec
    return specs


def get_dataset_specs() -> dict[str, DatasetSpec]:
    specs = _load_specs_from_config()
    if not specs:
        config_path = Path(settings.datasets_config_path).resolve()
        raise ValueError(f"no datasets found in config: {config_path}")
    return specs


def _bootstrap_dataset(conn: sqlite3.Connection, bootstrap: str) -> None:
    bootstrap_map = {
        "demo_ecommerce": ensure_demo_warehouse,
        "ops_quality": ensure_ops_warehouse,
    }
    bootstrapper = bootstrap_map.get(bootstrap)
    if bootstrapper is not None:
        bootstrapper(conn)


def ensure_dataset_ready(dataset_id: str) -> None:
    specs = get_dataset_specs()
    spec = specs.get(dataset_id)
    if not spec:
        raise ValueError(f"Unknown dataset: {dataset_id}")

    if not spec.database_url.startswith("sqlite:///"):
        return

    db_path = Path(spec.database_url.replace("sqlite:///", "", 1))
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        _bootstrap_dataset(conn, spec.bootstrap)
    finally:
        conn.close()
