from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

_BRIDGE_CLASS_NAME = "Pc2JudgeBridge"

_BRIDGE_JAVA_SOURCE = r"""import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;

public class Pc2JudgeBridge {
    private static String readResourceText(String name) throws IOException {
        try (InputStream is = Pc2JudgeBridge.class.getResourceAsStream(name)) {
            if (is == null) {
                throw new FileNotFoundException("Missing embedded resource: " + name);
            }
            return new String(is.readAllBytes(), StandardCharsets.UTF_8).trim();
        }
    }

    private static void extractResource(String name, Path dest) throws IOException {
        try (InputStream is = Pc2JudgeBridge.class.getResourceAsStream(name)) {
            if (is == null) {
                throw new FileNotFoundException("Missing embedded resource: " + name);
            }
            Files.copy(is, dest, StandardCopyOption.REPLACE_EXISTING);
        }
    }

    private static void deleteTree(Path root) {
        try {
            if (Files.exists(root)) {
                try (var walk = Files.walk(root)) {
                    walk.sorted(Comparator.reverseOrder()).forEach(p -> {
                        try {
                            Files.deleteIfExists(p);
                        } catch (IOException ignored) {
                        }
                    });
                }
            }
        } catch (IOException ignored) {
        }
    }

    public static void main(String[] args) throws Exception {
        if (args.length < 3) {
            System.err.println(
                "Usage: java -jar pc2_judge_bridge.jar <infile> <ansfile> <feedbackdir>"
            );
            System.exit(1);
        }
        String pyExe = readResourceText("/python_exe.txt");
        String mode = readResourceText("/mode.txt");
        String timeoutStr = readResourceText("/timeout.txt");

        String fbRaw = args[2];
        while (fbRaw.length() > 1 && (fbRaw.endsWith("\\") || fbRaw.endsWith("/"))) {
            fbRaw = fbRaw.substring(0, fbRaw.length() - 1);
        }
        Path fbDir = Paths.get(fbRaw).toAbsolutePath();
        Files.createDirectories(fbDir);
        Files.deleteIfExists(fbDir.resolve("judgement.txt"));
        Files.deleteIfExists(fbDir.resolve("judgemessage.txt"));

        Path workTmp = Files.createTempDirectory("pc2_jb_");
        try {
            Path judgePy = workTmp.resolve("judge_script.py");
            extractResource("/judge.py", judgePy);

            List<String> cmd = new ArrayList<>();
            if (!"custom_checker".equals(mode) && !"output_only".equals(mode)) {
                Path workerPy = workTmp.resolve("worker.py");
                extractResource("/worker.py", workerPy);
                cmd.add(pyExe);
                cmd.add("-u");
                cmd.add(workerPy.toString());
                cmd.add(mode);
                cmd.add(timeoutStr);
                cmd.add(judgePy.toString());
                cmd.add(Paths.get(args[0]).toAbsolutePath().toString());
                cmd.add(Paths.get(args[1]).toAbsolutePath().toString());
                cmd.add(fbDir.toString());
            } else {
                cmd.add(pyExe);
                cmd.add("-u");
                cmd.add(judgePy.toString());
                cmd.add(Paths.get(args[0]).toAbsolutePath().toString());
                cmd.add(Paths.get(args[1]).toAbsolutePath().toString());
                cmd.add(fbDir.toString());
            }

            ProcessBuilder pb = new ProcessBuilder(cmd);
            pb.redirectInput(ProcessBuilder.Redirect.INHERIT);
            pb.redirectOutput(ProcessBuilder.Redirect.INHERIT);
            pb.redirectError(ProcessBuilder.Redirect.INHERIT);
            Process proc = pb.start();
            int rc = proc.waitFor();

            Path judgement = fbDir.resolve("judgement.txt");
            if (!Files.exists(judgement)) {
                String label = (rc == 42)
                    ? "accepted\n"
                    : (rc == 43 ? "wrong-answer\n" : "judge-error\n");
                Files.writeString(judgement, label, StandardCharsets.UTF_8);
            }
            System.exit(rc);
        } finally {
            deleteTree(workTmp);
        }
    }
}
"""

