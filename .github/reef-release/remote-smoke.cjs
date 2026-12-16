// Exercise the installed app against a throwaway SSH server on loopback.
const { strict: assert } = require("node:assert");
const { generateKeyPairSync, randomBytes, createHash } = require("node:crypto");
const { mkdtempSync, readFileSync } = require("node:fs");
const { tmpdir } = require("node:os");
const { join } = require("node:path");
const { createInterface } = require("node:readline");
const { Server, utils } = require(require.resolve("ssh2", { paths: [process.cwd()] }));
const { _electron } = require(process.env.PLAYWRIGHT_PATH || "playwright");

const initial = randomBytes(20).toString("hex");
const next = randomBytes(20).toString("hex");
const host = generateKeyPairSync("rsa", { modulusLength: 2048 }).privateKey.export({ type: "pkcs1", format: "pem" });
const fingerprint = "SHA256:" + createHash("sha256").update(utils.parseKey(host).getPublicSSH())
  .digest("base64").replace(/=+$/, "");
const human = { human_id: "4".repeat(32), display_name: "Mira", role: "member", state: "active", login_name: "mira" };
let password = initial;
const actions = [];
const server = new Server({ hostKeys: [host] }, connection => {
  connection.on("error", () => {});
  connection.on("authentication", auth => {
    if (auth.method === "password" && auth.username === "mira" && auth.password === password) auth.accept();
    else auth.reject(["password"]);
  });
  connection.on("session", accept => accept().on("exec", (allow, reject, info) => {
    if (info.command !== "/usr/local/bin/reef-ssh") return reject();
    const channel = allow();
    createInterface({ input: channel }).on("line", line => {
      const { id, action, arguments: args } = JSON.parse(line);
      actions.push(action);
      let result;
      if (action === "bridge_ping") {
        result = { bridge_version: 1, password_change_required: password === initial };
      } else if (action === "password_change") {
        assert(args.password === next && password === initial);
        password = next;
        result = {};
      } else {
        assert(password === next);
        result = action === "humans" ? { humans: [human] } :
          { current_human: human, conversations: [], invitations: [], members: [] };
      }
      channel.write(JSON.stringify({ id, reply: { status: "known", reason: null, result } }) + "\n");
    });
  }));
});

async function main() {
  const profile = mkdtempSync(join(tmpdir(), "reef-release-"));
  const app = await _electron.launch({
    executablePath: process.env.REEF_TEST_APP,
    args: ["--disable-gpu", "--lang=en-US", "--user-data-dir=" + profile],
    chromiumSandbox: true,
    timeout: 60000,
  });
  try {
    const arch = await app.evaluate(({ app, dialog }, expected) => {
      if (!app.isPackaged) throw new Error("Packaged app required");
      globalThis.promptCount = 0;
      dialog.showMessageBox = async (_, options) => {
        globalThis.promptCount++;
        return { response: options.detail.endsWith("\n" + expected) ? 1 : 0, checkboxChecked: false };
      };
      return process.arch;
    }, fingerprint);
    console.log("Launched packaged client", process.platform, arch);
    const page = await app.firstWindow();
    page.setDefaultTimeout(20000);
    const errors = [];
    page.on("pageerror", error => errors.push(error.name));
    const field = name => page.getByLabel(name, { exact: true });
    const button = name => page.getByRole("button", { name, exact: true });
    const signIn = async secret => {
      await field("Password").fill(secret);
      await button("Sign in with SSH").click();
    };
    const checkAccount = async () => {
      await button("Settings").click();
      await button("My account").click();
      await button("Leave permanently").waitFor();
      assert.equal(await button("Create account").count(), 0);
      await button("Sign out").click();
      await field("Server address").waitFor();
      assert.equal(await field("Password").inputValue(), "");
    };
    await field("Server address").waitFor();
    assert(await page.evaluate(() => window.reef.remoteOnly && !window.reef.createLocalReef));
    await field("Server address").fill("127.0.0.1");
    await field("Port").fill(String(server.address().port));
    await field("Linux username").fill("mira");
    await signIn(initial);
    await field("New password").fill(next);
    await field("Repeat new password").fill(next);
    await button("Change password and sign in").click();
    await checkAccount();
    assert.deepEqual(actions.slice(0, 4), ["bridge_ping", "bridge_ping", "password_change", "snapshot"]);
    await signIn(initial);
    await page.getByText(/SSH sign-in failed/).waitFor();
    await signIn(next);
    await checkAccount();
    assert.equal(await app.evaluate(() => globalThis.promptCount), 1);
    assert.deepEqual(errors, []);
    const saved = readFileSync(join(profile, "reef-desktop-profiles.json"), "utf8");
    assert(!saved.includes(initial) && !saved.includes(next));
    console.log("Verified fingerprint pin, first password change, account scope, sign-out, old password rejection and reconnect.");
  } finally {
    await app.close();
  }
}

server.listen(0, "127.0.0.1", () => {
  main().catch(error => {
    console.error(error.name, error.message.split("\n")[0], error.stack.split("\n").filter(s => s.includes("remote-smoke.cjs:")));
    process.exitCode = 1;
  }).finally(() => server.close());
});
