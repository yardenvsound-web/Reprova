"""F14: Desktop/Plugin adapter. macOS installers (.pkg) tested by the catalog methodologies:
package, install, uninstall, engine and timing.

Nothing is installed on the Mac. Every attempt gets its own sandbox under the run's work folder:
    <sandbox>/root               the installer's payload lands here (its install-location under root)
    <sandbox>/root/Users/tester  HOME for every script and program the case runs
    <sandbox>/work               scratch files made by the case (input folders)
Every path is taken from the Target (`location`) and the case's steps; none is fixed in this file.

Target `location`: a .pkg file, or a folder holding one (the newest .pkg in it or one level down).
A relative location is resolved from the repo root (the demo fixture), `~` from the operator's home.

Placeholders in step paths and arguments: {root} {home} {work} {pkg} {pkg_dir}.
A relative path means relative to {root}. A path that resolves outside the sandbox is refused.

Case steps:
  {"action": "pkg_sha256", "file": "SHA256.txt"}      checksum published next to the installer
  {"action": "pkg_sha256", "sha256": "<hex>"}
  {"action": "pkg_signed"}                            pkgutil --check-signature
  {"action": "pkg_gatekeeper"}                        spctl: accepted as notarized Developer ID
  {"action": "payload_contains", "paths": ["Library/..."]}
  {"action": "install"}                               expand into the sandbox, run postinstall
  {"action": "install", "scripts": false}             payload only
  {"action": "assert_exists", "paths": [...]}
  {"action": "assert_absent", "paths": [...]}
  {"action": "make_files", "dir": "{work}/in", "files": ["a.wav", "b.txt"], "count": 0}
  {"action": "snapshot", "dir": "{root}"}             hashes every file under dir
  {"action": "assert_unchanged", "dir": "{root}"}     same hashes as the snapshot
  {"action": "run", "path": "Library/.../engine", "args": ["scan", "{work}/in", {"secret": "ref"}],
   "timeout_s": 30}
  {"action": "assert_exit", "code": 0}
  {"action": "assert_output", "contains": "..." | [...], "not_contains": ..., "stream": "both"}
  {"action": "assert_deterministic", "times": 3}      the last run gives the same output each time
  {"action": "assert_duration", "max_ms": 3000}       the last run finished within the limit

States: an assertion that does not hold, an installer that cannot be expanded, a script that exits
non-zero during install, or a program that hangs past its timeout is `failed` (the product).
A step that cannot run (unknown action, a path outside the sandbox, a program the case points to
that is not there, a missing macOS tool) is `error` (our engine or the test definition).
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path
from time import perf_counter
from typing import Any

from ..results import now_iso
from .base import TestAdapter

REPO_ROOT = Path(__file__).resolve().parents[3]
OUTPUT_LIMIT = 4000


class StepError(Exception):
    """The step cannot run as written: an execution error, never a product failure."""


class DesktopPluginAdapter(TestAdapter):
    name = "desktop_plugin"

    def __init__(self, target, ctx):
        super().__init__(target, ctx)
        self.pkg: Path | None = None
        self._expanded: Path | None = None
        self._expand_error: str | None = None
        self._setup_error: str | None = None

    # ---------------------------------------------------------------- target
    def _location(self) -> Path:
        raw = os.path.expanduser(str(self.target.get("location", "")).strip())
        p = Path(raw)
        return p if p.is_absolute() else REPO_ROOT / p

    def _find_pkg(self) -> Path | None:
        loc = self._location()
        if loc.is_file() and loc.suffix == ".pkg":
            return loc
        if loc.is_dir():
            found = [p for p in list(loc.glob("*.pkg")) + list(loc.glob("*/*.pkg")) if p.is_file()]
            if found:
                return max(found, key=lambda p: p.stat().st_mtime)
        return None

    def validate_configuration(self) -> str | None:
        self.pkg = self._find_pkg()
        if self.pkg is None:
            return f"No installer (.pkg) found at the target location {self.target.get('location')!r}"
        if not shutil.which("pkgutil"):
            self._setup_error = "pkgutil is not available on this runner (macOS only)"
        return None

    def discover_capabilities(self) -> dict[str, Any]:
        return {"steps": ["pkg_sha256", "pkg_signed", "pkg_gatekeeper", "payload_contains", "install",
                          "assert_exists", "assert_absent", "make_files", "snapshot", "assert_unchanged",
                          "run", "assert_exit", "assert_output", "assert_deterministic", "assert_duration"],
                "evidence": ["log"]}

    # ---------------------------------------------------------------- package
    def _tool(self, name: str) -> str:
        path = shutil.which(name)
        if not path:
            raise StepError(f"{name} is not available on this runner")
        return path

    def _expand(self) -> Path:
        """Expands the installer once per run; every attempt copies from this read-only copy."""
        if self._expanded:
            return self._expanded
        if self._expand_error:
            raise AssertionError(self._expand_error)
        out = self.ctx.work_dir / f"_expanded_{_slug(self.target['id'])}"
        shutil.rmtree(out, ignore_errors=True)
        proc = subprocess.run([self._tool("pkgutil"), "--expand-full", str(self.pkg), str(out)],
                              capture_output=True, text=True, timeout=120)
        if proc.returncode != 0:
            self._expand_error = f"The installer could not be expanded: {(proc.stderr or proc.stdout).strip()[:300]}"
            raise AssertionError(self._expand_error)
        self._expanded = out
        return out

    def _components(self) -> list[tuple[Path, Path | None, str]]:
        """(payload dir, scripts dir, install-location) for each component package inside."""
        base = self._expand()
        found = []
        for payload in sorted(base.rglob("Payload")):
            if not payload.is_dir():
                continue
            info = payload.parent / "PackageInfo"
            loc = "/"
            if info.is_file():
                m = re.search(r'install-location="([^"]*)"', info.read_text(encoding="utf-8", errors="replace"))
                loc = m.group(1) if m else "/"
            scripts = payload.parent / "Scripts"
            found.append((payload, scripts if scripts.is_dir() else None, loc))
        if not found:
            raise AssertionError("The installer has no payload")
        return found

    # ---------------------------------------------------------------- one case
    def execute(self, case, attempt=1):
        started_at, t0 = now_iso(), perf_counter()
        if self._setup_error:
            return self.result(case, "error", execution_error=self._setup_error, actual="Execution error (engine)",
                               started_at=started_at, finished_at=now_iso())
        log_path = self.safe_name(case["id"], attempt, ".log")
        sbx = Sandbox(self.ctx.work_dir / f"sbx_{_slug(case['id'])}_{attempt}", self.ctx.work_dir, self.pkg)
        lines = [f"case {case['id']} attempt {attempt}", f"installer {self.pkg.name}",
                 "paths: {sandbox} is this attempt's sandbox, {pkg_dir} the installer's folder"]
        steps = case.get("steps") or []
        state, actual, exec_error = "passed", f"All {len(steps)} steps passed", ""
        try:
            sbx.create()
            if not steps:
                raise StepError("the case has no steps")
            for i, step in enumerate(steps, 1):
                lines.append(f"step {i}: {_describe(step)}")
                self._step(step, sbx, lines)
        except AssertionError as exc:
            state, actual = "failed", self._scrub(str(exc), sbx)[:500]
            lines.append(f"FAILED: {actual}")
        except LookupError as exc:          # credential ref missing from the Keychain
            state, actual = "blocked", str(exc)
            lines.append(f"BLOCKED: {actual}")
        except subprocess.TimeoutExpired as exc:
            state, actual = "failed", self._scrub(f"Timed out after {exc.timeout:.0f} s: {_short(exc.cmd)}", sbx)
            lines.append(f"FAILED: {actual}")
        except Exception as exc:  # StepError and anything unexpected: our side, not the product
            state, actual, exec_error = ("error", "Execution error (engine)",
                                         self._scrub(f"{type(exc).__name__}: {exc}", sbx)[:500])
            lines.append(f"ERROR: {exec_error}")
        finally:
            sbx.remove()
            lines.append(f"state {state}")
            log_path.write_text(self._scrub("\n".join(lines), sbx) + "\n", encoding="utf-8")

        return self.result(case, state, actual=actual, execution_error=exec_error,
                           duration_ms=round((perf_counter() - t0) * 1000), started_at=started_at,
                           finished_at=now_iso(), evidence=[log_path.name])

    # ---------------------------------------------------------------- steps
    def _step(self, step: dict, sbx: "Sandbox", lines: list[str]) -> None:
        op = step.get("action")
        if op == "pkg_sha256":
            actual = hashlib.sha256(self.pkg.read_bytes()).hexdigest()
            expected = (step.get("sha256") or "").strip().lower()
            if not expected:
                published = self.pkg.parent / step.get("file", "SHA256.txt")
                if not published.is_file():
                    raise AssertionError(f"No checksum file {published.name} next to the installer")
                expected = _published_digest(published.read_text(encoding="utf-8", errors="replace"), self.pkg.name)
                if not expected:
                    raise AssertionError(f"{published.name} has no SHA-256 for {self.pkg.name}")
            lines.append(f"  sha256 {actual}, published {expected}")
            if actual != expected:
                raise AssertionError(f"SHA-256 does not match: published {expected[:12]}…, installer {actual[:12]}…")
        elif op == "pkg_signed":
            proc = subprocess.run([self._tool("pkgutil"), "--check-signature", str(self.pkg)],
                                  capture_output=True, text=True, timeout=60)
            out = (proc.stdout + proc.stderr).strip()
            lines.append(_indent(out))
            if proc.returncode != 0 or "no signature" in out.lower():
                raise AssertionError("The installer is not signed: " + _status_line(out))
        elif op == "pkg_gatekeeper":
            proc = subprocess.run([self._tool("spctl"), "--assess", "--type", "install", "-vv", str(self.pkg)],
                                  capture_output=True, text=True, timeout=60)
            out = (proc.stdout + proc.stderr).strip()
            lines.append(_indent(out))
            if proc.returncode != 0:
                raise AssertionError("Gatekeeper rejects the installer: "
                                     + "; ".join(x.strip() for x in out.replace(str(self.pkg), self.pkg.name).splitlines())[:300])
        elif op == "payload_contains":
            payload = [p for p, _, _ in self._components()]
            missing = [rel for rel in _paths(step) if not any((p / rel.lstrip("/")).exists() for p in payload)]
            if missing:
                raise AssertionError("Not in the installer payload: " + ", ".join(missing))
        elif op == "install":
            self._install(sbx, lines, run_scripts=step.get("scripts", True))
        elif op == "assert_exists":
            missing = [rel for rel in _paths(step) if not sbx.path(rel).exists()]
            if missing:
                raise AssertionError("Missing after install: " + ", ".join(missing))
        elif op == "assert_absent":
            left = [rel for rel in _paths(step) if sbx.path(rel).exists() or sbx.path(rel).is_symlink()]
            if left:
                raise AssertionError("Still present: " + ", ".join(left))
        elif op == "make_files":
            folder = sbx.path(step.get("dir", "{work}/in"))
            folder.mkdir(parents=True, exist_ok=True)
            names = list(step.get("files") or [])
            names += [f"file_{n:04d}.{step.get('ext', 'txt')}" for n in range(int(step.get("count", 0)))]
            for name in names:
                f = sbx.inside(folder / name)
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(step.get("content", "demo content\n").encode("utf-8"))
            lines.append(f"  {len(names)} file(s) in {sbx.show(folder)}")
        elif op == "snapshot":
            folder = sbx.path(step.get("dir", "{root}"))
            sbx.snapshots[str(folder)] = _tree_hashes(folder)
            lines.append(f"  {len(sbx.snapshots[str(folder)])} entries")
        elif op == "assert_unchanged":
            folder = sbx.path(step.get("dir", "{root}"))
            before = sbx.snapshots.get(str(folder))
            if before is None:
                raise StepError(f"no snapshot of {step.get('dir')} earlier in the case")
            diff = _diff(before, _tree_hashes(folder))
            if diff:
                raise AssertionError(f"{step.get('dir')} changed: " + "; ".join(diff))
        elif op == "run":
            self._run(step, sbx, lines)
        elif op == "assert_exit":
            last = sbx.last_run(step)
            if last["code"] != int(step.get("code", 0)):
                raise AssertionError(f"Exit code {last['code']}, expected {step.get('code', 0)}"
                                     + (f": {_first_line(last['stderr'])}" if last["stderr"] else ""))
        elif op == "assert_output":
            last = sbx.last_run(step)
            stream = step.get("stream", "both")
            text = {"stdout": last["stdout"], "stderr": last["stderr"]}.get(stream, last["stdout"] + last["stderr"])
            for want in _list(step.get("contains")):
                if want not in text:
                    raise AssertionError(f"Expected {want!r} in {stream}, got {_first_lines(text)!r}")
            for bad in _list(step.get("not_contains")):
                if bad in text:
                    raise AssertionError(f"Did not expect {bad!r} in {stream}")
        elif op == "assert_deterministic":
            last = sbx.last_run(step)
            for n in range(2, int(step.get("times", 3)) + 1):
                again = self._exec(last["argv"], sbx, last["timeout"])
                lines.append(f"  repeat {n}: exit {again['code']}, {len(again['stdout'])} chars")
                if (again["code"], again["stdout"]) != (last["code"], last["stdout"]):
                    raise AssertionError(f"Run {n} gave a different result than run 1")
        elif op == "assert_duration":
            last = sbx.last_run(step)
            limit = int(step.get("max_ms", 1000))
            if last["ms"] > limit:
                raise AssertionError(f"Took {last['ms']} ms, limit {limit} ms")
        else:
            raise StepError(f"unsupported desktop_plugin step: {op!r}")

    def _install(self, sbx: "Sandbox", lines: list[str], run_scripts: bool) -> None:
        for payload, scripts, location in self._components():
            dest = sbx.inside(sbx.root / location.lstrip("/"))
            shutil.copytree(payload, dest, symlinks=True, dirs_exist_ok=True)
            lines.append(f"  payload -> {sbx.show(dest)}")
            for phase in ("preinstall", "postinstall"):
                script = scripts / phase if scripts else None
                if not (run_scripts and script and script.is_file()):
                    continue
                # Installer's arguments: package path, destination, target volume, root.
                argv = [str(script), str(self.pkg), str(dest), str(sbx.root), str(sbx.root)]
                result = self._exec(argv, sbx, self._timeout({}), extra_env={"DSTROOT": str(sbx.root)})
                lines.append(f"  {phase}: exit {result['code']}" + _indent(result["stdout"] + result["stderr"]))
                if result["code"] != 0:
                    raise AssertionError(f"The installer's {phase} script exited with {result['code']}: "
                                         f"{_first_line(result['stderr'] or result['stdout'])}")

    def _run(self, step: dict, sbx: "Sandbox", lines: list[str]) -> None:
        if "path" not in step:
            raise StepError("run needs a path to the installed program")
        program = sbx.path(step["path"])
        if not program.is_file():
            raise StepError(f"{step['path']} is not installed in the sandbox; check it with assert_exists first")
        if not os.access(program, os.X_OK):
            raise AssertionError(f"{step['path']} is installed without execute permission")
        args = [self.secret(a["secret"]) if isinstance(a, dict) and a.get("secret") else sbx.expand(str(a))
                for a in step.get("args", [])]
        argv = [str(program), *args]
        result = self._exec(argv, sbx, self._timeout(step))
        sbx.runs.append(result)
        lines.append(f"  $ {_short(argv)}  -> exit {result['code']} in {result['ms']} ms")
        lines.append(_indent(result["stdout"], "  out| "))
        lines.append(_indent(result["stderr"], "  err| "))

    def _timeout(self, step: dict) -> float:
        return float(min(float(step.get("timeout_s", 30)), max(5.0, self.ctx.case_timeout_s)))

    def _exec(self, argv: list[str], sbx: "Sandbox", timeout: float, extra_env: dict | None = None) -> dict:
        env = {"HOME": str(sbx.home), "TMPDIR": str(sbx.tmp), "PATH": os.environ.get("PATH", os.defpath),
               "LANG": "en_US.UTF-8", "LC_ALL": "en_US.UTF-8", "USER": "tester", **(extra_env or {})}
        t0 = perf_counter()
        proc = subprocess.run(argv, cwd=str(sbx.work), env=env, capture_output=True, timeout=timeout)
        return {"argv": argv, "timeout": timeout, "code": proc.returncode,
                "stdout": proc.stdout.decode("utf-8", "replace")[:OUTPUT_LIMIT],
                "stderr": proc.stderr.decode("utf-8", "replace")[:OUTPUT_LIMIT],
                "ms": round((perf_counter() - t0) * 1000)}

    def _scrub(self, text: str, sbx: "Sandbox") -> str:
        """Evidence leaves the Mac: show sandbox paths as placeholders, not the operator's folders."""
        pairs = [(sbx.base, "{sandbox}"), (self.pkg.parent, "{pkg_dir}"), (self.ctx.work_dir, "{work_dir}")]
        for path, label in pairs:
            for variant in sorted({str(path), str(path.absolute()), str(path.resolve())}, key=len, reverse=True):
                text = text.replace(variant, label)
        return text

    def cleanup(self):
        if self._expanded:
            shutil.rmtree(self._expanded, ignore_errors=True)
        self._expanded = None


