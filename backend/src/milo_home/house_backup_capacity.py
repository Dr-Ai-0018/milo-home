"""One independent early warning on the registered backup target."""

from pydantic import Field, StrictInt

from .house_collectors import observation
from .house_source_files import read_json
from .schemas import InputModel

MAX_AGE = 3600


class BackupCapacity(InputModel):
    observed_at: StrictInt = Field(gt=0)
    families: StrictInt = Field(ge=0)
    hot_bytes: StrictInt = Field(ge=0)
    cold_bytes: StrictInt = Field(ge=0)
    segments: StrictInt = Field(ge=0)
    families_limit: StrictInt = Field(gt=0)
    hot_bytes_limit: StrictInt = Field(gt=0)
    cold_bytes_limit: StrictInt = Field(gt=0)
    segments_limit: StrictInt = Field(gt=0)


def collect_capacity(source, path, *, now):
    condition = "backup-capacity"
    try:
        data = BackupCapacity.model_validate(read_json(path))
        if not 0 <= now - data.observed_at < MAX_AGE:
            raise ValueError("Stale capacity report")
    except (ValueError, OSError):
        return observation(source, condition, "unknown", "备份容量数据不可用或过期", now=now)

    metrics = {"age_seconds": now - data.observed_at}
    state = "normal"
    warnings = []
    labels = {
        "families": "在线核验组",
        "hot_bytes": "热区接单预算（字节）",
        "cold_bytes": "冷区（字节）",
        "segments": "冷段",
    }
    for key in labels:
        limit = getattr(data, key + "_limit")
        value = getattr(data, key)
        metrics[key] = value
        metrics[key + "_limit"] = limit
        if value * 4 >= limit * 3:
            warnings.append(f"{labels[key]} {value}/{limit}")
            if state != "critical":
                state = "critical" if value * 10 >= limit * 9 else "attention"
    return observation(
        source,
        condition,
        state,
        "备份容量预警，" + "，".join(warnings) if warnings else "备份容量正常",
        now=now,
        metrics=metrics,
        expires_at=min(now + source.validity_seconds, data.observed_at + MAX_AGE),
    )
