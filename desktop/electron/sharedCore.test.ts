// @vitest-environment node
import { spawn } from "node:child_process";
import { generateKeyPairSync, randomBytes } from "node:crypto";
import { once } from "node:events";
import { createInterface } from "node:readline";
import { Server } from "ssh2";
import { expect, it } from "vitest";
import { BridgeManager } from "./bridge";
import { passwordTransport } from "./passwordSsh";
import { normalizeSnapshot, type Human } from "../src/types/reef";

const operation = () => randomBytes(16).toString("hex");

// Real SSH framing, bridge dispatch, temporary Core and host-side account
// state machine. The only simulated boundary is the OS user table and UIDs.
it.runIf(process.platform === "linux")("shares Core between independent SSH clients through the account lifecycle", async () => {
  const ownerSecret = operation();
  const host = spawn("python3", ["-I", "-B", "-u", "tests/tools/_desktop_ssh_fixture.py"], { cwd: ".." });
  const done = once(host, "close");
  let diagnostics = "";
  host.stderr.on("data", chunk => { diagnostics += String(chunk); });
  host.stdin.write(JSON.stringify({ owner: ownerSecret }) + "\n");
  const responses: ((line: string) => void)[] = [];
  const send = (request: object, receive: (line: string) => void) => {
    responses.push(receive);
    host.stdin.write(JSON.stringify(request) + "\n");
  };
  createInterface({ input: host.stdout }).on("line", line => responses.shift()?.(line));
  const { privateKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
  const server = new Server({ hostKeys: [privateKey.export({ type: "pkcs1", format: "pem" })] }, connection => {
    const session = operation();
    connection.on("error", () => {});
    connection.on("authentication", context => {
      if (context.method !== "password") return context.reject(["password"]);
      send({ session, login: context.username, password: context.password },
        line => line === "true" ? context.accept() : context.reject(["password"]));
    });
    connection.on("session", accept => {
      accept().on("exec", (open, deny, info) => {
        if (info.command !== "/usr/local/bin/reef-ssh") return deny();
        const channel = open();
        createInterface({ input: channel }).on("line", line => {
          send({ session, frame: JSON.parse(line) }, reply => channel.write(reply + "\n"));
        });
      });
    });
  });
  await new Promise<void>(ready => server.listen(0, "127.0.0.1", ready));
  const sshPort = (server.address() as { port: number }).port;
  const clients: BridgeManager[] = [];
  function client(name: string) {
    const bridge = new BridgeManager("", undefined, passwordTransport(async () => true));
    clients.push(bridge);
    const profile = { id: name, name, mode: "ssh" as const, sshAuth: "password" as const, coreRoot: "",
      sshHost: "127.0.0.1", sshUser: name, sshPort };
    const login = (password: string, newPassword?: string) => bridge.connect(profile, undefined, { password, newPassword });
    const request = bridge.request.bind(bridge);
    const known = async (action: string, args = {}) => {
      const reply = await request(action, args);
      expect(reply.status, action + " " + reply.reason).toBe("known");
      return reply.result!;
    };
    const change = (action: string, args: object) => known(action, { operation_id: operation(), ...args });
    const snapshot = async () => normalizeSnapshot(await known("snapshot_bundle"))!;
    return { login, request, known, change, snapshot };
  }
  try {
    const owner = client("owner");
    expect((await owner.login(ownerSecret)).connected, diagnostics).toBe(true);
    expect((await owner.snapshot()).current_human?.role).toBe("admin");
    async function enroll(login_name: string) {
      const created = await owner.change("human_provision", { login_name, display_name: login_name });
      const user = client(login_name);
      const password = String(created.initial_password);
      expect((await user.login(password)).detail).toBe("password_change_required");
      const ownPassword = operation();
      expect((await user.login(password, ownPassword)).connected).toBe(true);
      const human = created.human as Human;
      expect((await user.snapshot()).current_human?.human_id).toBe(human.human_id);
      expect((await user.known("humans")).humans).toHaveLength(1);
      return { ...user, human_id: human.human_id, ownPassword };
    }
    const alice = await enroll("alice");
    const bob = await enroll("bob");
    const target = { human_id: alice.human_id };
    expect((await bob.request("human_suspend", { ...target, operation_id: operation() })).reason).toBe("admin_required");
    await alice.known("connection_register", { connection_id: "personal", provider: "DeepSeek", model: "deepseek-chat" });
    expect((await alice.snapshot()).connections).toHaveLength(1);
    expect((await bob.snapshot()).connections).toHaveLength(0);
    const entered = await alice.change("conversation_open", { member_id: bob.human_id });
    const chat = { conversation_id: entered.conversation_id };
    await alice.change("conversation_send", { ...chat, body: "Shared message" });
    const history = { ...chat, before: 0, limit: 32 };
    expect((await bob.known("conversation_history", history)).messages).toContainEqual(expect.objectContaining({ body: "Shared message" }));
    expect((await owner.request("conversation_history", history)).status).toBe("rejected");
    const group = await bob.change("group_create", { title: "Working group" });
    const invite = await bob.change("group_manage", { command: "invite", conversation_id: group.conversation_id, member_id: alice.human_id });
    await alice.change("invitation_respond", { decision: "accept", invitation_id: invite.invitation_id });
    expect((await alice.known("group_read", { conversation_id: group.conversation_id })).members).toHaveLength(2);

    await bob.change("collaboration_publish", { decision: "publish" });
    const proposal = await alice.change("collaboration_invite", {
      member_id: bob.human_id, terms: "Prepare a report", expires_at_ns: (Date.now() + 86400000) * 1e6,
      evidence_until_ns: (Date.now() + 172800000) * 1e6, withdrawal_seconds: 3600,
    });
    const address = { invitation_id: proposal.invitation_id };
    const offer = await bob.known("collaboration_status", address);
    expect(offer.terms).toBe("Prepare a report");
    const acceptance = await bob.change("collaboration_decide", { ...address, decision: "accept", terms_hash: offer.terms_hash });
    expect(acceptance.state).toBe("accepted");
    expect((await bob.known("collaboration_lookup", { operation_id: acceptance.operation_id })).state).toBe("accepted");

    const ownerId = (await owner.snapshot()).current_human!.human_id;
    expect((await alice.known("collaboration_inbox", { view: "commitments" })).invitations)
      .toContainEqual(expect.objectContaining({ ...address, responsible_id: bob.human_id }));
    await bob.change("collaboration_decide", { ...address, decision: "negotiate", terms_hash: offer.terms_hash });
    await owner.change("collaboration_publish", { decision: "publish" });
    const handoff = await alice.change("collaboration_invite", { member_id: bob.human_id,
      change_kind: "handoff", parent_id: offer.invitation_id, parent_terms_hash: offer.terms_hash, successor_id: ownerId,
      terms: "Finish the last section", expires_at_ns: (Date.now() + 86400000) * 1e6,
      evidence_until_ns: (Date.now() + 172800000) * 1e6, withdrawal_seconds: 3600 });
    const sent = await bob.change("collaboration_decide", { invitation_id: handoff.invitation_id,
      decision: "forward", terms_hash: handoff.terms_hash });
    const forwarded = await owner.known("collaboration_status", { invitation_id: sent.replacement_id });
    expect(forwarded).not.toHaveProperty("parent_id");
    expect(forwarded.terms).toBe("Finish the last section");
    await owner.change("collaboration_decide", { invitation_id: sent.replacement_id, decision: "accept",
      terms_hash: forwarded.terms_hash });
    expect((await bob.known("collaboration_status", address)).state).toBe("handed_off");
    expect((await owner.request("collaboration_status", address)).status).toBe("rejected");

    const reset = await owner.change("human_reset_password", target);
    expect((await alice.request("snapshot")).reason).toBe("session_revoked");
    expect((await alice.login(alice.ownPassword)).connected).toBe(false);
    const changed = operation();
    expect((await alice.login(String(reset.initial_password), changed)).connected).toBe(true);
    await owner.change("human_suspend", target);
    expect((await alice.request("snapshot")).reason).toBe("session_revoked");
    expect((await alice.login(changed)).connected).toBe(false);
    await owner.change("human_resume", target);
    expect((await alice.login(changed)).connected).toBe(true);
    const preview = await owner.known("human_remove_preview", target);
    expect(preview.connection_count).toBe(1);
    expect((await owner.change("human_remove", { ...target, confirmation: preview.confirmation })).state).toBe("departed");
    expect((await alice.request("snapshot")).reason).toBe("session_revoked");
    expect((await alice.login(changed)).connected).toBe(false);
    expect((await bob.snapshot()).current_human?.human_id).toBe(bob.human_id);
  } finally {
    for (const client of clients) client.disconnect();
    server.close();
    host.stdin.end();
    const [status] = await done;
    expect(status, diagnostics).toBe(0);
  }
}, 30000);
