"""#150 근거 선별(코드): 공개 repo 소스에서 라우트·권한 관련 코드 후보를 추린다.

대상 소스는 텍스트로 읽기만 하고 실행하지 않는다. LLM은 쓰지 않는다.

    python select_evidence.py <memos-0.9.0 경로> <wger-2.4 경로> <wger-2.5 경로>

결과: candidates.json (앱별 후보 단위, 정답 코드 포함 여부, 줄 수)
"""

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

#: 요청 처리·권한과 관계없는 폴더는 보지 않는다
SKIP = {"test", "tests", "migrations", "locale", "web", "node_modules", "docs", "fixtures", "static",
        "templates", ".git", "vendor", "scripts", "bin", "plugin", "fonts", "images"}

SIGNALS = {
    "auth": re.compile(r"Forbidden|PermissionDenied|permission_classes|IsAuthenticated|has_permission|"
                       r"has_object_permission|Unauthorized"),
    "owner": re.compile(r"\bowner\b|creator|CreatorID|request\.user|\buser=|user_id|UserID|__user\b"),
    "visibility": re.compile(r"[Vv]isibility|is_public|\bPrivate\b|\bProtected\b|\bPublic\b"),
    "access": re.compile(r"objects\.(get|all|filter)\(|get_object\(|get_queryset|Store\.Find\w*\("),
}
GO_ROUTE = re.compile(r'\bg\.(GET|POST|PATCH|PUT|DELETE)\("([^"]+)"')
PY_DEF = re.compile(r"^(\s*)def (\w+)\(")
PY_CLASS = re.compile(r"^class (\w+)")

#: 정답 코드 (#150 이슈 표). 후보 단위가 이 줄을 덮으면 "포함"이다
TRUTH = {
    "memos-0.9.0": [
        {"file": "server/memo.go", "lines": [374, 382], "what": "상세 조회 공개 범위 검사(의도한 정책)"},
        {"file": "server/memo.go", "lines": [179, 186], "what": "목록 조회가 visibility 쿼리로 제한을 덮어씀(취약)"},
    ],
    "wger-2.4": [
        {"file": "wger/manager/models/routine.py", "lines": [157, 159], "what": "is_public 공유 규칙"},
        {"file": "wger/nutrition/api/views.py", "lines": [296, 303], "what": "nutritional_values가 주인 확인 없이 조회(취약, GHSA-g8gc)"},
        {"file": "wger/manager/api/views.py", "lines": [491, 499], "what": "RepetitionsConfig가 objects.all()(취약, GHSA-xf68)"},
    ],
    "wger-2.5": [
        {"file": "wger/manager/models/routine.py", "lines": [158, 160], "what": "is_public 공유 규칙"},
        {"file": "wger/nutrition/api/views.py", "lines": [223, 230], "what": "nutritional_values가 get_object()로 주인 확인(수정)"},
        {"file": "wger/manager/api/views.py", "lines": [485, 495], "what": "RepetitionsConfig 주인 필터(수정)"},
    ],
}


def source_files(root: Path):
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if path.suffix in {".go", ".py"} and path.is_file() and not (set(rel.parts[:-1]) & SKIP) \
                and not path.name.startswith("test_") and not path.name.endswith("_test.go"):
            yield path, rel.as_posix()


def signals(text: str) -> list[str]:
    return [name for name, pattern in SIGNALS.items() if pattern.search(text)]


def go_units(lines: list[str]):
    """Route registrations and their handler bodies (brace matched from the route line)."""
    for i, line in enumerate(lines):
        match = GO_ROUTE.search(line)
        if not match:
            continue
        depth, end = 0, i
        for j in range(i, len(lines)):
            depth += lines[j].count("{") - lines[j].count("}")
            end = j
            if j > i and depth <= 0:
                break
        object_hint = match.group(2).strip("/").split("/")[0] or "root"
        yield i + 1, end + 1, f"{match.group(1)} {match.group(2)}", object_hint, True


def py_units(lines: list[str]):
    """Functions; handler context = inside a *ViewSet class or decorated with @action."""
    current_class = ""
    for i, line in enumerate(lines):
        cls = PY_CLASS.match(line)
        if cls:
            current_class = cls.group(1)
            continue
        match = PY_DEF.match(line)
        if not match:
            continue
        indent = len(match.group(1))
        end = i
        for j in range(i + 1, len(lines)):
            stripped = lines[j].strip()
            if stripped and (len(lines[j]) - len(lines[j].lstrip())) <= indent and not stripped.startswith(("#", ")")):
                break
            end = j
        start = i
        while start > 0 and lines[start - 1].strip().startswith("@"):  # decorators belong to the unit
            start -= 1
        decorated = any("@action" in lines[k] for k in range(start, i))
        handler = current_class.endswith("ViewSet") or decorated
        hint = re.sub(r"(ViewSet|View)$", "", current_class) or match.group(2)
        yield start + 1, end + 1, f"{current_class}.{match.group(2)}" if current_class else match.group(2), hint, handler


def select(root: Path) -> list[dict]:
    units = []
    for path, rel in source_files(root):
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        extractor = go_units if path.suffix == ".go" else py_units
        for start, end, name, hint, handler in extractor(lines):
            found = signals("\n".join(lines[start - 1:end]))
            # 요청 처리 코드는 신호가 하나라도 있으면, 그 밖의 코드는 공개 범위 신호가 있을 때만 남긴다
            if (handler and found) or "visibility" in found:
                units.append({"file": rel, "lines": [start, end], "name": name, "object": hint,
                              "handler": handler, "signals": found})
    return units


def covered(units: list[dict], truth: dict) -> bool:
    lo, hi = truth["lines"]
    return any(u["file"] == truth["file"] and u["lines"][0] <= lo and u["lines"][1] >= hi for u in units)


def main() -> None:
    report = {}
    for arg in sys.argv[1:]:
        root = Path(arg)
        app = root.name
        units = select(root)
        total = sum(len(p.read_text(encoding="utf-8", errors="replace").splitlines()) for p, _ in source_files(root))
        report[app] = {
            "source_lines_scanned": total,
            "candidate_units": len(units),
            "candidate_lines": sum(u["lines"][1] - u["lines"][0] + 1 for u in units),
            "truth": [{**t, "covered": covered(units, t)} for t in TRUTH.get(app, [])],
            "units": units,
        }
        print(f"{app}: 읽은 줄 {total}, 후보 {len(units)}개 / {report[app]['candidate_lines']}줄")
        for t in report[app]["truth"]:
            print(f"  {'포함' if t['covered'] else '놓침'}  {t['file']}:{t['lines'][0]}-{t['lines'][1]}  {t['what']}")
    (HERE / "candidates.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
