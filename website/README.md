# Lindy Assistant Official Website (`website/`)

This directory holds the standalone bilingual (English & Simplified Chinese) static website for **Lindy Assistant**, deployed automatically to GitHub Pages at:

- Root entry (auto-selects browser language, English default): `https://ellismorrow.github.io/LindyAssistant/`
- English: `https://ellismorrow.github.io/LindyAssistant/en/`
- Simplified Chinese: `https://ellismorrow.github.io/LindyAssistant/zh-CN/`

## Architecture

- Zero external build dependencies, zero CDNs, zero trackers, zero server runtime.
- `build.py` — Pure Python 3 stdlib static generator that outputs `dist/` (ignored in Git; built in CI on push to `main`).
- `src/template.html` — Shared semantic HTML5 template (pre-rendered initial content works with JavaScript disabled).
- `src/styles.css` — Light & dark design system (warm cream `#FFFEF9`, deep navy `#102043`, mint `#007960`, yellow/orange paper-plane accents).
- `src/app.js` — Progressive-enhancement JS for the 3-domain interactive case explorer, cross-AI handoff simulator, OS switcher, one-click copy, theme toggle, language preference memory, and mobile navigation.
- `src/content/en.json` & `src/content/zh-CN.json` — Complete parallel language packs.
- `assets/` — Local compressed images, text-free hero & icons, bilingual 3-panel comics, bilingual OG cards, and paper-plane SVG favicon.

## Local Preview

```bash
python3 website/build.py
python3 -m http.server 8080 --directory website/dist
```

Then open:
- `http://localhost:8080/en/`
- `http://localhost:8080/zh-CN/`

## Maintaining Copy & Illustrations

- **Edit text**: Update both `src/content/en.json` and `src/content/zh-CN.json`, then rebuild with `python3 website/build.py`. The builder automatically verifies version fields and release links against the latest published stable Git tag (`vX.Y.Z`) so unreleased dev versions cannot appear on the live site.
- **Replace illustrations**: Drop optimized images (WebP/PNG/JPG, matching aspect ratio) into `assets/`, update filenames in `src/content/*.json` if changed, and keep all brand art text-free where shared across languages.
- **Asset provenance**: Brand illustrations originate from the repository's `docs/assets/` and the companion website prototype, with text-free crops extracted cleanly without altering core characters.
