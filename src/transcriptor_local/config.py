from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class AppConfig:
    project_root: Path
    data_dir: Path
    sample_rate: int
    block_seconds: int
    whisper_name: str
    whisper_device: str
    whisper_compute_type: str

    @classmethod
    def load(cls, project_root: Path | None = None) -> AppConfig:
        root = (project_root or Path(__file__).resolve().parents[2]).resolve()
        config_path = root / "config.toml"
        with config_path.open("rb") as config_file:
            raw = tomllib.load(config_file)

        app = raw["app"]
        audio = raw["audio"]
        models = raw["models"]
        data_dir_value = Path(app.get("data_dir", "data"))
        if data_dir_value.is_absolute():
            raise ValueError("data_dir debe ser una ruta relativa al proyecto")

        data_dir = (root / data_dir_value).resolve()
        if not data_dir.is_relative_to(root):
            raise ValueError("data_dir debe permanecer dentro del proyecto")

        data_dir.mkdir(parents=True, exist_ok=True)
        (data_dir / "models").mkdir(parents=True, exist_ok=True)
        (data_dir / ".pending").mkdir(parents=True, exist_ok=True)

        return cls(
            project_root=root,
            data_dir=data_dir,
            sample_rate=int(audio["sample_rate"]),
            block_seconds=int(audio["block_seconds"]),
            whisper_name=str(models["whisper_name"]),
            whisper_device=str(models["whisper_device"]),
            whisper_compute_type=str(models["whisper_compute_type"]),
        )
