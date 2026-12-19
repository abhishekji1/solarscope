"""Deploy SolarScope to a Hugging Face Space (Gradio SDK on free ZeroGPU hardware).

  python deployment/deploy_space.py --space OWNER/solarscope --wait        # local (cached hf login or HF_TOKEN)
  HF_TOKEN=... HF_SPACE=OWNER/solarscope python deployment/deploy_space.py --wait   # CI

Only an explicit allow-list is staged and uploaded (app.py, backend/solarscope, frontend, requirements,
Space README), so .env, .venv, .git and local databases never leave the machine. The token must
belong to the account that owns the Space namespace.
Hosting facts verified 2026-12-19: Docker/Gradio on cpu-basic -> 402 (PRO only) for free accounts;
Gradio SDK on zero-a10g works for free and needs one @spaces.GPU function (see app.py).
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

from huggingface_hub import HfApi

ROOT = Path(__file__).resolve().parents[1]
INCLUDE_DIRS = {"backend/solarscope": "*.py", "frontend": "**/*"}
INCLUDE_FILES = ["app.py", "requirements.txt", "LICENSE"]


def stage(dst: Path) -> list[str]:
    files = []
    for rel, pattern in INCLUDE_DIRS.items():
        for p in sorted((ROOT / rel).glob(pattern)):
            if p.is_file() and "__pycache__" not in p.parts:
                out = dst / p.relative_to(ROOT)
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, out)
                files.append(str(p.relative_to(ROOT)))
    for f in INCLUDE_FILES:
        if (ROOT / f).exists():
            shutil.copy2(ROOT / f, dst / f)
            files.append(f)
    build = os.getenv("BUILD_ID") or os.getenv("GITHUB_SHA") or time.strftime("local-%Y%m%d-%H%M%S")
    (dst / "backend/solarscope/_build.py").write_text(f'BUILD = "{build}"\n', encoding="utf-8")
    files.append(f"backend/solarscope/_build.py (BUILD={build})")
    shutil.copy2(ROOT / "deployment/hf/README.space.md", dst / "README.md")
    files.append("README.md (from deployment/hf/README.space.md)")
    return files


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--space", default=os.getenv("HF_SPACE"))
    ap.add_argument("--hardware", default="zero-a10g")
    ap.add_argument("--private", action="store_true")
    ap.add_argument("--wait", action="store_true", help="poll until RUNNING (exit 1 on error)")
    args = ap.parse_args()
    if not args.space:
        sys.exit("--space or HF_SPACE is required")

    api = HfApi(token=os.getenv("HF_TOKEN") or None)
    who = api.whoami()["name"]
    if args.space.split("/")[0] != who:
        print(f"note: token account '{who}' differs from Space owner '{args.space.split('/')[0]}'", flush=True)
    api.create_repo(args.space, repo_type="space", space_sdk="gradio", space_hardware=args.hardware,
                    private=args.private, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        files = stage(Path(tmp))
        print(f"staged {len(files)} files")
        commit = api.upload_folder(repo_id=args.space, repo_type="space", folder_path=tmp,
                                   commit_message=os.getenv("DEPLOY_MESSAGE", "Deploy SolarScope"),
                                   delete_patterns=["backend/**", "frontend/**"])
    print(f"uploaded: {getattr(commit, 'commit_url', commit)}")
    print(f"app: https://{args.space.replace('/', '-').lower()}.hf.space")

    if args.wait:
        last, rebuilt, t0 = None, False, time.time()
        for _ in range(120):
            rt = api.get_space_runtime(args.space)
            if rt.stage != last:
                print(f"stage={rt.stage} hardware={rt.hardware}", flush=True)
                last = rt.stage
            rebuilt |= rt.stage in ("BUILDING", "APP_STARTING", "RUNNING_BUILDING", "RUNNING_APP_STARTING")
            if rt.stage == "RUNNING" and (rebuilt or time.time() - t0 > 120):
                return
            if rt.stage.endswith("ERROR") or rt.stage in ("NO_APP_FILE", "PAUSED"):
                print("error:", (rt.raw.get("errorMessage") or "")[:3000])
                sys.exit(1)
            time.sleep(10)
        sys.exit("timed out waiting for the Space")


if __name__ == "__main__":
    main()
