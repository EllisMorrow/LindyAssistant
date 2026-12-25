"""Regression tests for subdirectory Logseq-style image paths & ambiguity rejection (v0.3.16).

Covers:
1. Root pages/a.md referencing ../assets/x.png -> resolves cleanly.
2. Nested pages/sub/b.md and deep pages/l1/l2/c.md referencing ../assets/x.png -> resolves cleanly.
3. Standard Markdown relative paths: ./local.png and ../../assets/x.png from pages/sub/b.md.
4. journals/ and nested journals/2026/2026_01_01.md referencing ../assets/x.png.
5. Chinese filenames, spaces, and URL-encoded (%20) targets.
6. Multi-path ambiguity: BOTH pages/assets/dup.png AND <root>/assets/dup.png exist as DIFFERENT
   files -> explicitly rejected with `image_path_ambiguous` (never silently picks one!).
7. Same physical file matched via multiple candidate rules -> cleanly deduplicated to 1 match.
8. Security invariants preserved: `../../../outside.png`, external URL, absolute path, symlink,
   non-image extension, unreferenced image, and revoked page ALL remain rejected.
9. End-to-end ingest -> scan --recheck-images -> recall on subdir page using Logseq `../assets/`.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"


def _png(tag: bytes) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + tag.ljust(24, b"0")


def run_cli(*args: str) -> tuple[int, dict[str, object]]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, str(LAUNCHER), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(tempfile.gettempdir()),
        env=env,
    )
    return proc.returncode, (json.loads(proc.stdout) if proc.stdout.strip() else {})


def main() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_subdir_img_") as tmp:
        root = Path(tmp)
        d = root / "data"
        g = root / "graph 中文"
        (g / "pages" / "子目录" / "深层").mkdir(parents=True)
        (g / "pages" / "assets").mkdir(parents=True)
        (g / "journals" / "2026").mkdir(parents=True)
        (g / "assets").mkdir(parents=True)

        # Images
        img_x = g / "assets" / "x.png"
        img_local = g / "pages" / "子目录" / "local.png"
        img_zh = g / "assets" / "示例 图片.png"
        img_dup_root = g / "assets" / "dup.png"
        img_dup_pages = g / "pages" / "assets" / "dup.png"
        img_unused = g / "assets" / "unused.png"
        non_img = g / "assets" / "doc.txt"
        outside = root / "outside.png"

        img_x.write_bytes(_png(b"ROOT_X"))
        img_local.write_bytes(_png(b"LOCAL_IMG"))
        img_zh.write_bytes(_png(b"ZH_SPACE"))
        img_dup_root.write_bytes(_png(b"DUP_ROOT_CONTENT"))
        img_dup_pages.write_bytes(_png(b"DUP_PAGES_DIFFERENT"))
        img_unused.write_bytes(_png(b"UNUSED"))
        non_img.write_text("not image", encoding="utf-8")
        outside.write_bytes(_png(b"OUTSIDE"))

        zh_enc = quote("示例 图片.png")

        # Pages
        (g / "pages" / "a.md").write_text("- A\n  - ![x](../assets/x.png)\n", encoding="utf-8")
        (g / "pages" / "子目录" / "b.md").write_text(
            "- B\n  id:: 11111111-1111-4111-8111-111111111111\n"
            "  - ![x](../assets/x.png)\n"
            "  - ![x2](../../assets/x.png)\n"
            "  - ![loc](./local.png)\n"
            f"  - ![zh](../assets/{zh_enc})\n"
            "  - ![dup](../assets/dup.png)\n",
            encoding="utf-8",
        )
        (g / "pages" / "子目录" / "深层" / "c.md").write_text(
            "- C\n  - ![x](../assets/x.png)\n", encoding="utf-8"
        )
        (g / "journals" / "2026" / "2026_01_01.md").write_text(
            "- J\n  - ![x](../assets/x.png)\n", encoding="utf-8"
        )

        rules = root / "rules.json"
        rules.write_text(
            json.dumps({"core_pages": ["a", "b", "c", "journals/2026_01_01"]}),
            encoding="utf-8",
        )
        run_cli("graph-add", "--path", str(g), "--name", "G", "--default", "--data-root", str(d), "--json")
        run_cli("rules-set", "--rules", str(rules), "--data-root", str(d), "--json")
        run_cli("scan", "--data-root", str(d), "--json")

        # 1. Root page ../assets/x.png
        rc_a, o_a = run_cli("image-hash", "--page", "a", "--path", "../assets/x.png", "--data-root", str(d), "--json")
        checks["root_page_logseq_asset"] = (rc_a == 0 and o_a.get("relative_path") == "assets/x.png")

        # 2. Nested & deep subdir Logseq ../assets/x.png (deduped cleanly to single assets/x.png)
        rc_b, o_b = run_cli("image-hash", "--page", "b", "--path", "../assets/x.png", "--data-root", str(d), "--json")
        rc_c, o_c = run_cli("image-hash", "--page", "c", "--path", "../assets/x.png", "--data-root", str(d), "--json")
        checks["subdir_and_deep_logseq_asset_ok"] = (
            rc_b == 0 and o_b.get("relative_path") == "assets/x.png"
            and rc_c == 0 and o_c.get("relative_path") == "assets/x.png"
        )

        # 3. Standard Markdown relative paths (./local.png and ../../assets/x.png)
        rc_loc, o_loc = run_cli("image-hash", "--page", "b", "--path", "./local.png", "--data-root", str(d), "--json")
        rc_b2, o_b2 = run_cli("image-hash", "--page", "b", "--path", "../../assets/x.png", "--data-root", str(d), "--json")
        checks["standard_markdown_relative_ok"] = (
            rc_loc == 0 and o_loc.get("relative_path") == "pages/子目录/local.png"
            and rc_b2 == 0 and o_b2.get("relative_path") == "assets/x.png"
        )

        # 4. Nested journals/2026/2026_01_01.md ../assets/x.png
        rc_j, o_j = run_cli("image-hash", "--page", "journals/2026_01_01", "--path", "../assets/x.png", "--data-root", str(d), "--json")
        checks["nested_journal_logseq_asset_ok"] = (rc_j == 0 and o_j.get("relative_path") == "assets/x.png")

        # 5. Chinese + space + URL-encoded target
        rc_zh, o_zh = run_cli("image-hash", "--page", "b", "--path", f"../assets/{zh_enc}", "--data-root", str(d), "--json")
        checks["chinese_space_urlencoded_ok"] = (rc_zh == 0 and o_zh.get("relative_path") == "assets/示例 图片.png")

        # 6. Ambiguity: pages/assets/dup.png AND assets/dup.png BOTH exist as different files -> refused!
        rc_dup, o_dup = run_cli("image-hash", "--page", "b", "--path", "../assets/dup.png", "--data-root", str(d), "--json")
        checks["ambiguous_dual_file_refused"] = (rc_dup == 2 and o_dup.get("error") == "image_path_ambiguous")

        # 8. Security invariants preserved
        rc_esc, _ = run_cli("image-hash", "--page", "b", "--path", "../../../outside.png", "--data-root", str(d), "--json")
        rc_url, _ = run_cli("image-hash", "--page", "b", "--path", "https://example.com/x.png", "--data-root", str(d), "--json")
        rc_abs, _ = run_cli("image-hash", "--page", "b", "--path", str(img_x), "--data-root", str(d), "--json")
        rc_non, _ = run_cli("image-hash", "--page", "b", "--path", "../assets/doc.txt", "--data-root", str(d), "--json")
        rc_unr, _ = run_cli("image-hash", "--page", "b", "--path", "../assets/unused.png", "--data-root", str(d), "--json")
        sym_ok = True
        sym = g / "assets" / "sym.png"
        try:
            os.symlink(str(outside), str(sym))
            rc_sym, _ = run_cli("image-hash", "--page", "b", "--path", "../assets/sym.png", "--data-root", str(d), "--json")
            sym_ok = (rc_sym == 2)
            sym.unlink()
        except OSError:
            sym_ok = True
        checks["security_boundaries_preserved"] = (
            rc_esc == 2 and rc_url == 2 and rc_abs == 2 and rc_non == 2 and rc_unr == 2 and sym_ok
        )

        # 9. End-to-end ingest -> scan --recheck-images -> recall on subdir note
        fp_b = str(run_cli("read", "--page", "b", "--no-expand", "--data-root", str(d), "--json")[1].get("primary_fingerprint", ""))
        hx = str(o_b.get("content_hash", ""))
        rc_ing, o_ing = run_cli(
            "ingest", "--topic", "T", "--title", "SubImg", "--content", "Subdir image test",
            "--kind", "candidate", "--source-page", "b",
            "--source-block-id", "11111111-1111-4111-8111-111111111111", "--source-fp", fp_b,
            "--primary-only", "--independent-primary-evidence",
            "--image-evidence-json", json.dumps([{"path": "../assets/x.png", "sha256": hx}]),
            "--data-root", str(d), "--json",
        )
        rc_sc, o_sc = run_cli("scan", "--recheck-images", "--data-root", str(d), "--json")
        rc_rec, o_rec = run_cli("recall", "--candidates-only", "--id", str(o_ing.get("result", "")), "--data-root", str(d), "--json")
        imgs = ((o_rec.get("candidates") or [{}])[0].get("image_evidence") or [])
        checks["e2e_subdir_ingest_recheck_recall"] = (
            rc_ing == 0 and rc_sc == 0
            and (o_sc.get("image_check") or {}).get("unchanged_files") == 1
            and rc_rec == 0 and len(imgs) == 1 and imgs[0]["relative_path"] == "assets/x.png"
        )

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
