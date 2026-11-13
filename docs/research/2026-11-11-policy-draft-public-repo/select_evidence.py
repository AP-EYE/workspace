"""#150 근거 선별(코드), 2차: 단어 목록 없이 코드 구조로만 읽기 경로와 그 맥락을 고른다.

대상 소스는 텍스트로 읽기만 하고 실행하지 않는다. LLM은 쓰지 않는다.

    python select_evidence.py <결과 폴더> <memos-0.9.0 경로> <wger-2.4 경로> <wger-2.5 경로>

1차(round1/)는 권한 단어 목록으로 골랐는데, 그 목록에 정답 코드의 단어가 섞였다(round1/README.md).
2차는 단어를 쓰지 않고 프레임워크 공통 구조로만 고른다. 새 앱에도 같은 규칙을 쓸 수 있게 하려는 것이다.

| 고르는 것 | 구조 규칙 |
|---|---|
| 읽기 경로 | Go(echo)는 모든 `GET` 라우트. Django REST framework는 `*ViewSet` 클래스의 읽기 메서드와 `@action`(생성·수정·삭제 제외) |
| 클래스 머리 | `*ViewSet` 클래스의 첫 메서드 전까지(직렬화기·권한 클래스·queryset 지정) |
| 도우미 함수 | 읽기 경로가 부르는 같은 파일 안 모듈 함수(내용과 관계없이 모두) |
| 응답 형식 | 경로·클래스가 쓰는 `*Serializer` 클래스, Go는 라우트 첫 경로 이름의 구조체(JSON 태그 있는 것) |
| 모델 규칙 | 직렬화기 `Meta.model`이 가리키는 모델의 `save`·`clean` 메서드(Django 모델 공통 저장·검증 지점) |
"""

import json
import re
import sys
from pathlib import Path

SKIP = {"test", "tests", "migrations", "locale", "web", "node_modules", "docs", "fixtures", "static",
        "templates", ".git", "vendor", "scripts", "bin", "plugin", "fonts", "images"}
WRITE_DEFS = {"perform_create", "perform_update", "perform_destroy", "create", "update", "partial_update", "destroy"}
MODEL_HOOKS = {"save", "clean"}

GO_ROUTE = re.compile(r'\bg\.(GET|POST|PATCH|PUT|DELETE)\("([^"]+)"')
PY_DEF = re.compile(r"^(\s*)def (\w+)\(")
PY_CLASS = re.compile(r"^class (\w+)")
CALL = re.compile(r"\b([a-z_]\w*)\(")
SERIALIZER = re.compile(r"\b(\w+Serializer)\b")

#: 평가에만 쓴다(선별 규칙에는 쓰지 않는다)
TRUTH = {
    "memos-0.9.0": [
        {"file": "server/memo.go", "lines": [374, 382], "what": "상세 조회 공개 범위 검사(의도한 정책)"},
        {"file": "server/memo.go", "lines": [179, 186], "what": "목록 조회가 visibility 쿼리로 제한을 덮어씀(취약)"},
        {"file": "api/memo.go", "lines": [27, 27], "what": "응답 형식 Memo 구조체(creatorId·visibility)"},
    ],
    "wger-2.4": [
        {"file": "wger/manager/models/routine.py", "lines": [157, 159], "what": "is_public 공유 규칙"},
        {"file": "wger/nutrition/api/views.py", "lines": [296, 303], "what": "nutritional_values가 주인 확인 없이 조회(취약, GHSA-g8gc)"},
        {"file": "wger/manager/api/views.py", "lines": [491, 499], "what": "RepetitionsConfig가 objects.all()(취약, GHSA-xf68)"},
        {"file": "wger/manager/api/views.py", "lines": [80, 87], "what": "주인·트레이너 조건 도우미 request_user_or_trainer_q(1차에서 놓침)"},
    ],
    "wger-2.5": [
        {"file": "wger/manager/models/routine.py", "lines": [158, 160], "what": "is_public 공유 규칙"},
        {"file": "wger/nutrition/api/views.py", "lines": [223, 230], "what": "nutritional_values가 get_object()로 주인 확인(수정)"},
        {"file": "wger/manager/api/views.py", "lines": [485, 495], "what": "RepetitionsConfig 주인 필터(수정)"},
        {"file": "wger/manager/api/views.py", "lines": [80, 87], "what": "주인·트레이너 조건 도우미 request_user_or_trainer_q"},
    ],
}


def source_files(root: Path):
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if path.suffix in {".go", ".py"} and path.is_file() and not (set(rel.parts[:-1]) & SKIP) \
                and not path.name.startswith("test_") and not path.name.endswith("_test.go"):
            yield path, rel.as_posix()


def block_end(lines: list[str], i: int, indent: int) -> int:
    end = i
    for j in range(i + 1, len(lines)):
        stripped = lines[j].strip()
        if stripped and (len(lines[j]) - len(lines[j].lstrip())) <= indent and not stripped.startswith(("#", ")")):
            break
        end = j
    return end


def go_units(lines: list[str]):
    for i, line in enumerate(lines):
        match = GO_ROUTE.search(line)
        if not match or match.group(1) != "GET":
            continue
        depth, end = 0, i
        for j in range(i, len(lines)):
            depth += lines[j].count("{") - lines[j].count("}")
            end = j
            if j > i and depth <= 0:
                break
        yield {"lines": [i + 1, end + 1], "name": f"GET {match.group(2)}",
               "object": match.group(2).strip("/").split("/")[0] or "root", "kind": "handler"}


