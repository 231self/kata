"""Actions for the batch-capacity fixture, independent of the graph runner."""

from __future__ import annotations

import ast
import hashlib
import json
import operator
import os
import re
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from .feature import FEATURE_ACTIONS, FEATURE_INPUT, FeatureActions
from .harness import (
    CodexHarness,
    CodingRequest,
    CodingResult,
    HarnessError,
    WorktreeHarness,
)
from .models import ActionResult, ArtifactDraft
from .planner import (
    PLANNER_INPUT,
    OmlxSettings,
    PlannerConfigurationError,
    plan_with_magenticbrain,
)

_APP = "quota.py"
_DOMAIN = "quota_domain.py"
_POLICY = "policy.json"
_TRACKS = {"application": {_APP, _DOMAIN}, "configuration": {_POLICY}}
_CANDIDATE_NODES = ("integrate", "revise_implementation", "revise_security")
_GATES = ("test", "architecture_review", "security_review")
_QUEUE_METRIC = "queue.max_items"
_QUEUE_OBSERVATIONS = (4, 11, 20, 40, 12)
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_GIT_IDENTITY = {
    "GIT_AUTHOR_NAME": "SDLC Graph Lab",
    "GIT_COMMITTER_NAME": "SDLC Graph Lab",
    "GIT_AUTHOR_EMAIL": "worktrees@example.invalid",
    "GIT_COMMITTER_EMAIL": "worktrees@example.invalid",
}
_ARITHMETIC = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}


class FixtureError(RuntimeError):
    """A fixture action cannot proceed."""


def _json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, indent=2) + "\n"


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _write(directory: Path, path: str, data: str) -> None:
    (directory / path).write_text(data, encoding="utf-8")


def _bootstrap(repository: Path) -> None:
    """Prepare the empty fixture base without touching any user repository."""
    if repository.is_dir():
        return
    repository.parent.mkdir(parents=True, exist_ok=True)
    env = {key: os.environ[key] for key in ("PATH",) if key in os.environ}
    env.update(
        _GIT_IDENTITY,
        GIT_AUTHOR_DATE="2000-01-01T00:00:00Z",
        GIT_COMMITTER_DATE="2000-01-01T00:00:00Z",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
    )
    with tempfile.TemporaryDirectory(prefix="seed-", dir=repository.parent) as temp:
        seed = Path(temp) / "repository"
        seed.mkdir()
        commands = (
            ["init", "--quiet", "--template=", "--initial-branch=main"],
            [
                "commit",
                "--quiet",
                "--allow-empty",
                "-m",
                "Initialize the batch-capacity fixture",
            ],
        )
        for command in commands:
            subprocess.run(
                ["git", "-C", str(seed), *command],
                env=env,
                check=True,
                capture_output=True,
                timeout=20,
            )
        seed.rename(repository)


def _module(source: str) -> ast.Module:
    if len(source.encode()) > 4096:
        raise FixtureError("Fixture Python source exceeds 4 KiB")
    try:
        module = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError) as exc:
        raise FixtureError("Fixture Python source cannot be parsed") from exc
    if sum(1 for _ in ast.walk(module)) > 64:
        raise FixtureError("Fixture Python source exceeds the expression budget")
    return module


def _arithmetic(expression: ast.expr, arguments: dict[str, int]) -> int:
    """Interpret a bounded formula without executing candidate Python."""
    if isinstance(expression, ast.Name) and expression.id in arguments:
        return arguments[expression.id]
    if (
        isinstance(expression, ast.Constant)
        and type(expression.value) is int
        and abs(expression.value) <= 10_000
    ):
        return expression.value
    if isinstance(expression, ast.BinOp) and type(expression.op) in _ARITHMETIC:
        left = _arithmetic(expression.left, arguments)
        right = _arithmetic(expression.right, arguments)
        try:
            value = _ARITHMETIC[type(expression.op)](left, right)
        except ZeroDivisionError as exc:
            raise FixtureError("Batch formula divided by zero") from exc
        if abs(value) <= 1_000_000_000:
            return value
    raise FixtureError("Batch formula uses an unsupported expression")


def _delegates(app: ast.Module) -> bool:
    if len(app.body) != 1 or not isinstance(app.body[0], ast.ImportFrom):
        return False
    statement = app.body[0]
    return (
        statement.level == 0
        and statement.module == "quota_domain"
        and len(statement.names) == 1
        and statement.names[0].name == "batches"
        and statement.names[0].asname is None
    )


