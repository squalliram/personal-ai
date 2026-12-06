const { spawnSync } = require("node:child_process");
const { createHash } = require("node:crypto");
const { appendFileSync, closeSync, fstatSync, mkdtempSync, openSync, readFileSync, rmSync, writeFileSync } = require("node:fs");
const { join } = require("node:path");

const INPUT_LIMIT = 12 * 1024 * 1024;
const OUTPUT_RECIPIENT = "age1ry79v2lep9e8me0ppdmuhueaevehhrl3vaqfc0fqltrah44evawq6mzwrs";
const repo = "squalliram/personal-ai";
const HOST_PATHS = ["instagram_agent", "octopus_energy", "notifications", "scripts/find-python.sh"];
const runtimeObjects = (ref) => HOST_PATHS.map((name) => `${ref}:${name}`);
const SSH_FAILURE = "cPanel transfer or draft preparation failed.";
const REVIEW_RECEIPT = 87;
const SSH_FAILURES = new Map([
  [70, "The cPanel checkout or its runtime tools are not ready."],
  [71, "The cPanel private staging area is unavailable or busy."],
  [72, "The cPanel host could not extract the private transfer."],
  [80, "The host is missing the Instagram database or render/review prerequisites."],
  [81, "No licensed library track with a usable file was available."],
  [82, "The text or visual review did not pass."],
  [83, "The Reel could not be rendered."],
  [84, "The host could not write the private preview."],
  [85, "The host rejected the private input or could not resume draft preparation."],
  [86, "The host encountered an unexpected error preparing the draft."],
  [255, "The SSH session could not be established or was interrupted."],
]);

class PublicFailure extends Error {}

function input(name) {
  return process.env["INPUT_" + name.toUpperCase()] || "";
}

function run(program, args, failure, { stdin = "ignore", stdout = "ignore", input: data, accept = [0] } = {}) {
  const result = spawnSync(program, args, {
    // Do not forward the action's credential inputs to child processes.
    env: { PATH: process.env.PATH, HOME: process.env.HOME, LANG: "C.UTF-8" },
    stdio: [data ? "pipe" : stdin, stdout, "ignore"],
    input: data,
    maxBuffer: 1024 * 1024,
  });
  if (!accept.includes(result.status)) {
    throw new PublicFailure(typeof failure === "function" ? failure(result.status) : failure);
  }
  return result;
}

async function encryptedInput(oid) {
  if (typeof oid !== "string" || !/^[a-f0-9]{40}$/.test(oid)) throw new PublicFailure("Expected a Git blob SHA.");
  const response = await fetch(`https://api.github.com/repos/${repo}/git/blobs/${oid}`, {
    headers: { Accept: "application/vnd.github.raw+json", Authorization: `Bearer ${input("github-token")}` },
    redirect: "error",
    signal: AbortSignal.timeout(30_000),
  });
  if (!response.ok || !response.body) throw new PublicFailure("Encrypted input blob unavailable.");
  const parts = [];
  let size = 0;
  for await (const bytes of response.body) {
    size += bytes.length;
    if (size > INPUT_LIMIT) throw new PublicFailure("Encrypted input exceeds the limit.");
    parts.push(bytes);
  }
  const data = Buffer.concat(parts, size);
  const actual = createHash("sha1").update(`blob ${size}\0`).update(data).digest("hex");
  if (actual !== oid || !data.subarray(0, 22).toString().startsWith("age-encryption.org/v1\n")) {
    throw new PublicFailure("Input must be an age-encrypted Git blob.");
  }
  return data;
}

const remote = (app, runtime) => `set -eu
umask 077
cd '${app}' || exit 70
test "\$(git rev-parse ${runtimeObjects("HEAD").join(" ")})" = '${runtime}' || exit 70
git diff --quiet HEAD -- ${HOST_PATHS.join(" ")} || exit 70
command -v timeout >/dev/null && command -v flock >/dev/null || exit 70
staging=\${HOME:?}/.owner-photo-transfer
test ! -L "\$staging" && mkdir -p "\$staging" && chmod 700 "\$staging" || exit 71
{ exec 9>&8; } 8>"\$staging/lock" || exit 71
flock -x -w 30 9 || exit 71
stage=\$staging/request
rm -rf -- "\$stage" || exit 71
trap 'exit 70' EXIT
. ./scripts/find-python.sh
trap - EXIT
mkdir "\$stage" || exit 71
trap 'rm -rf -- "\$stage"' EXIT
tar -xf - -C "\$stage" || exit 72
TMPDIR="\$stage" PYTHONPATH="\$PWD\${PYTHONPATH:+:\$PYTHONPATH}" "\$PYTHON" "\$stage/queue-owner-photo-reel.py" --archive --artifact "\$stage/input.zip"`;

