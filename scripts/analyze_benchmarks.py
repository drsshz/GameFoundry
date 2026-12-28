import json
from pathlib import Path
from statistics import mean


ROOT = Path(__file__).resolve().parents[1]
RESULTS_DIR = ROOT / "benchmarks/results"


def analyze(path: Path) -> dict:
    records = [
        json.loads(line)
        for line in path.read_text().splitlines()
        if line.strip()
    ]

    total_moves = sum(r["moves"] for r in records)

    return {
        "agent": records[0]["agent"],
        "episodes": len(records),
        "avg_score": mean(r["score"] for r in records),
        "avg_moves": mean(r["moves"] for r in records),
        "avg_food_consumed": mean(
            r["food_consumed"] for r in records
        ),
        "stop_rate": sum(
            r["stop_rate"] * r["moves"] for r in records
        ) / total_moves,
        "avg_decision_ms": sum(
            r["avg_decision_ms"] * r["moves"] for r in records
        ) / total_moves,
    }


if __name__ == "__main__":
    for path in sorted(RESULTS_DIR.glob("*.jsonl")):
        print(json.dumps(analyze(path), indent=2))