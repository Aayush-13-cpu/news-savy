"""ChatGPT through the codex command line, on this computer's own ChatGPT login. The login never goes to GitHub."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path

# The owner's own skills, plugins and account apps have no place here, and their descriptions make every small question expensive.
BARE = [w for f in ("apps", "plugins", "browser_use", "image_generation", "tool_suggest", "skill_search") for w in ("--disable", f)]
if not shutil.which("bwrap"):  # Ubuntu lets only the system's bwrap build the usual sandbox; this one needs no root and blocks writing and network as well
    BARE += ["--enable", "use_legacy_landlock"]
MODEL = os.environ.get("CODEX_MODEL", "gpt-6-astra")
SPARE = "gpt-5.6-luna"  # has its own limit: answers small questions while MODEL is busy, and the big ones only when nothing else is left


def pause(fault: str, now: datetime) -> int:
    """Seconds until the five-hour usage limit is over, 0 when it is something else. The weekly limit names a date: too long to wait for."""
    if "usage limit" not in fault or not (at := re.search(r"try again at (\d{1,2}:\d\d [AP]M)", fault)):
        return 0
    end = datetime.strptime(at[1], "%I:%M %p").replace(year=now.year, month=now.month, day=now.day)
    left = (end - now).total_seconds() % 86400
    return 0 if 5.2 * 3600 < left < 86000 else int(left % 86000) + 90  # nearly a day: that minute has just begun


def run(prompt: str, folder: Path, images: list[Path] = (), schema: dict | None = None, write: bool = False, effort: str = "medium", minutes: int = 10, config: list[str] = ()) -> str:
    """The last message of one session. It can read `folder`, and change it only with write=True. No network, and no other tools than `config` adds."""
    with tempfile.TemporaryDirectory() as tmp:
        out, shape = Path(tmp) / "answer", Path(tmp) / "schema.json"
        cmd = ["codex", "exec", "--ignore-user-config", "--ephemeral", "--skip-git-repo-check", *BARE, "-c", f"model_reasoning_effort={effort}",
               "-s", "workspace-write" if write else "read-only", "-C", str(folder), "-o", str(out)]
        if schema:
            shape.write_text(json.dumps(schema))
            cmd += ["--output-schema", str(shape)]
        for c in config:
            cmd += ["-c", c]
        for i in images:
            cmd += ["-i", str(i)]
        model = MODEL
        for wait in (60, 180, 300, 0):  # one more try after a dropped connection, three when ChatGPT is only busy (429)
            try:
                done = subprocess.run([*cmd, "-m", model, "-"], input=prompt, capture_output=True, text=True, timeout=minutes * 60)
                if not done.returncode and out.exists():
                    return out.read_text()
                fault = (done.stderr or done.stdout)[-400:]
            except (subprocess.TimeoutExpired, FileNotFoundError) as e:
                fault = type(e).__name__
            if wait and (rest := pause(fault, datetime.now())):
                print(f"  ChatGPT's usage limit is reached, going on in {rest // 60} minutes", flush=True)
                time.sleep(rest)
                continue
            busy = "429" in fault and "usage limit" not in fault.lower()
            if not wait or not busy and wait > 60:
                break
            if busy and (effort == "low" or wait == 300) and model != SPARE:
                model = SPARE
                print(f"  {MODEL} is busy, {SPARE} answers", flush=True)
                if effort == "low":
                    continue
            time.sleep(wait if busy else 30)
        raise RuntimeError(f"codex failed: {fault}")