_WORKER_PY_SOURCE = r'''from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path


def _find_submission_cmd(exec_dir: Path, python_exe: str) -> list[str] | None:
    exes = sorted(
        p for p in exec_dir.iterdir()
        if p.is_file() and p.suffix.lower() == ".exe"
    )
    if exes:
        return [str(exes[0].resolve())]

    classes = sorted(
        p for p in exec_dir.iterdir()
        if p.is_file() and p.suffix.lower() == ".class" and "$" not in p.stem
    )
    if classes:
        return ["java", "-Xmx1024m", classes[0].stem]

    pys = sorted(
        p for p in exec_dir.iterdir()
        if p.is_file() and p.suffix.lower() == ".py"
    )
    if pys:
        return [python_exe, "-u", str(pys[0].resolve())]
    return None


def _pump(src, dst, label: str, log_lines: list[str], counter: list[int]) -> None:
    try:
        while True:
            chunk = src.readline()
            if not chunk:
                break
            counter[0] += len(chunk)
            txt = chunk.decode("utf-8", errors="replace").rstrip("\r\n")
            if len(log_lines) < 250:
                log_lines.append(f"[{label}] {txt}")
            try:
                dst.write(chunk)
                dst.flush()
            except (BrokenPipeError, OSError, ValueError):
                break
    except (OSError, ValueError):
        pass
    finally:
        with contextlib.suppress(OSError, ValueError):
            dst.close()


def _write_feedback(fb_dir: Path, judgement: str, message: str) -> None:
    fb_dir.mkdir(parents=True, exist_ok=True)
    (fb_dir / "judgement.txt").write_text(judgement + "\n", encoding="utf-8")
    if message.strip():
        (fb_dir / "judgemessage.txt").write_text(message.strip() + "\n", encoding="utf-8")


def _run_interactive(
    sol_cmd: list[str],
    judge_py: Path,
    in_file: Path,
    ans_file: Path,
    fb_dir: Path,
    timeout_sec: int,
) -> int:
    exec_dir = Path.cwd()
    val_cmd = [sys.executable, "-u", str(judge_py), str(in_file), str(ans_file), str(fb_dir)]
    sub_proc = subprocess.Popen(
        sol_cmd,
        cwd=str(exec_dir),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    val_proc = subprocess.Popen(
        val_cmd,
        cwd=str(exec_dir),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    transcript: list[str] = []
    sub_bytes = [0]
    val_bytes = [0]
    t1 = threading.Thread(target=_pump, args=(val_proc.stdout, sub_proc.stdin, "J->S", transcript, val_bytes), daemon=True)
    t2 = threading.Thread(target=_pump, args=(sub_proc.stdout, val_proc.stdin, "S->J", transcript, sub_bytes), daemon=True)
    t1.start()
    t2.start()

    deadline = time.monotonic() + max(1.0, float(timeout_sec) + 0.5)
    timed_out = False
    while time.monotonic() < deadline:
        val_done = val_proc.poll() is not None
        sub_done = sub_proc.poll() is not None
        if val_done and sub_done:
            break
        if val_done and not sub_done:
            try:
                sub_proc.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                sub_proc.kill()
            break
        time.sleep(0.03)
    else:
        if val_proc.poll() is None or sub_proc.poll() is None:
            timed_out = True

    if timed_out:
        for p in (sub_proc, val_proc):
            if p.poll() is None:
                p.kill()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    p.wait(timeout=1.0)

    t1.join(timeout=1.0)
    t2.join(timeout=1.0)

    sub_err = b""
    val_err = b""
    if sub_proc.stderr is not None:
        with contextlib.suppress(OSError, ValueError):
            sub_err = sub_proc.stderr.read()
    if val_proc.stderr is not None:
        with contextlib.suppress(OSError, ValueError):
            val_err = val_proc.stderr.read()

    if transcript:
        print("\n".join(transcript))

    val_rc = val_proc.returncode
    sub_rc = sub_proc.returncode
    jm_path = fb_dir / "judgemessage.txt"
    judge_msg = jm_path.read_text(encoding="utf-8", errors="replace").strip() if jm_path.is_file() else ""
    if not judge_msg and val_err:
        judge_msg = val_err.decode("utf-8", errors="replace").strip()

    if timed_out:
        _write_feedback(fb_dir, "time-limit-exceeded", f"Exceeded {timeout_sec}s time limit")
        return 43
    if val_rc == 42:
        if sub_rc not in (0, None):
            err_txt = sub_err.decode("utf-8", errors="replace").strip()
            _write_feedback(fb_dir, "run-time-error", err_txt or f"Solution exited with code {sub_rc}")
            return 43
        _write_feedback(fb_dir, "accepted", judge_msg)
        return 42
    if val_rc == 43:
        if sub_rc not in (0, None) and sub_bytes[0] == 0:
            err_txt = sub_err.decode("utf-8", errors="replace").strip()
            _write_feedback(fb_dir, "run-time-error", err_txt or f"Solution crashed (exit {sub_rc})")
            return 43
        _write_feedback(fb_dir, "wrong-answer", judge_msg or "Validator returned exit 43 (WA)")
        return 43
    if sub_rc not in (0, None) and sub_bytes[0] == 0:
        err_txt = sub_err.decode("utf-8", errors="replace").strip()
        _write_feedback(fb_dir, "run-time-error", err_txt or f"Solution crashed (exit {sub_rc})")
        return 43

    _write_feedback(fb_dir, "judge-error", f"Validator exited with code {val_rc}" + (f": {judge_msg}" if judge_msg else ""))
    return val_rc if isinstance(val_rc, int) and val_rc != 0 else 1


def _run_communication(
    sol_cmd: list[str],
    judge_py: Path,
    in_file: Path,
    ans_file: Path,
    fb_dir: Path,
    timeout_sec: int,
) -> int:
    exec_dir = Path.cwd()
    env = {
        **os.environ,
        "PC2_SUBMISSION_CMD": json.dumps(sol_cmd),
        "PC2_SUBMISSION_CWD": str(exec_dir),
        "PC2_TIMEOUT_SEC": str(max(1, int(timeout_sec))),
    }
    try:
        proc = subprocess.run(
            [sys.executable, "-u", str(judge_py), str(in_file), str(ans_file), str(fb_dir)],
            cwd=str(exec_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=max(2.0, float(timeout_sec) * 3.0 + 1.0),
            check=False,
        )
    except subprocess.TimeoutExpired:
        _write_feedback(fb_dir, "time-limit-exceeded", f"Exceeded {timeout_sec}s communication limit")
        return 43

    if proc.stdout.strip():
        print(proc.stdout.strip())
    if proc.stderr.strip():
        print(proc.stderr.strip(), file=sys.stderr)

    jm_path = fb_dir / "judgemessage.txt"
    judge_msg = jm_path.read_text(encoding="utf-8", errors="replace").strip() if jm_path.is_file() else ""
    if not judge_msg and proc.stderr:
        judge_msg = proc.stderr.strip()

    if proc.returncode == 42:
        _write_feedback(fb_dir, "accepted", judge_msg)
        return 42
    if proc.returncode == 43:
        _write_feedback(fb_dir, "wrong-answer", judge_msg or "Harness returned exit 43 (WA)")
        return 43
    _write_feedback(fb_dir, "judge-error", f"Harness exited with code {proc.returncode}" + (f": {judge_msg}" if judge_msg else ""))
    return proc.returncode


def _run_submission_once(
    sol_cmd: list[str],
    in_file: Path,
    fb_dir: Path,
    timeout_sec: int,
) -> tuple[bool, int, str]:
    exec_dir = Path.cwd()
    in_data = in_file.read_text(encoding="utf-8", errors="replace") if in_file.is_file() else ""
    try:
        proc = subprocess.run(
            sol_cmd,
            cwd=str(exec_dir),
            input=in_data,
            capture_output=True,
            text=True,
            timeout=max(1.0, float(timeout_sec)),
            check=False,
        )
    except subprocess.TimeoutExpired:
        _write_feedback(fb_dir, "time-limit-exceeded", f"Exceeded {timeout_sec}s time limit")
        return False, 43, ""

    if proc.returncode != 0:
        err_txt = (proc.stderr or "").strip()
        _write_feedback(fb_dir, "run-time-error", err_txt or f"Solution exited with code {proc.returncode}")
        return False, 43, proc.stdout
    return True, 0, proc.stdout


def _tokens_match(got_tok: str, exp_tok: str, float_eps: float | None) -> bool:
    if got_tok == exp_tok:
        return True
    if float_eps is None:
        return False
    try:
        got_val = float(got_tok)
        exp_val = float(exp_tok)
    except ValueError:
        return False
    if not (got_val == got_val and exp_val == exp_val):
        return False
    return abs(got_val - exp_val) <= float_eps * max(1.0, abs(exp_val))


def _run_deferred_standard(
    sol_cmd: list[str],
    judge_py: Path,
    in_file: Path,
    ans_file: Path,
    fb_dir: Path,
    timeout_sec: int,
) -> int:
    ok, fail_rc, team_out = _run_submission_once(sol_cmd, in_file, fb_dir, timeout_sec)
    if not ok:
        return fail_rc
    float_eps: float | None = None
    with contextlib.suppress(OSError, ValueError):
        raw_meta = judge_py.read_text(encoding="utf-8").strip()
        if raw_meta.startswith("EPS="):
            raw_val = raw_meta[4:].strip()
            if raw_val and raw_val.lower() != "none":
                float_eps = float(raw_val)

    exp_out = ans_file.read_text(encoding="utf-8", errors="replace") if ans_file.is_file() else ""
    got_tokens = team_out.split()
    exp_tokens = exp_out.split()
    if len(got_tokens) != len(exp_tokens):
        _write_feedback(
            fb_dir,
            "wrong-answer",
            f"Token count mismatch: got {len(got_tokens)}, expected {len(exp_tokens)}",
        )
        return 43
    for idx, (gt, et) in enumerate(zip(got_tokens, exp_tokens, strict=True), start=1):
        if not _tokens_match(gt, et, float_eps):
            _write_feedback(
                fb_dir,
                "wrong-answer",
                f"Token {idx} mismatch: got {gt!r}, expected {et!r}",
            )
            return 43
    _write_feedback(fb_dir, "accepted", "OK")
    return 42


def _run_deferred_custom_checker(
    sol_cmd: list[str],
    judge_py: Path,
    in_file: Path,
    ans_file: Path,
    fb_dir: Path,
    timeout_sec: int,
) -> int:
    ok, fail_rc, team_out = _run_submission_once(sol_cmd, in_file, fb_dir, timeout_sec)
    if not ok:
        return fail_rc
    chk_proc = subprocess.run(
        [sys.executable, "-u", str(judge_py), str(in_file), str(ans_file), str(fb_dir)],
        cwd=str(Path.cwd()),
        input=team_out,
        capture_output=True,
        text=True,
        timeout=max(5.0, float(timeout_sec) * 2.0),
        check=False,
    )
    jm_path = fb_dir / "judgemessage.txt"
    judge_msg = jm_path.read_text(encoding="utf-8", errors="replace").strip() if jm_path.is_file() else ""
    if not judge_msg and chk_proc.stderr:
        judge_msg = chk_proc.stderr.strip()
    if chk_proc.returncode == 42:
        _write_feedback(fb_dir, "accepted", judge_msg)
        return 42
    if chk_proc.returncode == 43:
        _write_feedback(fb_dir, "wrong-answer", judge_msg or "Checker returned exit 43 (WA)")
        return 43
    _write_feedback(fb_dir, "judge-error", f"Checker exited with code {chk_proc.returncode}")
    return chk_proc.returncode


def main() -> int:
    mode = sys.argv[1]
    timeout_sec = max(1, int(sys.argv[2]))
    judge_py = Path(sys.argv[3])
    in_file = Path(sys.argv[4])
    ans_file = Path(sys.argv[5])
    fb_dir = Path(sys.argv[6])

    sol_cmd = _find_submission_cmd(Path.cwd(), sys.executable)
    if sol_cmd is None:
        _write_feedback(fb_dir, "judge-error", f"No compiled submission found in {Path.cwd()}")
        return 1

    if mode == "interactive":
        return _run_interactive(sol_cmd, judge_py, in_file, ans_file, fb_dir, timeout_sec)
    if mode == "communication":
        return _run_communication(sol_cmd, judge_py, in_file, ans_file, fb_dir, timeout_sec)
    if mode == "deferred_custom_checker":
        return _run_deferred_custom_checker(sol_cmd, judge_py, in_file, ans_file, fb_dir, timeout_sec)
    return _run_deferred_standard(sol_cmd, judge_py, in_file, ans_file, fb_dir, timeout_sec)


if __name__ == "__main__":
    sys.exit(main())
'''


