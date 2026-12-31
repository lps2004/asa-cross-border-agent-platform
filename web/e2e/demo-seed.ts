import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import { resolve } from "node:path";

function pythonExecutable(): string {
  if (process.env.ASA_PYTHON) return process.env.ASA_PYTHON;
  if (process.platform === "win32" && existsSync("D:\\python3.13\\python.exe")) {
    return "D:\\python3.13\\python.exe";
  }
  return process.platform === "win32" ? "python" : "python3";
}

function repoRoot(): string {
  const fromWeb = resolve(process.cwd(), "..");
  if (existsSync(resolve(fromWeb, "scripts", "seed_demo_workflow.py"))) return fromWeb;
  return process.cwd();
}

export function seedDemo(kind: "workflow" | "in-transit"): void {
  const root = repoRoot();
  const python = pythonExecutable();
  const run = (script: string, args: string[] = []) => {
    execFileSync(python, [resolve(root, "scripts", script), ...args], {
      cwd: root,
      stdio: "inherit",
      env: { ...process.env, PYTHONIOENCODING: "utf-8" },
    });
  };
  if (kind === "workflow") {
    // Approval execution requires the staged change snapshot to remain latest,
    // so workflow tests must run against canonical snapshot v1 before demo snapshots.
    run("seed_demo_procurement.py", ["--restore"]);
    run("seed_demo_in_transit.py", ["--restore"]);
    run("seed_demo_workflow.py");
  } else {
    // Compose the in-transit (warehouse read facts) and procurement (M20) demo
    // snapshots so the replenishment hint and procurement page share one read model.
    run("seed_demo_procurement.py", ["--restore"]);
    run("seed_demo_in_transit.py", ["--restore"]);
    run("seed_demo_in_transit.py");
    run("seed_demo_procurement.py");
  }
}