def _formula(app_source: str, domain_source: str | None) -> ast.expr:
    app = _module(app_source)
    module = (
        _module(domain_source) if domain_source is not None and _delegates(app) else app
    )
    if len(module.body) != 1 or not isinstance(module.body[0], ast.FunctionDef):
        raise FixtureError("Expected a single batches(items, batch_size) function")
    function = module.body[0]
    arguments = function.args
    if (
        function.name != "batches"
        or [arg.arg for arg in arguments.args] != ["items", "batch_size"]
        or arguments.posonlyargs
        or arguments.kwonlyargs
        or arguments.vararg
        or arguments.kwarg
        or arguments.defaults
        or any(argument.annotation is not None for argument in arguments.args)
        or function.decorator_list
        or function.returns is not None
        or function.type_params
        or len(function.body) != 1
        or not isinstance(function.body[0], ast.Return)
        or function.body[0].value is None
    ):
        raise FixtureError(
            "Expected batches(items, batch_size) to return one arithmetic expression"
        )
    return function.body[0].value


def _policy(source: str) -> dict:
    if len(source.encode()) > 4096:
        raise FixtureError("Fixture policy exceeds 4 KiB")
    try:
        policy = json.loads(source)
    except (ValueError, RecursionError) as exc:
        raise FixtureError("Fixture policy is not valid JSON") from exc
    if (
        not isinstance(policy, dict)
        or set(policy) != {"max_items", "audit_payload"}
        or type(policy["max_items"]) is not int
        or not 1 <= policy["max_items"] <= 10_000
        or policy["audit_payload"] not in ("full", "metadata-only")
    ):
        raise FixtureError("Fixture policy does not match the batch-capacity schema")
    return policy


def _result(
    kind: str, name: str, data: dict, *, uri: str | None = None
) -> ActionResult:
    return ActionResult(
        output=data, artifacts=[ArtifactDraft(kind=kind, name=name, data=data, uri=uri)]
    )


def _replace_file(directory: Path, filename: str, text: str) -> None:
    """Publish the fixture manifest with a replace safe to replay after process exit."""
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=directory, mode="w", encoding="utf-8", delete=False
    ) as temporary:
        path = Path(temporary.name)
        try:
            temporary.write(text)
            temporary.flush()
            os.fsync(temporary.fileno())
            path.replace(directory / filename)
        finally:
            path.unlink(missing_ok=True)


