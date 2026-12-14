"""python -m pgi.sandbox [--json] [--save DIR]"""
import json
import sys

from . import report_ru, run_all


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    history = argv[argv.index("--save") + 1] if "--save" in argv[:-1] else None
    report = run_all(history_dir=history)
    if "--json" in argv:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(report_ru(report))
    return 0 if report["passed"] == report["total"] else 1


if __name__ == "__main__":
    sys.exit(main())
