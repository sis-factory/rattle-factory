"""Publish the contracts as JSON Schema, so other languages can follow them."""

import json
from pathlib import Path

from contracts.models import Model, Signal, StateChange
from contracts.states import MOVES

OUT = Path(__file__).parents[1] / "contracts" / "schema"


def documents() -> dict[str, str]:
    models: list[type[Model]] = [StateChange, Signal]
    out = {f"{m.__name__}.json": json.dumps(m.model_json_schema(), indent=2) for m in models}
    moves = [
        {"from": a.value, "event": e.value, "to": sorted(b.value for b in ends)}
        for (a, e), ends in sorted(MOVES.items(), key=lambda row: (row[0][0], row[0][1]))
    ]
    return out | {"moves.json": json.dumps(moves, indent=2)}


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for name, text in documents().items():
        (OUT / name).write_text(text + "\n")
