"""Rebuild the manual figures. Add --render to export PNG with installed Chrome.

Requires Python Playwright only for --render. No server or remote fonts are used.
"""
import argparse
import html
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INK, MUTED, RULE, PAPER, ACCENT = "#2d3142", "#4f5d75", "#bfc0c0", "#f5f5f5", "#eb6c36"


def text(x, y, content, size=20, weight=400, color=INK):
    return f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{color}">{html.escape(content)}</text>'


def box(x, y, w, h, title, lines):
    result = f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{PAPER}" stroke="{RULE}"/>'
    result += text(x + 24, y + 42, title, 24, 700)
    for i, line in enumerate(lines):
        result += text(x + 24, y + 90 + 36 * i, line)
    return result


def arrow(path):
    return f'<path d="{path}" fill="none" stroke="{MUTED}" stroke-width="2" marker-end="url(#arrow)"/>'


def save(name, height, title, description, content):
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="{height}" viewBox="0 0 1280 {height}" role="img" aria-labelledby="{name}-title {name}-desc">
<title id="{name}-title">{html.escape(title)}</title><desc id="{name}-desc">{html.escape(description)}</desc>
<defs><marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto"><path d="M0,0 L8,4 L0,8" fill="{MUTED}"/></marker></defs>
<style>text {{ font-family: 'Malgun Gothic', 'Noto Sans KR', sans-serif; }}</style>
<rect width="1280" height="{height}" fill="#ffffff"/>{content}</svg>'''
    (ROOT / f"{name}.svg").write_text('<?xml version="1.0" encoding="UTF-8"?>\n' + svg, encoding="utf-8")
    page = f'''<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title><style>body{{margin:0;background:white}}main{{max-width:1280px;margin:auto}}svg{{display:block;width:100%;height:auto}}text{{word-break:keep-all}}</style></head><body><main>{svg}</main></body></html>'''
    (ROOT / f"{name}.html").write_text(page, encoding="utf-8")


def build():
    s = text(40, 58, "그림 1. SemIf가 점수를 만드는 과정", 32, 700)
    s += text(40, 98, "입력한 사실을 읽고, 미리 정한 선택지에 점수를 준다.", color=MUTED)
    s += box(40, 140, 360, 220, "1. 입력을 준비한다", ["사실: 요청자·응답·평소 값", "질문: 상세 검토가 필요한가?", "선택지: 정상·의심·정보 부족"])
    s += box(460, 140, 360, 220, "2. 모델을 실행한다", ["SemIf: 점수를 읽는 프로그램", "Qwen3-4B: 계산하는 모델", "이번 시험: 내 PC의 CPU 사용"])
    s += box(880, 140, 360, 220, "3. 선택지 점수를 읽는다", ["normal: 정상 선택지 점수", "suspect: 의심 선택지 점수", "insufficient: 정보 부족 점수"])
    s += arrow("M410,250 H450") + arrow("M830,250 H870")
    s += arrow("M1060,372 V420 H640 V450")
    s += box(40, 460, 1200, 218, "4. AP-EYE 코드가 이상 신호를 계산한다", ["이상 점수 = 1 - 정상 선택지 점수", "현재 임시 기준: 이상 점수가 0.05보다 크면 검토 후보", "선택지 점수만으로 실제 BOLA를 확정하지 않는다."])
    s += text(40, 730, "현재 확인: 공통 피처 → 1차 선택 → 2차 설명의 Python API·CLI", 20, 700)
    s += text(40, 768, "남은 연결: 운영 화면의 선택·수집·저장 경로", color=MUTED)
    save("semif-operation", 820, "SemIf 실행 흐름", "입력한 사실, 질문, 선택지를 SemIf와 로컬 모델에 전달한다. 모델은 선택지 점수를 반환한다. AP-EYE 코드는 그 점수로 검토 후보를 표시한다. 공통 피처와 2차 설명의 Python API 및 CLI는 확인했고 운영 화면 연결은 남아 있다.", s)

    s = text(40, 58, "그림 2. 선택지와 전달 여부를 따로 읽는다", 32, 700)
    s += text(40, 98, "아래 숫자는 설명용 예시다. 실제 모델 출력이 아니다.", color=MUTED)
    for x, label, value, korean in ((40, "normal", "0.90", "정상"), (450, "suspect", "0.08", "의심"), (860, "insufficient", "0.02", "정보 부족")):
        s += box(x, 140, 380, 180, f"{label} · {korean}", [f"점수 {value}"])
    s += f'<path d="M230,332 V360 H1050 V332 M640,332 V360" fill="none" stroke="{MUTED}" stroke-width="2"/>'
    s += arrow("M320,360 V390") + arrow("M960,360 V390")
    s += box(40, 400, 560, 210, "모델의 최댓값 선택지", ["0.90이 가장 크다.", "선택지: normal", "이 선택만 보고 전달을 멈추지 않는다."])
    s += f'<rect x="680" y="400" width="560" height="210" rx="6" fill="#fff6f1" stroke="{ACCENT}" stroke-width="2"/>'
    s += text(704, 442, "AP-EYE의 이상 신호", 24, 700)
    s += text(704, 490, "1 - 0.90 = 0.10")
    s += text(704, 526, "0.10 > 0.05", 24, 700)
    s += text(704, 564, "결과: 상세 검토에 넘길 후보")
    s += text(40, 666, "0.05는 검증 전 임시값이다. 2차 연결은 현재 Python API·CLI에서 확인했다.", color=MUTED)
    save("semif-selection", 720, "정상 선택과 검토 후보의 차이", "설명용 예시에서 정상 점수는 0.90으로 가장 높다. 그러나 이상 점수 0.10은 임시 기준 0.05보다 커서 검토 후보가 된다. 최댓값 선택지와 전달 여부는 다르다.", s)


def render():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900}, device_scale_factor=2)
            for name in ("semif-operation", "semif-selection"):
                page.goto((ROOT / f"{name}.html").as_uri())
                page.evaluate("document.fonts.ready")
                outside = page.locator("svg").evaluate("""svg => [...svg.querySelectorAll('text')].filter(t => {
                    const b=t.getBBox(); return b.x<0 || b.y<0 || b.x+b.width>1280 || b.y+b.height>svg.viewBox.baseVal.height;
                }).map(t=>t.textContent)""")
                if outside:
                    raise ValueError(f"text outside viewBox: {outside}")
                page.locator("svg").screenshot(path=str(ROOT / f"{name}.png"), omit_background=True)
        finally:
            browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--render", action="store_true")
    args = parser.parse_args()
    build()
    if args.render:
        render()