async function main() {
  if (process.env.GITHUB_REPOSITORY !== repo || process.env.GITHUB_REF !== "refs/heads/main") {
    throw new PublicFailure("The trusted main branch is required.");
  }
  const event = JSON.parse(readFileSync(process.env.GITHUB_EVENT_PATH, "utf8"));
  const scratch = mkdtempSync(join(process.env.RUNNER_TEMP, "owner-photo-reel-"));
  try {
    const identity = join(scratch, "identity");
    const secretKey = input("ssh-key");
    if (!secretKey) throw new PublicFailure("cPanel SSH identity is not configured.");
    writeFileSync(identity, secretKey.trimEnd() + "\n", { mode: 0o600 });
    if (event.action === "owner-photo-reel-key") {
      const failure = "The cPanel key must be an age-compatible, usable Ed25519 or RSA identity.";
      const publicKey = run("ssh-keygen", ["-y", "-f", identity], failure, { stdout: "pipe" })
        .stdout.toString().trim().split(/\s+/).slice(0, 2).join(" ");
      if (!/^ssh-(ed25519|rsa) [A-Za-z0-9+/=]+$/.test(publicKey)) throw new PublicFailure(failure);
      const probe = Buffer.from("owner-photo-reel");
      const encrypted = run("age", ["-r", publicKey], failure, { input: probe, stdout: "pipe" }).stdout;
      const decrypted = run("age", ["-d", "-i", identity], failure, { input: encrypted, stdout: "pipe" }).stdout;
      if (!probe.equals(decrypted)) throw new PublicFailure(failure);
      writeFileSync(join(process.env.RUNNER_TEMP, "owner-photo-reel-input.pub"), publicKey + "\n");
      return;
    }
    if (event.action !== "owner-photo-reel-queue") throw new PublicFailure("Unsupported dispatch event.");
    const revision = process.env.GITHUB_SHA || "";
    if (!/^[a-f0-9]{40}$/.test(revision)) throw new PublicFailure("Expected a trusted workflow revision.");
    const [host, user, port, knownHosts, app] = [
      input("ssh-host"), input("ssh-user"), input("ssh-port") || "22", input("ssh-known-hosts"), input("app-path"),
    ];
    if (!/^[A-Za-z0-9][A-Za-z0-9.-]*$/.test(host) || !/^[A-Za-z0-9_][A-Za-z0-9_-]*$/.test(user)
        || !/^\d{1,5}$/.test(port) || Number(port) < 1 || Number(port) > 65535 || !knownHosts
        || !/^\/[A-Za-z0-9_./-]+$/.test(app)) throw new PublicFailure("Invalid cPanel connection settings.");
    const knownHostsFile = join(scratch, "known_hosts");
    writeFileSync(knownHostsFile, knownHosts.trimEnd() + "\n", { mode: 0o600 });
    const sealed = await encryptedInput(event.client_payload?.input_blob);
    const runtime = run("git", ["rev-parse", ...runtimeObjects(revision)],
      "Could not identify the trusted workflow's host modules.", { stdout: "pipe" }).stdout.toString().trim();
    const objects = runtime.split("\n");
    if (objects.length !== HOST_PATHS.length || objects.some((oid) => !/^[a-f0-9]{40}$/.test(oid))) {
      throw new PublicFailure("Could not identify the trusted workflow's host modules.");
    }
    const zip = join(scratch, "input.zip");
    run("age", ["-d", "-i", identity, "-o", zip], "Input decryption failed. Refresh the public recipient.", { input: sealed });
    const transfer = join(scratch, "request.tar");
    run("tar", ["-cf", transfer, "-C", process.cwd() + "/scripts", "queue-owner-photo-reel.py", "-C", scratch, "input.zip"],
      "Could not prepare the private transfer.");
    const result = join(scratch, "result.tar.gz");
    const requestFd = openSync(transfer, "r");
    const resultFd = openSync(result, "wx", 0o600);
    let reviewFailed;
    try {
      const outcome = run("ssh", ["-i", identity, "-o", `UserKnownHostsFile=${knownHostsFile}`, "-o", "GlobalKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=20",
        "-p", port, `${user}@${host}`, remote(app, runtime)],
      (status) => `${SSH_FAILURES.get(status) || SSH_FAILURE} No preview artifact was produced; check the queue before retrying.`,
      { stdin: requestFd, stdout: resultFd, accept: [0, REVIEW_RECEIPT] });
      reviewFailed = outcome.status === REVIEW_RECEIPT;
      if (reviewFailed && fstatSync(resultFd).size === 0) {
        throw new PublicFailure(SSH_FAILURES.get(82));
      }
    } finally {
      closeSync(requestFd);
      closeSync(resultFd);
    }
    run("age", ["-r", OUTPUT_RECIPIENT, "-o", join(process.env.RUNNER_TEMP, "owner-photo-reel.tar.gz.age"), result],
      "Draft ran, but preview encryption failed. Check the queue before retrying.");
    appendFileSync(process.env.GITHUB_OUTPUT, "artifact-ready=true\n");
    if (reviewFailed) throw new PublicFailure(SSH_FAILURES.get(82));
  } finally {
    rmSync(scratch, { recursive: true, force: true });
  }
}

main().catch((error) => {
  // Do not print provider responses, payloads, or child-process output to the public run.
  console.error(error instanceof PublicFailure ? error.message : "Private owner-photo Reel transfer failed.");
  process.exitCode = 1;
});