class Sandbox:
    """One attempt's private file system. Every path a step names must stay inside it."""

    def __init__(self, base: Path, work_dir: Path, pkg: Path):
        self.base = base
        self.allowed = work_dir.resolve()
        self.root = base / "root"
        self.home = self.root / "Users" / "tester"
        self.work = base / "work"
        self.tmp = base / "tmp"
        self.pkg = pkg
        self.snapshots: dict[str, dict] = {}
        self.runs: list[dict] = []

    def create(self) -> None:
        self.inside(self.base)
        shutil.rmtree(self.base, ignore_errors=True)
        for d in (self.home, self.work, self.tmp):
            d.mkdir(parents=True)

    def remove(self) -> None:
        if self.base.resolve().is_relative_to(self.allowed) and self.base.resolve() != self.allowed:
            shutil.rmtree(self.base, ignore_errors=True)

    def expand(self, text: str) -> str:
        return (text.replace("{root}", str(self.root)).replace("{home}", str(self.home))
                .replace("{work}", str(self.work)).replace("{pkg_dir}", str(self.pkg.parent))
                .replace("{pkg}", str(self.pkg)))

    def path(self, raw: str) -> Path:
        text = self.expand(str(raw))
        p = Path(text) if Path(text).is_absolute() else self.root / text
        return self.inside(p)

    def inside(self, p: Path) -> Path:
        """Refuses `..` tricks and any sandbox that is not under the run's work folder."""
        if not self.base.resolve().is_relative_to(self.allowed) or self.base.resolve() == self.allowed:
            raise StepError("the sandbox is not inside the run's work folder")
        path = Path(os.path.normpath(p.absolute()))
        sandbox = Path(os.path.normpath(self.base.absolute()))
        if not path.is_relative_to(sandbox):
            raise StepError(f"path {p} is outside the sandbox")
        return path

    def show(self, p: Path) -> str:
        try:
            return "{sandbox}/" + str(Path(p).relative_to(self.base))
        except ValueError:
            return str(p)

    def last_run(self, step: dict) -> dict:
        if not self.runs:
            raise StepError(f"{step.get('action')} needs a run step before it")
        return self.runs[-1]


