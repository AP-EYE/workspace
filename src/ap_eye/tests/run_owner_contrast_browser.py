"""Run with python -m ap_eye.tests.run_owner_contrast_browser from src/."""
from pathlib import Path

from playwright.sync_api import sync_playwright


def luminance(rgb):
    channels = [value / 255 for value in rgb]
    linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in channels]
    return sum(weight * value for weight, value in zip((0.2126, 0.7152, 0.0722), linear))


def main():
    css = Path(__file__).resolve().parents[1] / "ops/web/app.css"
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        for theme in ("dark", "light"):
            page.set_content(f'<meta name="color-scheme" content="{theme}">'
                             '<div class="owner-advice"><p class="owner-advice-title">Advice</p></div>'
                             '<div class="owner-stale"><p>Stale</p></div>')
            page.add_style_tag(path=css)
            for selector in (".owner-advice", ".owner-stale"):
                colors = page.locator(selector).evaluate(r"""box => {
                    const rgb = color => color.match(/\d+/g).map(Number);
                    return [rgb(getComputedStyle(box).backgroundColor),
                            rgb(getComputedStyle(box.querySelector("p")).color)];
                }""")
                dark, light = sorted(map(luminance, colors))
                ratio = (light + 0.05) / (dark + 0.05)
                print(theme, selector, round(ratio, 2))
                assert ratio >= 4.5, (theme, selector, colors, ratio)
        browser.close()


if __name__ == "__main__":
    main()