def resolve_python_exe() -> str:
    """Return a runnable Python interpreter even when packaged as a frozen .exe."""
    if not getattr(sys, "frozen", False):
        return sys.executable
    return shutil.which("python") or shutil.which("python3") or sys.executable


def _ensure_compiled_bridge_class(cache_dir: Path) -> Path:
    src_hash = hashlib.sha256(_BRIDGE_JAVA_SOURCE.encode("utf-8")).hexdigest()[:16]
    cls_dir = cache_dir / f"cls_{src_hash}"
    cls_file = cls_dir / f"{_BRIDGE_CLASS_NAME}.class"
    if cls_file.is_file():
        return cls_file

    javac_exe = shutil.which("javac")
    if not javac_exe:
        raise FileNotFoundError(
            "JDK 'javac' not found on PATH; required to package the PC^2 CLICS Java validator bridge."
        )

    cls_dir.mkdir(parents=True, exist_ok=True)
    java_path = cls_dir / f"{_BRIDGE_CLASS_NAME}.java"
    java_path.write_text(_BRIDGE_JAVA_SOURCE, encoding="utf-8")
    proc = subprocess.run(
        [javac_exe, "--release", "17", str(java_path.name)],
        cwd=str(cls_dir),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0 or not cls_file.is_file():
        raise RuntimeError(
            f"Failed compiling {_BRIDGE_CLASS_NAME}.java: {(proc.stderr or proc.stdout).strip()}"
        )
    return cls_file


def build_validator_bridge_jar(
    dest_jar_path: Path,
    judge_script_path: Path | None = None,
    *,
    execution_mode: str = "custom_checker",
    timeout_sec: int = 5,
    float_epsilon: float | None = None,
    python_exe: str | None = None,
) -> Path:
    """Package a self-contained PC^2 CLICS validator JAR wrapping a Python judge/runner."""
    if judge_script_path is not None:
        if not judge_script_path.is_file():
            raise FileNotFoundError(f"Judge script not found: {judge_script_path}")
        judge_bytes = judge_script_path.read_bytes()
    else:
        if execution_mode not in {"deferred_standard", "deferred_float"}:
            raise FileNotFoundError(
                f"Judge script path is required for execution_mode={execution_mode!r}."
            )
        judge_bytes = f"EPS={float_epsilon!r}\n".encode()

    py_exe = (python_exe or resolve_python_exe()).strip()
    cache_root = Path(tempfile.gettempdir()) / "pc2_bridge_jar_cache"
    cls_file = _ensure_compiled_bridge_class(cache_root)

    key_hash = hashlib.sha256()
    key_hash.update(cls_file.read_bytes())
    key_hash.update(judge_bytes)
    key_hash.update(_WORKER_PY_SOURCE.encode("utf-8"))
    key_hash.update(f"|{execution_mode}|{timeout_sec}|{float_epsilon}|{py_exe}".encode())
    cached_jar = cache_root / f"bridge_{key_hash.hexdigest()[:20]}.jar"

    if not cached_jar.is_file():
        cache_root.mkdir(parents=True, exist_ok=True)
        manifest = f"Manifest-Version: 1.0\nMain-Class: {_BRIDGE_CLASS_NAME}\n"
        with zipfile.ZipFile(cached_jar, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("META-INF/MANIFEST.MF", manifest)
            zf.write(cls_file, f"{_BRIDGE_CLASS_NAME}.class")
            zf.writestr("judge.py", judge_bytes)
            zf.writestr("worker.py", _WORKER_PY_SOURCE.encode("utf-8"))
            zf.writestr("python_exe.txt", py_exe.encode("utf-8"))
            zf.writestr("mode.txt", execution_mode.encode("utf-8"))
            zf.writestr("timeout.txt", str(max(1, int(timeout_sec))).encode("utf-8"))

    dest_jar_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(cached_jar, dest_jar_path)
    return dest_jar_path
