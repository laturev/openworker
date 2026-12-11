#!/usr/bin/env python3
"""Refresh the Pi model snapshot used by the EcomClaw capability adapter.

Pi (`@earendil-works/pi-ai`) ships a generated catalog of every provider it knows and
what each chat model accepts. The adapter maps that onto OpenWorker's
`ModelCapabilities`, so the data must be a snapshot in this repo, not a runtime
dependency on Node.

    python scripts/refresh_pi_models.py --version 1.9.1

Downloads the package with `npm pack`, keeps the chat models (id, input modalities,
context window, max output, reasoning), and writes
`coworker/ecom/providers/pi_models.json`. Provider files are Pi's own.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tarfile
import tempfile
from datetime import date
from pathlib import Path

DEFAULT_OUT = Path(__file__).resolve().parents[1] / "coworker/ecom/providers/pi_models.json"


def unpack(version: str) -> Path:
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(
            ["npm", "pack", f"@earendil-works/pi-ai@{version}"],
            cwd=tmp,
            check=True,
            capture_output=True,
            text=True,
        )
        archive = next(Path(tmp).glob("*.tgz"))
        with tarfile.open(archive) as tar:
            tar.extractall(tmp)
        return Path(tmp) / "package"


def snapshot(package: Path, version: str) -> dict:
    providers: dict[str, dict[str, dict]] = {}
    for path in sorted((package / "dist/providers/data").glob("*.json")):
        provider = path.stem
        rows: dict[str, dict] = {}
        for models in json.loads(path.read_text()).values():
            if not isinstance(models, dict):
                continue
            for row in models.values():
                if not isinstance(row, dict):
                    continue
                if row.get("type") != "chat" or not row.get("id"):
                    continue
                entry: dict = {}
                if isinstance(row.get("input"), list):
                    entry["input"] = [str(x) for x in row["input"]]
                for source, target in (("contextWindow", "context"), ("maxTokens", "maxOut")):
                    if isinstance(row.get(source), int):
                        entry[target] = row[source]
                if isinstance(row.get("reasoning"), bool):
                    entry["reasoning"] = row["reasoning"]
                rows[str(row["id"])] = entry
        if rows:
            providers[provider] = rows
    return {
        "source": {
            "package": "@earendil-works/pi-ai",
            "version": version,
            "generated": date.today().isoformat(),
        },
        "providers": providers,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", required=True, help="the pi-ai package version")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--package", type=Path, help="an already unpacked package (skip npm)")
    args = parser.parse_args()

    if args.package:
        package = args.package
    else:
        package = unpack(args.version)
    doc = snapshot(package, args.version)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(doc, separators=(",", ":"), ensure_ascii=False) + "\n")
    rows = sum(len(rows) for rows in doc["providers"].values())
    print(f"wrote {args.out} — {len(doc['providers'])} providers, {rows} chat models")
    return 0


if __name__ == "__main__":
    sys.exit(main())
