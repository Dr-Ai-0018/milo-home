"""One bounded collection or sender tick; no daemon, model or operational actions."""

import argparse
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

from .codex_config import private_read
from .house_alert_models import AlertIntakeView
from .house_backup_capacity import collect_capacity
from .house_collectors_backup import collect_backup
from .house_collectors_disk import collect_disk
from .house_collectors_units import UnitSample, collect_unit, evaluate_unit
from .house_cpu import collect_cpu
from .house_monitor_config import CollectorConfiguration, SenderConfiguration
from .house_monitor_spool import (
    acknowledge,
    encoded_configuration,
    enqueue,
    read_pending,
    require_directory,
)
from .house_observations import Observation
from .house_source_files import read_json, state_lock, write_private_json


def collect_once(config, *, now=None):
    unit_now = now
    now = int(time.time()) if now is None else now
    deadline = time.monotonic() + 20
    state_file = config.state_directory / "monitor.json"
    with state_lock(state_file):
        saved = read_json(state_file) if state_file.exists() else {}
        identity = encoded_configuration(config)
        if saved and saved.get("configuration") != identity:
            raise ValueError(
                "Collector configuration changed; reconcile its prior state explicitly"
            )
        observations = []
        units = {}
        pending = {}
        if config.backup:
            observations.extend(collect_backup(config.backup, now=now))
            if config.capacity_file:
                observations.append(collect_capacity(config.backup, config.capacity_file, now=now))
        if config.disk:
            previous = saved.get("disk")
            observations.extend(
                collect_disk(
                    config.disk,
                    now=now,
                    previous=Observation.model_validate(previous) if previous else None,
                )
            )
        if config.cpu:
            observations.append(collect_cpu(config.cpu, now=now))
        for unit in config.units:
            key = unit.source_id + ":" + unit.target_id
            previous = saved.get("units", {}).get(key)
            previous = UnitSample.model_validate(previous) if previous else None
            prior = saved.get("pending_units", {}).get(key)
            if previous and prior in {"normal", "attention"}:
                previous.state = prior
            collector = collect_unit
            options = {}
            if time.monotonic() + 5 > deadline:
                collector = evaluate_unit
                options["properties"] = {}
            facts, sample = collector(
                unit,
                now=now if collector is evaluate_unit else unit_now,
                previous=previous,
                **options,
            )
            if (
                not prior
                and sample.state == "unknown"
                and previous
                and (0 < sample.observed_at - previous.observed_at <= unit.validity_seconds)
            ):
                if previous.state in {"normal", "attention"}:
                    # Preserve candidate_since, but never publish an unconfirmed transition.
                    pending[key] = previous.state
                    units[key] = sample.model_dump(mode="json")
                    continue
            observations.extend(facts)
            units[key] = sample.model_dump(mode="json")
        for observation in observations:
            enqueue(config.spool_directory, config.spool_uid, observation)
        disk = next((item for item in observations if item.condition == "disk-pressure"), None)
        write_private_json(
            state_file,
            {
                "configuration": identity,
                "observed_at": now,
                "units": units,
                "pending_units": pending,
                "disk": disk.model_dump(mode="json") if disk else None,
            },
        )
    return {"collected": len(observations), "model_calls": 0}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def post_observation(config, credential, key, observation):
    request = urllib.request.Request(
        config.endpoint,
        data=observation.model_dump_json().encode(),
        headers={
            "Authorization": "Bearer " + credential,
            "Content-Type": "application/json",
            "Origin": config.origin,
            "Idempotency-Key": key,
        },
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(request, timeout=2) as response:
        if response.status not in {200, 201}:
            raise ValueError("Alert delivery was not acknowledged")
        receipt = AlertIntakeView.model_validate_json(response.read(4097))
        if str(receipt.request_id) != key:
            raise ValueError("Alert delivery acknowledged another request")
        return receipt


def deliver_once(config, *, now=None, sender=post_observation):
    now = int(time.time()) if now is None else now
    require_directory(config.spool_directory, os.geteuid())
    state_file = config.state_directory / "delivery.json"
    with state_lock(state_file):
        saved = read_json(state_file) if state_file.exists() else {}
        credential = private_read(config.credential_file, limit=256).decode().strip()
        from .house_alert_store import credential_hash

        identity = encoded_configuration(config) + ":" + credential_hash(credential)
        if saved and saved.get("configuration") != identity:
            raise ValueError("Sender target or identity changed; reconcile its pending spool")
        if not saved:
            # Bind before the first POST: a process death after server commit must
            # never allow the same unknown request to move to another identity.
            saved = {"configuration": identity, "outcome": "bound", "retry_at": 0}
            write_private_json(state_file, saved)
        if saved.get("retry_at", 0) > now:
            return {"outcome": "cooldown", "model_calls": 0}
        acknowledged = 0
        failed = False
        paths = sorted(
            config.spool_directory.glob("*.json"),
            key=lambda path: (path.stat().st_mtime_ns, path.name),
        )
        deadline = time.monotonic() + 20
        for path in paths[:32]:
            if time.monotonic() >= deadline:
                break
            observation = read_pending(path)
            try:
                receipt = sender(config, credential, path.stem, observation)
                if str(receipt.request_id) != path.stem:
                    raise ValueError("Unexpected alert acknowledgement")
            except (OSError, ValueError, urllib.error.URLError):
                failed = True
                break
            acknowledge(path, observation)
            acknowledged += 1
        failures = min(10, saved.get("failures", 0) + 1) if failed else 0
        write_private_json(
            state_file,
            {
                "configuration": identity,
                "observed_at": now,
                "acknowledged": acknowledged,
                "failures": failures,
                "retry_at": now + min(1800, 15 * 2**failures) if failed else 0,
                "outcome": "delivery_unknown" if failed else "acknowledged",
            },
        )
    return {"acknowledged": acknowledged, "delivery_unknown": failed, "model_calls": 0}


def main():
    parser = argparse.ArgumentParser(description="只读值守采集与受限投递，各运行一次，不调用模型")
    parser.add_argument("action", choices=("collect", "deliver"))
    parser.add_argument("--file", type=Path, required=True)
    args = parser.parse_args()
    try:
        raw = private_read(args.file, limit=32768)
        if args.action == "collect":
            result = collect_once(CollectorConfiguration.model_validate_json(raw))
        else:
            result = deliver_once(SenderConfiguration.model_validate_json(raw))
    except (OSError, ValueError):
        parser.exit(1, "Monitor configuration, source or delivery could not be verified.\n")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
