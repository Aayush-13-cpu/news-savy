"""ChatGPT through the codex command line, on this computer's own ChatGPT login. The login never goes to GitHub."""
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

MODEL = os.environ.get("CODEX_MODEL", "gpt-6-astra")


def run(prompt: str, folder: Path, images: list[Path] = (), schema: dict | None = None, write: bool = False, effort: str = "medium", minutes: int = 10) -> str:
    """The last message of one session. It can read `folder`, and change it only with write=True. No network, no other tools."""
    with tempfile.TemporaryDirectory() as tmp:
        out, shape = Path(tmp) / "answer", Path(tmp) / "schema.json"
        cmd = ["codex", "exec", "-m", MODEL, "--ignore-user-config", "--ephemeral", "--skip-git-repo-check", "-c", f"model_reasoning_effort={effort}",
               "-s", "workspace-write" if write else "read-only", "-C", str(folder), "-o", str(out)]
        if schema:
            shape.write_text(json.dumps(schema))
            cmd += ["--output-schema", str(shape)]
        for i in images:
            cmd += ["-i", str(i)]
        for wait in (30, 0):  # one more try after a dropped connection
            try:
                done = subprocess.run([*cmd, "-"], input=prompt, capture_output=True, text=True, timeout=minutes * 60)
                if not done.returncode and out.exists():
                    return out.read_text()
                fault = (done.stderr or done.stdout)[-400:]
            except (subprocess.TimeoutExpired, FileNotFoundError) as e:
                fault = type(e).__name__
            time.sleep(wait)
        raise RuntimeError(f"codex failed: {fault}")
