"""Compile-check generated TypeScript with tsc --noEmit.

tsc and the Playwright types come from tscheck/node_modules (run
`npm ci` in tscheck/ once). TSC_PATH can point at another tsc binary.
"""
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

TSCHECK_DIR = Path(__file__).resolve().parent / "tscheck"
ERROR_LINE = re.compile(r"^(?P<file>.+?)\((?P<line>\d+),(?P<col>\d+)\): error (?P<code>TS\d+): "
                        r"(?P<message>.*)$")


class CompilerUnavailable(RuntimeError):
    """tsc or the Playwright types are not installed."""


@dataclass(frozen=True)
class CompileError:
    file: str
    line: int
    column: int
    code: str
    message: str

    def __str__(self):
        return f"{self.file}:{self.line}:{self.column} {self.code} {self.message}"


@dataclass
class CompileResult:
    errors: list = field(default_factory=list)
    files_checked: int = 0

    def errors_for(self, path):
        return [e for e in self.errors if e.file == path]


def find_tsc():
    candidate = os.getenv("TSC_PATH") or str(TSCHECK_DIR / "node_modules" / ".bin" / "tsc")
    if not Path(candidate).exists():
        raise CompilerUnavailable(
            f"tsc not found at {candidate}. Run `npm ci` in tscheck/, set TSC_PATH, "
            "or set COMPILE_CHECK=skip.")
    if not (TSCHECK_DIR / "node_modules" / "@playwright" / "test").exists():
        raise CompilerUnavailable("@playwright/test types missing. Run `npm ci` in tscheck/.")
    return candidate


def parse_tsc_output(output):
    errors = []
    for raw in output.splitlines():
        match = ERROR_LINE.match(raw.strip())
        if match:
            errors.append(CompileError(
                file=match["file"].replace("\\", "/"), line=int(match["line"]),
                column=int(match["col"]), code=match["code"], message=match["message"]))
        elif raw.startswith(" ") and errors:
            last = errors[-1]
            errors[-1] = CompileError(last.file, last.line, last.column, last.code,
                                      f"{last.message} {raw.strip()}")
    return errors


def compile_files(files, timeout=120):
    """Type-check a set of files.

    Args:
        files: dict of relative path (for example "tests/home.spec.ts") to source.

    Returns:
        CompileResult. Error paths use the same relative paths as the keys.
    """
    tsc = find_tsc()
    TSCHECK_DIR.joinpath(".work").mkdir(exist_ok=True)
    workdir = Path(tempfile.mkdtemp(dir=TSCHECK_DIR / ".work"))
    try:
        for rel, source in files.items():
            target = workdir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(source, encoding="utf-8")
        (workdir / "tsconfig.json").write_text(
            '{"extends": "../../tsconfig.base.json", "include": ["**/*.ts"]}', encoding="utf-8")
        proc = subprocess.run([tsc, "-p", ".", "--pretty", "false"], cwd=workdir,
                              capture_output=True, text=True, timeout=timeout, check=False)
        output = proc.stdout + proc.stderr
        errors = parse_tsc_output(output)
        if proc.returncode != 0 and not errors:
            raise CompilerUnavailable(f"tsc exited {proc.returncode}: {output.strip()[:500]}")
        return CompileResult(errors=errors, files_checked=len(files))
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
