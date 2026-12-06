const assert = require("node:assert/strict");
const { execFileSync, spawnSync: runLocal } = require("node:child_process");
const { createHash } = require("node:crypto");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { test } = require("node:test");
const { runInNewContext } = require("node:vm");

const action = fs.readFileSync(path.join(__dirname, "../.github/actions/owner-photo-reel/transfer.cjs"), "utf8");
const encrypted = Buffer.from("age-encryption.org/v1\nsynthetic-ciphertext");
const childOutput = "private host output";
const queue = "owner-photo-reel-queue";

function blobId(bytes) {
  return createHash("sha1").update(`blob ${bytes.length}\0`).update(bytes).digest("hex");
}

async function execute(t, event, { blob = encrypted, oid = blobId(blob), sshStatus = 0, app, fetchError,
  sshOutput = childOutput, failOutputEncryption = false,
  revision = "1".repeat(40), runtime = () => Array(4).fill("2".repeat(40)).join("\n") } = {}) {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), "owner-photo-test-"));
  t.after(() => fs.rmSync(temp, { recursive: true, force: true }));
  const eventPath = path.join(temp, "event.json");
  const outputPath = path.join(temp, "outputs");
  fs.writeFileSync(eventPath, JSON.stringify({ action: event, client_payload: { input_blob: oid } }));
  const proc = {
    env: {
      GITHUB_REPOSITORY: "squalliram/personal-ai",
      GITHUB_REF: "refs/heads/main",
      GITHUB_SHA: revision,
      GITHUB_EVENT_PATH: eventPath,
      GITHUB_OUTPUT: outputPath,
      RUNNER_TEMP: temp,
      "INPUT_SSH-KEY": "synthetic private identity",
      "INPUT_SSH-HOST": "test.invalid",
      "INPUT_SSH-USER": "fixture",
      "INPUT_SSH-PORT": "2222",
      "INPUT_SSH-KNOWN-HOSTS": "pinned host fixture",
      "INPUT_APP-PATH": app || "/srv/application",
      "INPUT_GITHUB-TOKEN": "test-token",
    },
    cwd: () => temp,
  };
  const calls = [];
  const errors = [];
  const fetches = [];
  let probe;
  function spawnSync(program, args, options) {
    calls.push({ program, args, options });
    if (program === "git") return { status: 0, stdout: Buffer.from(runtime(args)) };
    if (program === "ssh-keygen") {
      assert.equal(fs.statSync(args[2]).mode & 0o777, 0o600);
      return { status: 0, stdout: Buffer.from("ssh-ed25519 dGVzdA== test-comment\n") };
    }
    if (program === "age" && !args.includes("-o")) {
      if (args[0] === "-r") probe = options.input;
      return { status: 0, stdout: args[0] === "-r" ? encrypted : probe };
    }
    if (program === "age" || program === "tar") {
      if (program === "age" && args[0] === "-r" && args.at(-1).endsWith("result.tar.gz")) {
        if (sshStatus === 87) assert.equal(fs.readFileSync(args.at(-1), "utf8"), sshOutput);
        if (failOutputEncryption) return { status: 1 };
      }
      fs.writeFileSync(args[args.indexOf(program === "age" ? "-o" : "-cf") + 1], encrypted);
      return { status: 0 };
    }
    assert.equal(program, "ssh");
    if (sshStatus) {
      fs.writeSync(options.stdio[1], sshOutput);
      return { status: sshStatus, stdout: Buffer.from(childOutput), stderr: Buffer.from(childOutput) };
    }
    return { status: 0 };
  }
  await runInNewContext(action, {
    require: (name) => name === "node:child_process" ? { spawnSync } : require(name),
    process: proc,
    fetch: async (url, options) => {
      fetches.push({ url, options });
      if (fetchError) throw fetchError;
      return { ok: true, body: [blob] };
    },
    Buffer,
    AbortSignal,
    Error,
    console: { error: (message) => errors.push(message) },
  });
  assert.deepEqual(fs.readdirSync(temp).filter((name) => name.startsWith("owner-photo-reel-")
    && fs.statSync(path.join(temp, name)).isDirectory()), []);
  const outputs = fs.existsSync(outputPath) ? fs.readFileSync(outputPath, "utf8") : "";
  return { calls, errors, exitCode: proc.exitCode, fetches, outputs, temp, oid };
}

test("key probe publishes only the public recipient after a round trip", async (t) => {
  const run = await execute(t, "owner-photo-reel-key");
  assert.deepEqual(run.errors, []);
  assert.deepEqual(run.fetches, []);
  assert.deepEqual(run.calls.map(({ program }) => program), ["ssh-keygen", "age", "age"]);
  assert.equal(fs.readFileSync(path.join(run.temp, "owner-photo-reel-input.pub"), "utf8"), "ssh-ed25519 dGVzdA==\n");
});

