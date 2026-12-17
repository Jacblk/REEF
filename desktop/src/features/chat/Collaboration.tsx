import { useCallback, useEffect, useRef, useState } from "react";
import { useApp } from "../../state/AppContext";
import type { ServiceReply } from "../../../electron/shared";
import { formatTimestamp, generateOperationId, validId } from "../../types/reef";
import { translateReason, translateState } from "../../i18n/translations";
import { Button, Card, ConfirmDialog } from "../../components/ui/Primitives";
import { Field, Label, control } from "../../components/ui/Field";
import { OperationReport } from "../../components/ui/OperationReport";
import { ContactField, type Contact } from "./ContactField";

type Offer = {
  invitation_id: string; terms?: string | null; terms_hash: string; state: string;
  inviter_id: string; recipient_id: string; expires_ns: number; evidence_until_ns: number;
  withdrawal_seconds: number; decision_ns?: number;
};
type Mutation = "collaboration_decide" | "collaboration_invite" | "collaboration_publish" | "collaboration_contact";
const localTime = (days: number) => {
  const at = new Date(Date.now() + days * 86400000);
  return new Date(at.getTime() - at.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
};

export function Collaboration({ contacts }: { contacts: Contact[] }) {
  const { lang, t, request, pushToast, snapshot, copyText, connection, uncertainOps, recordUncertainOp, clearUncertainOp, trackRequest } = useApp();
  const zh = lang === "zh";
  const me = snapshot?.current_human?.human_id;
  const [inbox, setInbox] = useState<Offer[]>([]);
  const [cursor, setCursor] = useState("");
  const [offer, setOffer] = useState<Offer>();
  const [id, setId] = useState("");
  const [peer, setPeer] = useState("");
  const [terms, setTerms] = useState("");
  const [expiry, setExpiry] = useState(() => localTime(1));
  const [cutoff, setCutoff] = useState(() => localTime(7));
  const [duration, setDuration] = useState("86400");
  const uncertain = uncertainOps.find(op => op.kind === "collaboration")?.operationId;
  const [entered, setOperationId] = useState("");
  const operationId = uncertain ?? entered;
  const inspection = useRef(0);
  const [response, setResponse] = useState<ServiceReply>();
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState<"accept" | "close">();

  const load = useCallback(async (after = "") => {
    const reply = await request<{ invitations: Offer[]; next_cursor?: string }>("collaboration_inbox", { cursor: after });
    if (!reply.result?.invitations) {
      pushToast("warning", translateReason(reply.reason, lang));
      return;
    }
    const rows = reply.result.invitations.map(row => ({ ...row, terms: null }));
    setInbox(prev => after ? [...prev, ...rows] : rows);
    setCursor(reply.result.next_cursor ?? "");
  }, [request, pushToast, lang]);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    if (!offer?.terms) return;
    const timer = setInterval(() => {
      if (offer.evidence_until_ns <= Date.now() * 1e6) {
        setOffer({ ...offer, terms: null });
        setConfirm(undefined);
      }
    }, 1000);
    return () => clearInterval(timer);
  }, [offer]);
  const inspect = async (key: string) => {
    const revision = ++inspection.current;
    setId(key); setOffer(undefined); setConfirm(undefined);
    const reply = await request<Offer>("collaboration_status", { invitation_id: key });
    if (revision !== inspection.current) return;
    if (reply.status === "known" && reply.result?.invitation_id === key) setOffer(reply.result);
    else pushToast("warning", translateReason(reply.reason, lang));
  };
  const mutate = async (action: Mutation, args: Record<string, unknown>) => {
    if (busy || uncertain) return;
    setBusy(true);
    const operation_id = generateOperationId();
    setOperationId(operation_id);
    try {
      const payload = { operation_id, ...args };
      const reply = await trackRequest({ kind: "collaboration", action, profileId: connection.profileId,
        targetId: String(args.invitation_id || args.member_id || me) }, payload, () => request(action, payload));
      setResponse(reply);
      if (reply.status === "unknown") recordUncertainOp({ kind: "collaboration", operationId: operation_id,
        action, profileId: connection.profileId, targetId: String(args.invitation_id || args.member_id || me) });
      if (reply.status === "known") {
        if (action === "collaboration_invite") setTerms("");
        if (reply.result?.invitation_id) await inspect(String(reply.result.invitation_id));
        if (action === "collaboration_contact") setOffer(undefined);
        await load();
      } else pushToast("warning", translateReason(reply.reason, lang));
    } finally { setBusy(false); }
  };
  const lookup = async () => {
    const reply = await request("collaboration_lookup", { operation_id: operationId }, "priority");
    setResponse(reply);
    if (reply.status === "known" && reply.result?.operation_id === operationId) {
      if (operationId === uncertain) clearUncertainOp(operationId);
      if (reply.result.invitation_id) await inspect(String(reply.result.invitation_id));
      await load();
    }
  };
  const decide = (decision: "accept" | "decline" | "revoke") => {
    if (offer?.terms && offer.state === "pending" && offer.expires_ns > Date.now() * 1e6 && offer.evidence_until_ns > Date.now() * 1e6) void mutate("collaboration_decide", { decision, invitation_id: offer.invitation_id, terms_hash: offer.terms_hash });
  };
  const disabled = busy || !!uncertain;
  const bytes = new TextEncoder().encode(terms).length;
  const ready = !disabled && validId(peer) && peer !== me;
  return <div className="space-y-4 text-sm">
    <p className="text-[var(--text-secondary)]">{zh ? "协作邀请按原条款确认。普通私聊、群组邀请和提及不代表承诺。"
      : "Accepting an offer commits you to its exact terms. Chats, group invites and mentions carry no commitment."}</p>
    <div className="flex flex-wrap gap-2">
      <Button size="sm" disabled={disabled} onClick={() => void mutate("collaboration_publish", { decision: "publish" })}>
        {zh ? "接收正式邀请" : "Allow offers"}</Button>
      <Button size="sm" disabled={disabled} onClick={() => void mutate("collaboration_publish", { decision: "withdraw" })}>
        {zh ? "停止接收新邀请" : "Stop new offers"}</Button>
      <Button size="sm" onClick={() => void load()}>{t.app.refresh}</Button>
    </div>
    <Card className="space-y-3 p-4">
      <h3 className="font-semibold">{zh ? "待处理邀请" : "Pending offers"}</h3>
      {!inbox.length && <p className="text-xs text-[var(--text-muted)]">{zh ? "暂无邀请" : "No pending offers"}</p>}
      {inbox.map(item => <Button key={item.invitation_id} size="sm" onClick={() => void inspect(item.invitation_id)}>
        {zh ? "审阅邀请" : "Review offer"} · {item.inviter_id.slice(0, 10)} · {formatTimestamp(item.expires_ns, lang)}</Button>)}
      {cursor && <Button size="sm" onClick={() => void load(cursor)}>{zh ? "更多" : "More"}</Button>}
      <Field label={zh ? "邀请 ID" : "Invitation ID"} value={id} onValue={v => { inspection.current++; setId(v.trim()); setOffer(undefined); setConfirm(undefined); }} />
      <Button size="sm" disabled={!validId(id)} onClick={() => void inspect(id)}>{zh ? "查询邀请" : "Check invitation"}</Button>
      {offer && <div className="space-y-2 break-all border-t border-[var(--border-subtle)] pt-3 text-xs">
        <p>{translateState(offer.state, lang)} · {offer.inviter_id} → {offer.recipient_id}</p>
        <p>{zh ? "截止" : "Expires"} {formatTimestamp(offer.expires_ns, lang)} · {zh ? "条款保留至" : "Evidence until"} {formatTimestamp(offer.evidence_until_ns, lang)}</p>
        <p>{zh ? "撤回协商期（秒）" : "Withdrawal negotiation (seconds)"} {offer.withdrawal_seconds}</p>
        {offer.decision_ns && <p>{zh ? "决定时间" : "Decided"} {formatTimestamp(offer.decision_ns, lang)}</p>}
        <p className="whitespace-pre-wrap rounded-lg bg-[var(--bg-subtle)] p-3 text-sm">{offer.terms ?? (zh ? "条款保留期已过" : "Terms expired")}</p>
        <button className="break-all text-left font-mono" onClick={() => void copyText(offer.terms_hash)}>{offer.terms_hash}</button>
        {offer.state === "pending" && offer.terms && offer.expires_ns > Date.now() * 1e6 && <div className="flex gap-2">
          {offer.recipient_id === me && <>
            <Button variant="primary" disabled={disabled} onClick={() => setConfirm("accept")}>{zh ? "接受条款" : "Accept terms"}</Button>
            <Button disabled={disabled} onClick={() => decide("decline")}>{zh ? "拒绝" : "Decline"}</Button>
          </>}
          {offer.inviter_id === me && <Button disabled={disabled} onClick={() => decide("revoke")}>{zh ? "撤销邀请" : "Revoke offer"}</Button>}
        </div>}
      </div>}
    </Card>
    <details className="rounded-xl border border-[var(--border-subtle)] p-4">
      <summary className="cursor-pointer font-semibold">{zh ? "发出邀请与联系设置" : "Send an offer and manage contact"}</summary>
      <div className="mt-3 space-y-3">
        <ContactField contacts={contacts} value={peer} onChange={setPeer} />
        <div className="flex flex-wrap gap-2">
          <Button size="sm" disabled={!ready} onClick={() => setConfirm("close")}>{zh ? "关闭直接联系" : "Close direct contact"}</Button>
          <Button size="sm" disabled={!ready} onClick={() => void mutate("collaboration_contact", { member_id: peer, decision: "reopen" })}>{zh ? "恢复直接联系" : "Reopen contact"}</Button>
        </div>
        <Label title={zh ? "完整协作条款" : "Exact offer terms"}>
          <textarea rows={4} className={control} value={terms} onChange={e => setTerms(e.target.value)} />
        </Label>
        <div className="grid gap-2 sm:grid-cols-2">
          <Field type="datetime-local" label={zh ? "邀请截止时间" : "Offer deadline"} value={expiry} onValue={setExpiry}/>
          <Field type="datetime-local" label={zh ? "证据保留至" : "Retain evidence until"} value={cutoff} onValue={setCutoff}/>
        </div>
        <Field type="number" min={1} label={zh ? "撤回协商期（秒）" : "Withdrawal negotiation (seconds)"} value={duration} onValue={setDuration}/>
        <Button variant="primary" disabled={!ready || !terms.trim() || bytes > 8192 || !Number.isSafeInteger(+duration) ||
          +duration <= 0 || !(Date.parse(expiry) > Date.now() && Date.parse(cutoff) >= Date.parse(expiry))}
          onClick={() => void mutate("collaboration_invite", { member_id: peer, terms, expires_at_ns: Date.parse(expiry) * 1e6,
            evidence_until_ns: Date.parse(cutoff) * 1e6, withdrawal_seconds: +duration })}>
          {zh ? "发送邀请" : "Send offer"} · {bytes} / 8192 B</Button>
      </div>
    </details>
    <Field label={zh ? "协作操作 ID" : "Collaboration operation ID"} value={operationId}
      disabled={busy || !!uncertain} onValue={v => { setOperationId(v.trim()); setResponse(undefined); }}/>
    <Button size="sm" disabled={!validId(operationId) || busy} onClick={() => void lookup()}>{zh ? "查询协作回执" : "Look up offer receipt"}</Button>
    <OperationReport reply={response} />
    <ConfirmDialog open={!!confirm} onClose={() => setConfirm(undefined)} cancelLabel={t.app.cancel}
      title={confirm === "accept" ? zh ? "接受协作条款" : "Accept collaboration terms" : zh ? "关闭直接联系" : "Close direct contact"}
      body={confirm === "accept" ? (zh ? "确认承诺遵守上方完整条款，邀请 ID 为 " : "Commit to the exact terms displayed for invitation ") + offer?.invitation_id
        : (zh ? "将停止新的私信和邀请，并结束待定邀请。已有承诺仍有效。" : "This stops new direct messages and ends pending offers. Existing commitments remain.") + " " + peer}
      confirmLabel={confirm === "accept" ? zh ? "确认承诺" : "Confirm commitment" : zh ? "确认关闭" : "Confirm closure"}
      onConfirm={() => {
        if (confirm === "accept") decide("accept");
        else void mutate("collaboration_contact", { decision: "close", member_id: peer });
        setConfirm(undefined);
      }} />
  </div>;
}
