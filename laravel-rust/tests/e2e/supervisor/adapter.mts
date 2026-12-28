// Deterministic stand-ins for the external runner and the Docker CLI. No network or daemon.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { basename, dirname, join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";

const root = dirname(process.argv[1]);
const role = basename(process.argv[1], ".mts");
assert.equal(process.env.SECRET, undefined);

function check(args: string[]) {
    assert.equal(args[0], "run");
    for (const flag of ["--rm", "--network=none", "--read-only"]) assert.ok(args.includes(flag));
    const mount = args[args.indexOf("-v") + 1];
    assert.ok(mount.endsWith(":/source:ro"));
    const source = mount.slice(0, -":/source:ro".length);
    const command = args.slice(args.indexOf("kata-check") + 1);
    if (command[0] === "sh") {
        assert.deepEqual(command, ["sh", "check"]);
        if (readFileSync(join(source, "src/message"), "utf8").trim() === "interrupted")
            process.exit(137);
    } else {
        assert.deepEqual(command, ["test", "-s", "src/message"]);
    }
    const result = spawnSync(command[0], command.slice(1), { cwd: source, stdio: "inherit" });
    process.exit(result.status ?? 1);
}

type Request = {
    node: string;
    runner_timeout_seconds: number;
    spec: { title: string };
    candidate: string;
    patch?: string;
    supervision?: { position: number; regression_requirements: string[] };
    supervisor_plan?: { candidate: string };
    failure?: { diagnostic: { findings: string[] } };
};

function patch(before: string, after: string) {
    return {
        patch: `diff --git a/src/message b/src/message
--- a/src/message
+++ b/src/message
@@ -1 +1 @@
-${before}
+${after}
`,
    };
}

async function implement({ spec: { title }, supervision }: Request) {
    if (title === "stop-active") {
        writeFileSync(join(root, "started"), "");
        const deadline = Date.now() + 45_000;
        while (!existsSync(join(root, "release"))) {
            assert.ok(Date.now() < deadline, "implementation was not released");
            await delay(25);
        }
    }
    if (title === "Other display") {
        assert.equal(supervision?.position, 2);
        assert.equal(supervision.regression_requirements.length, 1);
        assert.match(supervision.regression_requirements[0], /message SHALL change/);
        return patch("after", "second");
    }
    if (title === "supervised") return patch("before", "partial");
    if (title === "interrupted") return patch("before", "interrupted");
    return patch("before", "after");
}

function respond(request: Request) {
    const { candidate, node, spec } = request;
    assert.equal(node, role);
    assert.equal(request.runner_timeout_seconds, 1200);
    switch (node) {
        case "plan":
            return { plan: "Update message" };
        case "implement":
            return implement(request);
        case "acceptance":
        case "maintainability": {
            const passed =
                node === "maintainability" ||
                (spec.title !== "safety-stop" && !request.patch?.includes("+partial"));
            return {
                candidate,
                reviewer: node,
                passed,
                findings: passed ? [] : ["Message incomplete"],
            };
        }
        case "supervisor":
            if (spec.title === "safety-stop")
                return {
                    action: "stop",
                    diagnosis: "Would require credentials",
                    blocker: "safety",
                };
            return {
                action: "recover",
                diagnosis: "Incomplete",
                candidate,
                steps: ["Complete message"],
                verification: "Check message",
            };
        case "repair":
            assert.equal(request.supervisor_plan?.candidate, candidate);
            assert.deepEqual(request.failure?.diagnostic.findings, ["Message incomplete"]);
            return patch("before", "after");
        default:
            throw new Error(`Unexpected adapter: ${node}`);
    }
}

if (role === "docker") check(process.argv.slice(2));
else console.log(JSON.stringify(await respond(JSON.parse(readFileSync(0, "utf8")))));
