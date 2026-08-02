"""ResumeGraph execution entry point (spec 06).

python main.py reads the JD from jds/target_jd.txt by default, or from
--jd <path> to process a JD file from elsewhere (e.g. a separate
job-search folder's own jds/ directory) without copying it in first.
"""

import argparse
import os
import re
import sys
from datetime import datetime

from dotenv import load_dotenv

from src.compiler import compile_cover_letter, compile_resume
from src.graph import graph
from src.nodes import keyword_density
from src.state import GenerationState, load_master_profile

# Windows consoles often default stdout to a non-UTF-8 codepage (cp1252),
# which cannot encode the warning-report's own U+26A0 character and would
# otherwise crash the run at the very last step, right after real work
# finished (caught live). reconfigure() is available on any TextIOWrapper
# stdout (Python 3.7+); guarded for the rare case stdout is already
# something else (e.g. piped/redirected in a context without it).
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

JD_PATH = "jds/target_jd.txt"
PROFILE_PATH = "data/master_profile.json"
OUTPUT_DIR = "output"
ARCHIVE_DIR = "jds/archive"


def _slugify(text: str) -> str:
    """A short filesystem-safe slug derived from the JD's own first
    non-empty line -- real job postings vary too much in format for a
    general company/role parser to be worth building here. Falls back to
    "target" when the line doesn't slugify to anything usable."""
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    slug = slug[:40].strip("-")
    return slug or "target"


def _archive_jd(jd_text: str, slug: str) -> str:
    """Keep a timestamped copy of every JD a run is ever pointed at -- the
    fixed JD_PATH gets overwritten before the next run, so this is the only
    history of past target postings."""
    os.makedirs(ARCHIVE_DIR, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(ARCHIVE_DIR, f"{slug}_{timestamp}.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(jd_text)
    return path


def _read_jd(path: str) -> str:
    if not os.path.exists(path):
        print(f"ERROR: target job description not found at {path!r}.")
        if path == JD_PATH:
            example_path = path.replace(".txt", ".example.txt")
            print(f"Paste the target job posting into {path} (see {example_path} for the shape) and re-run.")
        sys.exit(1)
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    if not text.strip():
        print(f"ERROR: {path!r} exists but is empty.")
        sys.exit(1)
    return text


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate a tailored resume and cover letter for a target job description.")
    parser.add_argument(
        "--jd",
        dest="jd_path",
        default=JD_PATH,
        help=f"Path to the target job description file (default: {JD_PATH})",
    )
    return parser.parse_args()


def main() -> int:
    load_dotenv()
    args = _parse_args()

    jd_text = _read_jd(args.jd_path)
    first_line = next((line.strip() for line in jd_text.splitlines() if line.strip()), "")
    slug = _slugify(first_line)
    _archive_jd(jd_text, slug)

    profile = load_master_profile(PROFILE_PATH)  # fails loudly (pydantic.ValidationError) on a schema error

    state = GenerationState(target_job_description=jd_text, master_experiences=profile)
    result = graph.invoke(state)

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    date_str = datetime.now().strftime("%Y%m%d")

    resume_path = os.path.join(OUTPUT_DIR, f"resume_{slug}_{date_str}.docx")
    letter_path = os.path.join(OUTPUT_DIR, f"cover_letter_{slug}_{date_str}.docx")
    compile_resume(result["tailored_resume_json"], resume_path)
    compile_cover_letter(result["tailored_cover_letter"], result["tailored_resume_json"].get("contact"), letter_path)

    density = keyword_density(result["tailored_resume_json"], result["keyword_profile"])

    print()
    print(f"Resume:       {resume_path}")
    print(f"Cover letter: {letter_path}")
    print(f"Keyword density: {density:.2f}")
    print(f"Loop count: {result['loop_count']}")

    errors = result["validation_errors"]
    if errors:
        print()
        print(f"⚠  THIS DRAFT DID NOT PASS VALIDATION — {len(errors)} outstanding issue(s) "
              f"after {result['loop_count']} pass(es):")
        for e in errors:
            print(f"   {e}")
        print()
        print("   Review before sending. Fix by editing data/master_profile.json (if the fact is")
        print("   real) or by editing the .docx directly (if it is not).")
        return 1

    print()
    print("Validation passed clean.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
