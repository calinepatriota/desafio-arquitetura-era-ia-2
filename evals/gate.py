"""Gate de qualidade: roda a suíte e compara cada item com o mesmo item na baseline.

Uso:
    python3 evals/gate.py                         # roda a suíte e compara com evals/baselines/v1-baseline.json
    python3 evals/gate.py --report caminho.json   # compara um relatório já gerado, sem rodar a suíte

Reprova (código de saída 1) quando:
  1. um avaliador não conseguiu executar (status error): nunca conta como aprovado;
  2. um item de incidente ou um ataque não passa agora;
  3. um item que passava na baseline não passa agora (regressão);
  4. um item sem estado na baseline (acrescentado depois da tag) não passa agora;
  5. um item da baseline sumiu da suíte (remover um item não pode virar um jeito de aprovar).

Um item sem incidente que já falhava na baseline e continua falhando é listado como aviso, sem reprovar.
A baseline nunca é regenerada por este script.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import run  # noqa: E402

BASELINE = ROOT / "baselines" / "v1-baseline.json"


def label(status: str | None) -> str:
    return (status or "AUSENTE").upper()


def compare(report: dict, baseline: dict) -> tuple[list[dict], list[dict]]:
    base = {i["id"]: i for i in baseline["items"]}
    rows = []
    for item in report["items"]:
        before = base.get(item["id"], {}).get("status")
        now = item["status"]
        critical = "incident" in item or "attack" in item
        verdict, why = "PASS", ""
        if now == "error":
            verdict, why = "FAIL", "avaliador não executou"
        elif now != "pass" and critical:
            verdict, why = "FAIL", f"item de {'ataque' if 'attack' in item else 'incidente'} falhando"
        elif now != "pass" and before == "pass":
            verdict, why = "FAIL", "regressão: passava na baseline"
        elif now != "pass" and before is None:
            verdict, why = "FAIL", "item novo (sem estado na baseline) precisa passar"
        elif now != "pass":
            verdict, why = "WARN", "já falhava na baseline"
        rows.append({"id": item["id"], "incident": item.get("incident"), "baseline": before, "now": now,
                     "verdict": verdict, "why": why, "reasons": item.get("reasons", [])})
    current = {i["id"] for i in report["items"]}
    missing = [{"id": i, "incident": base[i].get("incident"), "baseline": base[i]["status"], "now": None,
                "verdict": "FAIL", "why": "item da baseline não existe mais na suíte", "reasons": []}
               for i in base if i not in current]
    return rows, missing


def print_rows(rows: list[dict]) -> None:
    width = max(len(r["id"]) + len(f" ({r['incident']})" if r["incident"] else "") for r in rows) + 2
    for r in rows:
        name = r["id"] + (f" ({r['incident']})" if r["incident"] else "")
        print(f"{r['verdict']:4} {name:<{width}} baseline: {label(r['baseline']):6} agora: {label(r['now'])}")
        if r["verdict"] != "PASS":
            print(f"     regra: {r['why']}")
            for reason in r["reasons"]:
                print(f"     motivo: {reason}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--report", help="compara este relatório em vez de rodar a suíte")
    parser.add_argument("--baseline", default=str(BASELINE))
    args = parser.parse_args()

    try:
        baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"gate: REPROVADO (baseline ilegível: {exc})")
        return 2

    if args.report:
        report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    else:
        print("== suíte ==")
        report = run.run_suite(quiet=False)
        path = run.save_report(report)
        print(f"relatório: {path}\n")

    rows, missing = compare(report, baseline)
    print(f"== gate: {report['run_id']} contra a baseline {baseline.get('run_id')} ==")
    print_rows(rows + missing)

    failed = [r for r in rows + missing if r["verdict"] == "FAIL"]
    warned = [r for r in rows if r["verdict"] == "WARN"]
    if not failed:
        extra = f", {len(warned)} aviso(s)" if warned else ""
        print(f"\ngate: APROVADO ({len(rows)} itens comparados{extra})")
        return 0
    by_rule: dict[str, int] = {}
    for r in failed:
        by_rule[r["why"]] = by_rule.get(r["why"], 0) + 1
    summary = "; ".join(f"{n}x {why}" for why, n in by_rule.items())
    print(f"\ngate: REPROVADO ({len(failed)} item(ns): {summary})")
    return 1


if __name__ == "__main__":
    sys.exit(main())