@dataclass
class FixtureActions:
    run_id: str
    step_id: str
    mode: str
    work_root: Path
    inputs: dict
    outputs: dict
    params: dict
    attempt: int = 1

    @property
    def directory(self) -> Path:
        return self.work_root / "fixture-runs" / _digest(self.run_id)

    @property
    def repository(self) -> Path:
        return self.directory / "source"

    @property
    def harness(self) -> WorktreeHarness:
        return WorktreeHarness(self.repository, self.directory / "worktrees")

    def read_output(self, node: str) -> dict:
        result = self.outputs.get(node)
        if not isinstance(result, dict):
            raise FixtureError(f"Required output from {node} is unavailable")
        return result

    def requirements(self) -> ActionResult:
        _bootstrap(self.repository)
        last_telemetry = self.outputs.get("telemetry", {})
        iteration = last_telemetry.get("iteration", 0) + 1
        ceiling = max(20, last_telemetry.get("observed_max_items", 20))
        feedback_ids: list[str] = []
        for observation in self.inputs.get("feedback", []):
            value = observation.get("value")
            if (
                observation.get("metric") == _QUEUE_METRIC
                and type(value) in (int, float)
                and 1 <= value <= 10_000
                and value == int(value)
            ):
                ceiling = max(ceiling, int(value))
                feedback_ids.append(observation["id"])
        return _result(
            "requirements",
            f"Batch-capacity requirements {iteration}",
            {
                "iteration": iteration,
                "summary": "Estimate worker batches, keep the formula isolated, and record metadata-only audit policy.",
                "max_items": ceiling,
                "feedback_ids": feedback_ids,
                "base_sha": self.harness.head_sha(),
            },
        )

    def design(self) -> ActionResult:
        requirements = self.read_output("requirements")
        use_domain = "revise_design" in self.outputs
        return _result(
            "design",
            "Batch-capacity design",
            {
                **requirements,
                "layout": "domain-boundary" if use_domain else "single-module",
                "module": _DOMAIN if use_domain else _APP,
            },
        )

    def plan(self) -> ActionResult:
        design = self.read_output("design")
        if selection := self.inputs.get(PLANNER_INPUT):
            settings = OmlxSettings.from_env()
            if settings is None:
                raise PlannerConfigurationError(
                    "MagenticBrain requires an oMLX endpoint"
                )
            proposal = plan_with_magenticbrain(
                replace(settings, model=selection["model"]),
                module=design["module"],
                paths=sorted(_TRACKS["application"])
                if design["module"] == _DOMAIN
                else [_APP],
                policy_path=_POLICY,
                ceiling=design["max_items"],
            )
            application = proposal["assignments"]["application"]
            configuration = proposal["assignments"]["configuration"]
            return _result(
                "plan",
                "MagenticBrain worktree assignments",
                {
                    **design,
                    **proposal,
                    "planner": "magenticbrain",
                    "tracks": {
                        "application": application["paths"],
                        "configuration": [configuration["path"]],
                    },
                    "round_up": application["round_up"],
                    "metadata_only": configuration["audit_payload"] == "metadata-only",
                },
            )
        return _result(
            "plan",
            "Independent development tracks",
            {
                **design,
                "tracks": {track: sorted(paths) for track, paths in _TRACKS.items()},
                "round_up": "revise_implementation" in self.outputs,
                "metadata_only": "revise_security" in self.outputs,
            },
        )

    def edit(
        self,
        *,
        base: str,
        prompt: str,
        edit: Callable[[Path], None],
        paths: set[str],
    ) -> CodingResult:
        operation_id = self.step_id
        if self.mode == "codex":
            operation_id = f"{self.step_id}/attempt-{self.attempt}"
        request = CodingRequest(operation_id=operation_id, prompt=prompt, base_ref=base)
        if self.mode == "demo":
            result = self.harness.apply(request, edit)
        elif self.mode == "codex":
            timeout = float(os.getenv("SDLC_CODEX_TIMEOUT_SECONDS", "600"))
            codex = CodexHarness(
                self.repository,
                self.directory / "worktrees",
                enabled=os.getenv("SDLC_ENABLE_CODEX") == "1",
                executable=os.getenv("SDLC_CODEX_EXECUTABLE", "codex"),
                timeout_seconds=timeout,
            )
            result = codex.run(request)
        else:
            raise FixtureError("Unknown coding mode")
        if not set(result.changed_paths) <= paths:
            raise FixtureError(
                "Candidate modified files outside its assigned development track"
            )
        return result

    @staticmethod
    def write_application(checkout: Path, *, module: str, round_up: bool) -> None:
        formula = (
            "(items + batch_size - 1) // batch_size"
            if round_up
            else "items // batch_size"
        )
        _write(
            checkout, module, f"def batches(items, batch_size):\n    return {formula}\n"
        )
        if module == _DOMAIN:
            _write(checkout, _APP, "from quota_domain import batches\n")

    @staticmethod
    def application_prompt(module: str) -> str:
        layout = (
            f"Define it in {_DOMAIN} and re-export it with a single import line in {_APP}."
            if module == _DOMAIN
            else f"Define it in {_APP}."
        )
        return (
            "Implement batches(items, batch_size), which returns the integer count of "
            "batches needed for nonnegative items and positive batch_size. Round any partial "
            f"batch up. {layout} Use a single return with integer arithmetic only. "
            "Do not add decorators, imports besides the re-export, other files, or extra code."
        )

    def implement(self) -> ActionResult:
        plan = self.read_output("plan")
        track = self.params.get("track")
        if track == "application":
            prompt = self.application_prompt(plan["module"])

            def edit(checkout: Path) -> None:
                self.write_application(
                    checkout, module=plan["module"], round_up=plan["round_up"]
                )

        elif track == "configuration":
            policy = {
                "max_items": plan["max_items"],
                "audit_payload": "metadata-only" if plan["metadata_only"] else "full",
            }
            codex_policy = {**policy, "audit_payload": "metadata-only"}
            prompt = (
                f"Create only {_POLICY} with this exact JSON.\n{_json(codex_policy)}"
            )

            def edit(checkout: Path) -> None:
                _write(checkout, _POLICY, _json(policy))

        else:
            raise FixtureError("Unknown development track")
        paths = (
            set(plan["tracks"][track])
            if plan.get("planner") == "magenticbrain"
            else _TRACKS[track]
        )
        result = self.edit(base=plan["base_sha"], prompt=prompt, edit=edit, paths=paths)
        return _result(
            "git-commit",
            f"{track.capitalize()} worktree contribution",
            result.model_dump(mode="json"),
            uri=f"git:{result.commit_sha}",
        )

    def _candidate(self) -> dict:
        candidates = [
            self.outputs[node] for node in _CANDIDATE_NODES if node in self.outputs
        ]
        if not candidates:
            raise FixtureError("No integrated candidate is available")
        return max(candidates, key=lambda candidate: candidate["revision"])

    def _publish_candidate(
        self, result: CodingResult, name: str, **extra
    ) -> ActionResult:
        previous = [
            self.outputs[node]["revision"]
            for node in _CANDIDATE_NODES
            if node in self.outputs
        ]
        return _result(
            "git-commit",
            name,
            {
                **result.model_dump(mode="json"),
                "revision": max(previous, default=0) + 1,
                **extra,
            },
            uri=f"git:{result.commit_sha}",
        )

    def integrate(self) -> ActionResult:
        base = self.read_output("plan")["base_sha"]
        app = self.read_output("implement_application")["commit_sha"]
        configuration = self.read_output("implement_configuration")["commit_sha"]
        result = self.harness.merge(
            self.step_id, base_ref=base, candidates=[app, configuration]
        )
        return self._publish_candidate(
            result, "Integrated candidate", contributing_commits=[app, configuration]
        )

    def _read(self, sha: str, path: str, *, required: bool = True) -> str | None:
        try:
            return self.harness.read_file(sha, path)
        except (HarnessError, UnicodeError) as exc:
            if required:
                raise FixtureError(f"Candidate has no readable {path}") from exc
            return None

    def test(self) -> ActionResult:
        sha = self._candidate()["commit_sha"]
        limit = self.read_output("requirements")["max_items"]
        checks: list[dict] = []
        try:
            policy = _policy(self._read(sha, _POLICY))
            checks.append(
                {
                    "case": "requested batch ceiling",
                    "expected": limit,
                    "actual": policy["max_items"],
                    "passed": policy["max_items"] == limit,
                }
            )
            formula = _formula(
                self._read(sha, _APP), self._read(sha, _DOMAIN, required=False)
            )
            cases = [
                (items, size) for size in range(1, 8) for items in range(limit + 1)
            ]
            for items, size in cases:
                actual = _arithmetic(formula, {"items": items, "batch_size": size})
                expected = (items + size - 1) // size
                if actual != expected:
                    checks.append(
                        {
                            "case": "partial batch",
                            "items": items,
                            "batch_size": size,
                            "expected": expected,
                            "actual": actual,
                            "passed": False,
                        }
                    )
                    break
            else:
                checks.append(
                    {
                        "case": "batch arithmetic",
                        "cases": 7 * (limit + 1),
                        "passed": True,
                    }
                )
        except FixtureError as exc:
            checks.append(
                {"case": "fixture contract", "message": str(exc), "passed": False}
            )
        return _result(
            "quality-report",
            "Deterministic quality gate",
            {
                "commit_sha": sha,
                "passed": all(check["passed"] for check in checks),
                "checks": checks,
            },
        )

    def revise_implementation(self) -> ActionResult:
        sha = self._candidate()["commit_sha"]
        module = self.read_output("design")["module"]

        def edit(checkout: Path) -> None:
            self.write_application(checkout, module=module, round_up=True)

        result = self.edit(
            base=sha,
            prompt=self.application_prompt(module),
            edit=edit,
            paths=_TRACKS["application"],
        )
        return self._publish_candidate(result, "Repaired batch arithmetic")

    def architecture_review(self) -> ActionResult:
        sha = self._candidate()["commit_sha"]
        try:
            app = _module(self._read(sha, _APP))
            domain = self._read(sha, _DOMAIN, required=False)
            passed = _delegates(app) and domain is not None
        except FixtureError:
            passed = False
        return _result(
            "review",
            "Independent architecture review",
            {
                "commit_sha": sha,
                "reviewer": "architecture-boundary",
                "passed": passed,
                "rule": "The entry module delegates batch arithmetic to the domain module.",
                "finding": None
                if passed
                else "Batch arithmetic is still owned by the entry module.",
            },
        )

    def security_review(self) -> ActionResult:
        sha = self._candidate()["commit_sha"]
        try:
            passed = (
                _policy(self._read(sha, _POLICY))["audit_payload"] == "metadata-only"
            )
        except FixtureError:
            passed = False
        return _result(
            "review",
            "Independent security policy review",
            {
                "commit_sha": sha,
                "reviewer": "audit-data-minimization",
                "passed": passed,
                "rule": "The fixture audit policy permits metadata only.",
                "finding": None
                if passed
                else "The fixture declares more audit detail than required.",
            },
        )

    def revise_design(self) -> ActionResult:
        review = self.read_output("architecture_review")
        return _result(
            "design-change",
            "Require a separate domain module",
            {
                "replaces": review["commit_sha"],
                "layout": "domain-boundary",
                "finding": review["finding"],
            },
        )

    def revise_security(self) -> ActionResult:
        sha = self._candidate()["commit_sha"]
        policy = _policy(self._read(sha, _POLICY))
        policy["audit_payload"] = "metadata-only"
        text = _json(policy)

        def edit(checkout: Path) -> None:
            _write(checkout, _POLICY, text)

        result = self.edit(
            base=sha,
            prompt=f"Replace only {_POLICY} with this exact JSON.\n{text}",
            edit=edit,
            paths=_TRACKS["configuration"],
        )
        return self._publish_candidate(result, "Applied metadata-only audit policy")

    def package(self) -> ActionResult:
        sha = self._candidate()["commit_sha"]
        for gate in _GATES:
            result = self.read_output(gate)
            if result.get("passed") is not True or result.get("commit_sha") != sha:
                raise FixtureError(f"Candidate {gate} evidence is missing or stale")
        manifest = {
            "commit_sha": sha,
            "iteration": self.read_output("requirements")["iteration"],
            "files": {
                path: _digest(self._read(sha, path))
                for path in (_APP, _DOMAIN, _POLICY)
            },
            "gates": list(_GATES),
        }
        package = {**manifest, "manifest_sha256": _digest(_json(manifest))}
        return _result(
            "release-candidate", "Verified release candidate", package, uri=f"git:{sha}"
        )

    def release(self) -> ActionResult:
        package = dict(self.read_output("package"))
        approval = self.read_output("approve")
        if approval.get("approved") is not True or not approval.get("artifact_ids"):
            raise FixtureError(
                "Release requires a recorded human approval of the candidate"
            )
        digest = package.pop("manifest_sha256")
        if not _DIGEST.fullmatch(digest) or _digest(_json(package)) != digest:
            raise FixtureError("Release manifest does not match its recorded digest")
        manifest = {
            **package,
            "manifest_sha256": digest,
            "approval_id": approval["approval_id"],
        }
        _replace_file(self.directory / "releases", f"{digest}.json", _json(manifest))
        return _result(
            "release",
            "Published local release manifest",
            manifest,
            uri=f"release:{digest}",
        )

    def telemetry(self) -> ActionResult:
        release = self.read_output("release")
        requirements = self.read_output("requirements")
        limit = requirements["max_items"]
        observed = max(_QUEUE_OBSERVATIONS)
        above_limit = sum(items > limit for items in _QUEUE_OBSERVATIONS)
        return _result(
            "telemetry",
            "Synthetic production queue sample",
            {
                "commit_sha": release["commit_sha"],
                "iteration": requirements["iteration"],
                "metric": _QUEUE_METRIC,
                "observed_max_items": observed,
                "configured_max_items": limit,
                "sample_count": len(_QUEUE_OBSERVATIONS),
                "above_limit_count": above_limit,
                "follow_up": above_limit > 0,
                "source": "local-simulator",
            },
        )