test("queue validates the blob SHA and age envelope before SSH", async (t) => {
  const invalid = await execute(t, queue, { oid: "not-a-sha" });
  assert.equal(invalid.exitCode, 1);
  assert.deepEqual(invalid.fetches, []);
  assert.deepEqual(invalid.calls, []);
  for (const args of [{ oid: "0".repeat(40) }, { blob: Buffer.from("not encrypted") }]) {
    const run = await execute(t, queue, args);
    assert.equal(run.exitCode, 1);
    assert.deepEqual(run.calls, []);
    assert.deepEqual(run.errors, ["Input must be an age-encrypted Git blob."]);
  }
});

test("queue pins SSH identity and host verification and writes only encrypted output", async (t) => {
  const run = await execute(t, queue);
  assert.deepEqual(run.errors, []);
  assert.equal(run.fetches[0].url, `https://api.github.com/repos/squalliram/personal-ai/git/blobs/${run.oid}`);
  assert.equal(run.fetches[0].options.redirect, "error");
  const ssh = run.calls.find(({ program }) => program === "ssh");
  for (const flag of ["StrictHostKeyChecking=yes", "GlobalKnownHostsFile=/dev/null", "IdentitiesOnly=yes",
    "BatchMode=yes", "fixture@test.invalid", "2222"]) {
    assert.ok(ssh.args.includes(flag), flag);
  }
  assert.ok(ssh.args.some((arg) => arg.startsWith("UserKnownHostsFile=")));
  assert.match(ssh.args.at(-1), /queue-owner-photo-reel\.py" --archive --artifact/);
  assert.equal(ssh.options.env["INPUT_SSH-KEY"], undefined);
  assert.equal(ssh.options.env["INPUT_GITHUB-TOKEN"], undefined);
  assert.deepEqual(fs.readFileSync(path.join(run.temp, "owner-photo-reel.tar.gz.age")), encrypted);
  assert.equal(run.outputs, "artifact-ready=true\n");
});

test("failed SSH does not log or upload child-process output", async (t) => {
  const run = await execute(t, queue, { sshStatus: 1 });
  assert.equal(run.exitCode, 1);
  assert.deepEqual(run.errors, [
    "cPanel transfer or draft preparation failed. No preview artifact was produced; check the queue before retrying.",
  ]);
  assert.equal(run.calls.find(({ program }) => program === "ssh").options.stdio[2], "ignore");
  assert.equal(fs.existsSync(path.join(run.temp, "owner-photo-reel.tar.gz.age")), false);
});

test("classifies known SSH failures without logging child output", async (t) => {
  const run = await execute(t, queue, { sshStatus: 81 });
  assert.equal(run.exitCode, 1);
  assert.deepEqual(run.errors, [
    "No licensed library track with a usable file was available. No preview artifact was produced; check the queue before retrying.",
  ]);
  assert.equal(run.calls.find(({ program }) => program === "ssh").options.stdio[2], "ignore");
  assert.equal(fs.existsSync(path.join(run.temp, "owner-photo-reel.tar.gz.age")), false);
});

test("review failure still marks the encrypted receipt ready for upload", async (t) => {
  const run = await execute(t, queue, { sshStatus: 87 });
  assert.equal(run.exitCode, 1);
  assert.deepEqual(run.errors, ["The text or visual review did not pass."]);
  assert.equal(run.calls.find(({ program }) => program === "ssh").options.stdio[2], "ignore");
  assert.equal(run.outputs, "artifact-ready=true\n");
  assert.deepEqual(fs.readFileSync(path.join(run.temp, "owner-photo-reel.tar.gz.age")), encrypted);
});

test("missing or unencrypted review receipts are never marked ready", async (t) => {
  for (const fault of [{ sshStatus: 82 }, { sshStatus: 87, sshOutput: "" },
    { sshStatus: 87, failOutputEncryption: true }]) {
    const run = await execute(t, queue, fault);
    assert.equal(run.exitCode, 1);
    assert.ok(run.errors.every((error) => !error.includes(childOutput)));
    assert.equal(run.outputs, "");
    assert.equal(fs.existsSync(path.join(run.temp, "owner-photo-reel.tar.gz.age")), false);
  }
});

test("unexpected runner errors cannot provide a public message", async (t) => {
  const run = await execute(t, queue, { fetchError: new Error(childOutput) });
  assert.equal(run.exitCode, 1);
  assert.deepEqual(run.errors, ["Private owner-photo Reel transfer failed."]);
  assert.equal(fs.existsSync(path.join(run.temp, "owner-photo-reel.tar.gz.age")), false);
});

test("remote command reaps abandoned plaintext while holding a staging lock", async (t) => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "owner-photo-home-"));
  t.after(() => fs.rmSync(home, { recursive: true, force: true }));
  const app = path.join(home, "app");
  const root = path.join(home, ".owner-photo-transfer");
  const stage = path.join(root, "request");
  fs.mkdirSync(stage, { recursive: true });
  fs.writeFileSync(path.join(stage, "stale.zip"), "abandoned input");
  fs.mkdirSync(path.join(app, "scripts"), { recursive: true });
  fs.writeFileSync(path.join(app, "scripts/find-python.sh"),
    'if [ "${FAIL_PYTHON_SETUP:-}" = "1" ]; then exit 1; fi\nPYTHON=/bin/sh\n');
  fs.writeFileSync(path.join(app, "queue-owner-photo-reel.py"), [
    "set -eu",
    'test ! -e "$TMPDIR/stale.zip"',
    'test -f "$TMPDIR/input.zip"',
    'if flock -nx "$TMPDIR/../lock" true; then exit 1; fi',
  ].join("\n"));
  fs.writeFileSync(path.join(app, "input.zip"), "synthetic input");
  for (const module of ["instagram_agent", "octopus_energy", "notifications"]) {
    fs.mkdirSync(path.join(app, module));
    fs.writeFileSync(path.join(app, module, "__init__.py"), "");
  }

  const archive = execFileSync("tar", ["-cf", "-", "-C", app, "queue-owner-photo-reel.py", "input.zip"]);
  execFileSync("git", ["init", "--quiet", app]);
  const git = (...args) => execFileSync("git", ["-C", app, ...args], {
    encoding: "utf8",
    env: { ...process.env, GIT_AUTHOR_NAME: "Fixture", GIT_AUTHOR_EMAIL: "fixture@example.invalid",
      GIT_COMMITTER_NAME: "Fixture", GIT_COMMITTER_EMAIL: "fixture@example.invalid" },
  });
  git("add", "--", "scripts/find-python.sh", "queue-owner-photo-reel.py", "input.zip",
    "instagram_agent", "octopus_energy", "notifications");
  git("commit", "--quiet", "-m", "Host code");
  const deployed = git("rev-parse", "HEAD").trim();
  fs.writeFileSync(path.join(app, "findings.md"), "docs only");
  git("add", "--", "findings.md");
  git("commit", "--quiet", "-m", "Findings log");
  const revision = git("rev-parse", "HEAD").trim();
  git("switch", "--quiet", "--detach", deployed);
  assert.notEqual(revision, deployed);
  const status = () => git("status", "--porcelain", "--untracked-files=all");
  const before = status();
  const shell = { env: { ...process.env, HOME: home }, timeout: 5000 };
  const outdatedRun = await execute(t, queue, { app });
  const outdatedRemote = outdatedRun.calls.find(({ program }) => program === "ssh").args.at(-1);
  const outdated = runLocal("/bin/sh", ["-c", outdatedRemote], { ...shell, input: archive });
  assert.equal(outdated.error, undefined);
  assert.equal(outdated.status, 70);
  assert.equal(fs.readFileSync(path.join(stage, "stale.zip"), "utf8"), "abandoned input");

  const run = await execute(t, queue, { app, revision, runtime: (args) => git(...args) });
  const remote = run.calls.find(({ program }) => program === "ssh").args.at(-1);
  fs.mkdirSync(path.join(root, "lock"));
  const unavailable = runLocal("/bin/sh", ["-c", remote], { ...shell, input: archive });
  assert.equal(unavailable.error, undefined);
  assert.equal(unavailable.status, 71);
  fs.rmdirSync(path.join(root, "lock"));
  const noPython = runLocal("/bin/sh", ["-c", remote], {
    ...shell, env: { ...shell.env, FAIL_PYTHON_SETUP: "1" }, input: archive,
  });
  assert.equal(noPython.error, undefined);
  assert.equal(noPython.status, 70);
  assert.deepEqual(fs.readdirSync(root), ["lock"]);

  fs.mkdirSync(stage);
  fs.writeFileSync(path.join(stage, "stale.zip"), "abandoned input");
  execFileSync("/bin/sh", ["-c", remote], { ...shell, input: archive });
  assert.deepEqual(fs.readdirSync(root), ["lock"]);
  assert.equal(status(), before);

  const failed = runLocal("/bin/sh", ["-c", remote], { ...shell, input: "invalid tar" });
  assert.equal(failed.error, undefined);
  assert.equal(failed.status, 72);
  assert.deepEqual(fs.readdirSync(root), ["lock"]);
  assert.equal(status(), before);
});
