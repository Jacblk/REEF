import { useState } from "react";
import { assignmentMatches } from "../../../electron/operationLedger";
import { Button, Modal } from "../../components/ui/Primitives";
import { translateReason } from "../../i18n/translations";
import { useApp } from "../../state/AppContext";
import { CodexStatus, codexProblem } from "../settings/CodexStatus";
import { cliSetup } from "../settings/useProviderCatalog";
import { codexCheck, generateOperationId, type MemberSummary, type ConnectionAssignment, type AccountBinding, type AccountRegistration } from "../../types/reef";

interface AssignmentResult {
  binding: AccountBinding;
  generation: number;
}

export function MemberConnection({ member }: { member: MemberSummary }) {
  const { t, lang, snapshot, request, connection, refreshSnapshot, pushToast, setSettingsSection,
    setRoute, uncertainOps, recordUncertainOp, clearUncertainOp, trackRequest, noteLookup } = useApp();
  const zh = lang === "zh";
  const [form, setForm] = useState<ConnectionAssignment | null>(null);
  const [busy, setBusy] = useState(false);
  const [checking, setChecking] = useState(false);
  const [checkFailure, setCheckFailure] = useState<{ id: string; reason: string } | null>(null);
  const [error, setError] = useState("");
  if (!snapshot) return null;

  const { member_id, brain_generation } = member;
  const binding = snapshot.account_bindings.find((b) => b.member_id === member_id);
  const bound = snapshot.accounts.find((a) => a.account_id === binding?.account_id);
  const pending = uncertainOps.find((op) => op.profileId === connection.profileId && op.kind === "assignment"
    && op.targetId === member_id && op.phase !== "submitting" && op.phase !== "settled");
  const operation = pending?.operationId ?? binding?.pending_operation_id;
  const original = pending ? pending.assignment : binding?.pending_assignment;
  const routes = snapshot.connections;
  const route = routes.find((c) => c.connection_id === form?.connection_id);
  const oauth = route?.auth_method === "oauth";
  const accounts = snapshot.accounts.filter((a) => a.state === "verified" && a.provider === route?.provider);
  const selected = accounts.find((a) => a.account_id === form?.account_id);
  const codex = oauth && route.provider === "OpenAI";
  const problem = codex && selected ? (checkFailure?.id === selected.account_id
    ? checkFailure.reason : codexProblem(selected, route)) : null;
  const label = (account: AccountRegistration) => snapshot.accounts.some((other) =>
    other.account_id !== account.account_id && other.alias === account.alias)
    ? account.alias + " · #" + account.account_id.slice(-8) : account.alias;
  const title = zh ? "切换模型" : "Change model";
  const active = member.active_operation_id || !["idle", "unbound", "bound", "ready", "completed", "failed", "cancelled"]
    .includes(member.brain_state);
  const unavailable = !binding || brain_generation === null || !connection.connected ||
    member.identity_state !== "registered" || member.lifecycle.admissions_closed || binding.state === "pending";
  const stale = form && (form.expected_version !== binding?.version || form.expected_generation !== brain_generation);
  const unchanged = brain_generation !== 0 && route?.connection_id === member.connection_id &&
    (form?.account_id || null) === binding?.account_id;
  const adapterMissing = route?.credential_state === "adapter_unavailable";
  const missing = adapterMissing || checking || !!problem || (oauth ? !selected : !route?.ready);
  const canApply = form && route && !missing && !stale && !unchanged && !active && !unavailable && !operation;
  const open = () => {
    if (unavailable || active) return;
    setError("");
    setForm({ connection_id: member.connection_id || "", account_id: binding.account_id ?? undefined,
      expected_generation: brain_generation, expected_version: binding.version });
  };

  const recheck = async () => {
    if (!selected || checking) return;
    setChecking(true);
    setError("");
    try {
      const id = selected.account_id;
      const reply = await request("subscription_check", { account_id: id });
      const check = reply.status === "known" ? codexCheck(reply.result, id) : undefined;
      // A lost or negative recheck outweighs a previous positive snapshot.
      setCheckFailure(check?.eligible ? null : { id, reason: check?.reason || reply.reason || "codex_cli_check_failed" });
      await refreshSnapshot();
    } catch {
      setCheckFailure({ id: selected.account_id, reason: "codex_cli_check_failed" });
    } finally {
      setChecking(false);
    }
  };

  const submit = async (selection: ConnectionAssignment, operationId: string) => {
    if (busy) return;
    setBusy(true);
    setError("");
    const unresolved = () => {
      recordUncertainOp({ kind: "assignment", operationId, profileId: connection.profileId,
        targetId: member_id, assignment: selection });
      setForm(null);
      pushToast("warning", translateReason("service_reply_unknown", lang));
    };
    try {
      const payload = { member_id, ...selection, operation_id: operationId };
      if (operation) {
        const receipt = await request("lookup", { operation_id: operationId }, "priority");
        const row = receipt.result;
        if (pending && noteLookup(operationId, receipt)) return;
        const saved = binding?.pending_assignment;
        // Only the service can prove a durable, unfinished binding intent.
        if (receipt.status !== "known" || row?.operation_id !== operationId || row.member_id !== member_id ||
            row.action !== "connection_assign" || !["accepted", "unknown"].includes(String(row.state)) ||
            binding?.state !== "pending" || binding.pending_operation_id !== operationId || !saved ||
            saved.connection_id !== selection.connection_id || saved.account_id !== selection.account_id ||
            saved.expected_generation !== selection.expected_generation || saved.expected_version !== selection.expected_version) {
          pushToast("warning", translateReason("service_reply_unknown", lang));
          return;
        }
      }
      const send = () => request<AssignmentResult>("connection_assign", payload);
      const reply = operation && pending ? await send() : await trackRequest<AssignmentResult>(
        { kind: "assignment", action: "connection_assign", profileId: connection.profileId,
          targetId: member_id, assignment: selection }, payload, send);
      if (reply.status === "rejected") {
        const message = translateReason(reply.reason, lang);
        if (operation) pushToast("warning", message);
        else setError(message);
        clearUncertainOp(operationId);
      } else if (reply.status !== "known" || !assignmentMatches(member_id, selection, reply.result)) {
        unresolved();
      } else {
        clearUncertainOp(operationId);
        setForm(null);
        pushToast("success", zh ? "已更新成员的模型连接。" : "Member connection updated.");
      }
    } catch {
      unresolved();
    } finally {
      setBusy(false);
      void refreshSnapshot();
    }
  };

  const manage = (page: "providers" | "accounts") => {
    setSettingsSection(page);
    setRoute("settings");
  };

  return (
    <div className="space-y-2">
      <div className="break-all text-xs text-[var(--text-muted)]">{member.connection_id}</div>
      {bound && <div className="text-xs break-words">{label(bound)}</div>}
      {bound?.provider === "OpenAI" && bound.account_ref?.startsWith("openai:") &&
        <p className="reef-error">{translateReason("codex_relink_required", lang)}</p>}
      {operation ? (
        <>
          <p className="text-xs break-all text-amber-700 dark:text-amber-300">
            {zh ? "正在核实原操作 " : "Unconfirmed operation "}{operation}
          </p>
          {original && <Button size="sm" loading={busy} onClick={() => void submit(original, operation)}>
            {zh ? "核实原操作" : "Check original change"}
          </Button>}
        </>
      ) : (
        <>
          <Button size="sm" onClick={open} disabled={Boolean(active || unavailable)}>{title}</Button>
          {(active || unavailable) && <p className="text-xs leading-relaxed text-[var(--text-muted)]">
            {active ? (zh ? "当前活动结束并确认后可切换。" : "Available after the current activity settles.")
              : (zh ? "请确认 Core 版本和成员状态。" : "Check the Core version and member status.")}
          </p>}
        </>
      )}
      <Modal open={!!form} title={title + " · " + member.name} onClose={() => { if (!busy) setForm(null); }}>
        {form && <div className="space-y-4">
          <label className="reef-label">{t.members.modelConnection}
            <select className="reef-field" value={form.connection_id} disabled={busy || checking} onChange={(e) => {
              setError("");
              setForm({ ...form, connection_id: e.target.value, account_id: undefined });
            }}>
              <option value="">{zh ? "选择模型连接" : "Select a connection"}</option>
              {routes.map((c) => <option key={c.connection_id} value={c.connection_id}>{c.connection_id} · {c.model}</option>)}
            </select>
          </label>
          {oauth && <label className="reef-label">{zh ? "已验证的账号" : "Verified account"}
            <select className="reef-field" value={form.account_id ?? ""} disabled={busy || checking}
              onChange={(e) => { setError(""); setForm({ ...form, account_id: e.target.value }); }}>
              <option value="">{zh ? "选择订阅账号" : "Select an account"}</option>
              {accounts.map((a) => <option key={a.account_id} value={a.account_id}>{label(a)}</option>)}
            </select>
          </label>}
          {codex && !adapterMissing && (selected ? <>
            <CodexStatus account={selected} route={route} issue={problem} />
            {problem !== "codex_relink_required" && problem !== "codex_cli_login_required" &&
              problem !== "codex_core_update_required" &&
              <Button size="sm" disabled={busy} loading={checking} onClick={() => void recheck()}>
                {zh ? "检查订阅" : "Check subscription"}
              </Button>}
          </> : <p className="text-xs text-[var(--text-secondary)]">
            {accounts.length ? (zh ? "请选择账号以检查此模型能否调用。" : "Select an account to check this model.") :
              (zh ? "请先在授权中心关联 Core 主机的 Codex CLI。" : "Link Codex CLI on the Core host in Authorization center first.")}
          </p>)}
          {route && !codex && <p className="text-xs leading-relaxed text-[var(--text-secondary)]">
            {oauth ? (zh ? "后续活动将使用所选订阅账号，费用以供应商规定为准。" : "Future activities use this account. Provider charges may apply.")
              : route.auth_method === "api_credentials"
                ? (zh ? "后续活动将使用此连接的 API 密钥，可能产生费用。" : "Future activities use this connection’s API key and may incur charges.")
                : (zh ? "后续活动将通过 Core 主机访问这个本地服务。" : "Future activities use this local service on the Core host.")}
            {!oauth && bound && " " + (zh ? "将解除此成员与原订阅账号的绑定。" : "This member will be unlinked from its subscription account.")}
          </p>}
          <div className="flex flex-wrap gap-2">
            <Button size="sm" disabled={busy} onClick={() => manage("providers")}>{t.settings.navProviders}</Button>
            {route && route.auth_method !== "none" && <Button size="sm" disabled={busy} onClick={() => manage("accounts")}>
              {t.settings.navAccounts}
            </Button>}
          </div>
          {adapterMissing && <p className="reef-error">{route.provider === "GitHub-Copilot"
            ? translateReason("copilot_adapter_unavailable", lang) : cliSetup(route.provider, zh)}</p>}
          {route && !oauth && !route.ready && <p className="reef-error">{zh ? "请先在授权中心添加密钥。" : "Add a key in Authorization center first."}</p>}
          {(stale || error) && <p role="alert" className="reef-error">{stale
            ? (zh ? "成员配置已变化，请关闭后重新选择。" : "Member settings changed. Close and reopen to choose again.") : error}</p>}
          <div className="flex justify-end gap-2">
            <Button onClick={() => setForm(null)} disabled={busy}>{t.app.cancel}</Button>
            <Button variant="primary" disabled={!canApply} loading={busy} onClick={() => {
              if (!canApply) return;
              const { account_id, ...base } = form;
              void submit(oauth ? { ...base, account_id } : base, generateOperationId());
            }}>{zh ? "应用到成员" : "Apply to member"}</Button>
          </div>
        </div>}
      </Modal>
    </div>
  );
}