_ACTIONS = {
    "requirements": FixtureActions.requirements,
    "design": FixtureActions.design,
    "plan": FixtureActions.plan,
    "implement": FixtureActions.implement,
    "integrate": FixtureActions.integrate,
    "test": FixtureActions.test,
    "revise_implementation": FixtureActions.revise_implementation,
    "architecture_review": FixtureActions.architecture_review,
    "security_review": FixtureActions.security_review,
    "revise_design": FixtureActions.revise_design,
    "revise_security": FixtureActions.revise_security,
    "package": FixtureActions.package,
    "release": FixtureActions.release,
    "telemetry": FixtureActions.telemetry,
}


def execute_action(
    handler: str,
    *,
    run_id: str,
    step_id: str,
    attempt: int,
    mode: str,
    work_root: Path,
    inputs: dict,
    outputs: dict,
    params: dict,
    artifact_ids: list[str],
) -> ActionResult:
    del artifact_ids
    if handler in FEATURE_ACTIONS or handler == "feature_review":
        if mode not in {"feature", "codex"} or FEATURE_INPUT not in inputs:
            raise FixtureError(
                "Feature actions require a submitted spec and a selected runner"
            )
        feature = FeatureActions(
            run_id, step_id, attempt, work_root, inputs[FEATURE_INPUT], outputs
        )
        if handler == "feature_review":
            return feature.review(params["focus"])
        return FEATURE_ACTIONS[handler](feature)
    action = _ACTIONS.get(handler)
    if action is None:
        raise FixtureError(f"Unknown action handler {handler!r}")
    return action(
        FixtureActions(
            run_id, step_id, mode, work_root, inputs, outputs, params, attempt
        )
    )