# ---------------------------------------------------------------- helpers
def _slug(text: str) -> str:
    return "".join(x for x in str(text) if x.isalnum() or x in "-_.") or "x"


def _list(v) -> list[str]:
    if v is None:
        return []
    return [str(x) for x in v] if isinstance(v, list) else [str(v)]


def _paths(step: dict) -> list[str]:
    paths = _list(step.get("paths") or step.get("path"))
    if not paths:
        raise StepError(f"{step.get('action')} needs paths")
    return paths


def _published_digest(text: str, pkg_name: str) -> str:
    rows = [line.split() for line in text.splitlines() if line.strip()]
    for row in rows:
        if len(row) >= 2 and row[-1].lstrip("*") == pkg_name and re.fullmatch(r"[0-9a-fA-F]{64}", row[0]):
            return row[0].lower()
    singles = [row[0].lower() for row in rows if re.fullmatch(r"[0-9a-fA-F]{64}", row[0])]
    return singles[0] if len(singles) == 1 else ""


def _tree_hashes(folder: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not folder.exists():
        return out
    for p in sorted(folder.rglob("*")):
        rel = str(p.relative_to(folder))
        if p.is_symlink():
            out[rel] = "link:" + os.readlink(p)
        elif p.is_dir():
            out[rel] = "dir"
        elif p.is_file():
            out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def _diff(before: dict, after: dict) -> list[str]:
    added = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    changed = sorted(k for k in set(before) & set(after) if before[k] != after[k])
    out = []
    for label, items in (("added", added), ("removed", removed), ("changed", changed)):
        if items:
            out.append(f"{label} {', '.join(items[:5])}" + (f" (+{len(items) - 5} more)" if len(items) > 5 else ""))
    return out


def _describe(step: dict) -> str:
    shown = {k: ("<secret>" if isinstance(v, dict) and v.get("secret") else v) for k, v in step.items()}
    return " ".join(f"{k}={v}" for k, v in shown.items())


def _short(argv) -> str:
    parts = argv if isinstance(argv, (list, tuple)) else [str(argv)]
    return " ".join(str(Path(parts[0]).name) if i == 0 else str(a) for i, a in enumerate(parts))[:300]


def _indent(text: str, prefix: str = "  | ") -> str:
    text = (text or "").rstrip()
    return "\n".join(prefix + line for line in text.splitlines()) if text else ""


def _first_line(text: str) -> str:
    return (text or "").strip().splitlines()[0][:200] if (text or "").strip() else ""


def _first_lines(text: str, n: int = 4) -> str:
    return " / ".join((text or "").strip().splitlines()[:n])[:300]


def _status_line(out: str) -> str:
    for line in out.splitlines():
        if "status" in line.lower() or "rejected" in line.lower() or "accepted" in line.lower():
            return line.strip()[:200]
    return _first_line(out)