def py_units(lines: list[str]):
    current_class = ""
    for i, line in enumerate(lines):
        cls = PY_CLASS.match(line)
        if cls:
            current_class = cls.group(1)
            if current_class.endswith("ViewSet"):
                first_def = next((k for k in range(i + 1, len(lines)) if PY_DEF.match(lines[k])), block_end(lines, i, 0))
                yield {"lines": [i + 1, max(i + 1, first_def)], "name": f"{current_class} (class)",
                       "object": current_class[:-len("ViewSet")], "kind": "class", "class": current_class}
            continue
        match = PY_DEF.match(line)
        if not match:
            continue
        indent, name = len(match.group(1)), match.group(2)
        end = block_end(lines, i, indent)
        start = i
        while start > 0 and lines[start - 1].strip().startswith("@"):
            start -= 1
        decorators = " ".join(lines[k] for k in range(start, i))
        if indent == 0:
            yield {"lines": [start + 1, end + 1], "name": name, "object": name, "kind": "module_def", "def": name}
            continue
        if name in WRITE_DEFS or re.search(r"methods=\[[^\]]*('post'|'put'|'patch'|'delete')", decorators, re.I):
            continue
        if current_class.endswith("ViewSet"):
            yield {"lines": [start + 1, end + 1], "name": f"{current_class}.{name}",
                   "object": current_class[:-len("ViewSet")], "kind": "handler", "class": current_class}
        elif name in MODEL_HOOKS:
            yield {"lines": [start + 1, end + 1], "name": f"{current_class}.{name}", "object": current_class,
                   "kind": "model_hook", "class": current_class}


def text_of(lines: list[str], unit: dict) -> str:
    return "\n".join(lines[unit["lines"][0] - 1:unit["lines"][1]])


def select(root: Path) -> list[dict]:
    files = {rel: path.read_text(encoding="utf-8", errors="replace").splitlines() for path, rel in source_files(root)}
    kept, model_hooks, serializer_names, go_structs = [], [], set(), set()
    for rel, lines in files.items():
        found = list(go_units(lines) if rel.endswith(".go") else py_units(lines))
        module_defs = {u["def"]: u for u in found if u["kind"] == "module_def"}
        helpers = {}
        for unit in found:
            unit["file"] = rel
            if unit["kind"] == "model_hook":
                model_hooks.append(unit)
            if unit["kind"] not in {"handler", "class"}:
                continue
            text = text_of(lines, unit)
            unit["serializers"] = sorted(set(SERIALIZER.findall(text)))
            serializer_names.update(unit["serializers"])
            kept.append(unit)
            if unit["kind"] == "handler":
                if rel.endswith(".go"):
                    go_structs.add(unit["object"].capitalize())
                for called in set(CALL.findall(text)) & module_defs.keys():
                    helper = helpers.setdefault(called, {**module_defs[called], "kind": "helper", "called_by": []})
                    helper["called_by"].append(unit["name"])
        kept.extend(helpers.values())
    # 응답 형식과 모델 규칙
    models = {}
    for rel, lines in files.items():
        for i, line in enumerate(lines):
            go = re.match(r"^type (\w+) struct \{", line)
            py = re.match(r"^class (\w+Serializer)\(", line)
            if go and go.group(1) in go_structs:
                end = next((j for j in range(i, len(lines)) if lines[j].startswith("}")), i)
                if any("json:" in lines[k] for k in range(i, end + 1)):
                    kept.append({"file": rel, "lines": [i + 1, end + 1], "name": go.group(1), "object": go.group(1),
                                 "kind": "schema"})
            elif py and py.group(1) in serializer_names:
                end = block_end(lines, i, 0)
                model = re.search(r"\bmodel\s*=\s*(\w+)", "\n".join(lines[i:end + 1]))
                kept.append({"file": rel, "lines": [i + 1, end + 1], "name": py.group(1), "object": py.group(1),
                             "kind": "schema", "model": model.group(1) if model else None})
                if model:
                    models.setdefault(model.group(1), []).append(py.group(1))
    for hook in model_hooks:
        if hook["class"] in models:
            kept.append({**hook, "kind": "model_rule", "model": hook["class"], "serializers": models[hook["class"]]})
    unique = {}
    for unit in kept:
        unique.setdefault((unit["file"], tuple(unit["lines"])), unit)
    return list(unique.values())


def covered(units: list[dict], truth: dict) -> bool:
    lo, hi = truth["lines"]
    return any(u["file"] == truth["file"] and u["lines"][0] <= lo and u["lines"][1] >= hi for u in units)


def main() -> None:
    out = Path(sys.argv[1])
    out.mkdir(exist_ok=True)
    report = {}
    for arg in sys.argv[2:]:
        root = Path(arg)
        app = root.name
        units = select(root)
        total = sum(len(p.read_text(encoding="utf-8", errors="replace").splitlines()) for p, _ in source_files(root))
        report[app] = {
            "source_lines_scanned": total, "candidate_units": len(units),
            "candidate_lines": sum(u["lines"][1] - u["lines"][0] + 1 for u in units),
            "by_kind": {k: sum(1 for u in units if u["kind"] == k) for k in sorted({u["kind"] for u in units})},
            "truth": [{**t, "covered": covered(units, t)} for t in TRUTH.get(app, [])],
            "units": units,
        }
    (out / "candidates.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    for app, value in report.items():
        print(f"{app}: lines={value['source_lines_scanned']} units={value['candidate_units']} "
              f"cand_lines={value['candidate_lines']} kinds={value['by_kind']} "
              f"truth={sum(t['covered'] for t in value['truth'])}/{len(value['truth'])}")


if __name__ == "__main__":
    main()
