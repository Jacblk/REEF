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
  responsible_id?: string; successor_id?: string; parent_id?: string; replacement_id?: string;
  notice?: string; deadline_ns?: number; ended_ns?: number; change_kind?: Change | "transfer";
};
type Change = "replace" | "amend" | "handoff";
type View = "pending" | "outgoing" | "commitments" | "history";
type Decision = "accept" | "decline" | "revoke" | "negotiate" | "withdraw_at_deadline" | "withdraw" | "forward";
type Confirmation = Exclude<Decision, "decline" | "revoke"> | "close";
type Parent = { change_kind: Change; parent_id: string; parent_terms_hash: string; member_id: string };

type Mutation = "collaboration_decide" | "collaboration_invite" | "collaboration_publish" | "collaboration_contact";
const localTime = (days: number) => {
  const at = new Date(Date.now() + days * 86400000);
  return new Date(at.getTime() - at.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
};

export function Collaboration({ contacts }: { contacts: Contact[] }) {
  const { lang, t, request, pushToast, snapshot, copyText, connection, uncertainOps, recordUncertainOp, noteLookup, trackRequest } = useApp();
  const zh = lang === "zh";
  const me = snapshot?.current_human?.human_id;
  const [inbox, setInbox] = useState<Offer[]>([]);
  const [cursor, setCursor] = useState("");
  const [view, setView] = useState<View>("pending");
  const listing = useRef(0);
  const activeView = useRef(view);
  const compose = useRef<HTMLDetailsElement>(null);
  const [change, setChange] = useState<Parent>();
  const [successor, setSuccessor] = useState("");
  const [now, setNow] = useState(() => Date.now() * 1e6);
  const [offer, setOffer] = useState<Offer>();
  const [id, setId] = useState("");
  const [peer, setPeer] = useState("");
  // Keep drafts local and isolated by destination and agreement. Never
  // prefill a proposed handoff from a private invitation or another draft.
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const draftKey = change ? [change.parent_id, change.change_kind, successor].join("/") : "new/" + peer;
  const terms = drafts[draftKey] ?? "";
  const setTerms = (value: string) => setDrafts(previous => {
    const next = { ...previous };
    if (value) next[draftKey] = value;
    else delete next[draftKey];
    return next;
  });
  const [expiry, setExpiry] = useState(() => localTime(1));
  const [cutoff, setCutoff] = useState(() => localTime(7));
  const [duration, setDuration] = useState("86400");
  const uncertain = uncertainOps.find(op => op.kind === "collaboration")?.operationId;
  const [entered, setOperationId] = useState("");
  const operationId = uncertain ?? entered;
  const inspection = useRef(0);
  const [response, setResponse] = useState<ServiceReply>();
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState<Confirmation>();

  const load = useCallback(async (after = "") => {
    const sequence = ++listing.current;
    const list = activeView.current;
    const reply = await request<{ invitations: Offer[]; next_cursor?: string }>("collaboration_inbox",
      list === "pending" ? { cursor: after } : { cursor: after, view: list });
    if (sequence !== listing.current) return;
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
    if (!offer) return;
    const timer = setInterval(() => {
      const at = Date.now() * 1e6;
      setNow(at);
      if (offer.terms && offer.evidence_until_ns <= at) {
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
    if (reply.status === "known" && reply.result?.invitation_id === key) {
      const at = Date.now() * 1e6;
      setNow(at);
      setOffer(reply.result.evidence_until_ns > at ? reply.result : { ...reply.result, terms: null });
    } else pushToast("warning", translateReason(reply.reason, lang));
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
        if (action === "collaboration_invite") {
          setTerms(""); setChange(undefined); setSuccessor("");
        }
        if (reply.result?.invitation_id) await inspect(String(reply.result.invitation_id));
        if (action === "collaboration_contact") setOffer(undefined);
        await load();
      } else pushToast("warning", translateReason(reply.reason, lang));
    } finally { setBusy(false); }
  };
  const lookup = async () => {
    const reply = await request("collaboration_lookup", { operation_id: operationId }, "priority");
    setResponse(reply);
    if (operationId === uncertain && !noteLookup(operationId, reply)) return;
    if (reply.status === "known" && reply.result?.operation_id === operationId) {
      if (reply.result.invitation_id) await inspect(String(reply.result.invitation_id));
      await load();
    }
  };
  const open = (at: number) => offer?.terms && ["pending", "proposed"].includes(offer.state) &&
    offer.expires_ns > at && offer.evidence_until_ns > at;
  const exiting = offer?.notice === "withdraw_at_deadline";
  const active = offer?.state === "accepted" && !(exiting && Number(offer.deadline_ns) <= now);
  const decide = (decision: Decision) => {
    if (!offer || (!active && !open(Date.now() * 1e6))) return;
    void mutate("collaboration_decide", { decision, invitation_id: offer.invitation_id, terms_hash: offer.terms_hash });
  };
  const propose = (change_kind: Change) => {
    if (!offer || !me) return;
    setChange({ change_kind, parent_id: offer.invitation_id, parent_terms_hash: offer.terms_hash,
      member_id: offer.recipient_id === me ? offer.inviter_id : offer.recipient_id });
    setSuccessor("");
    if (compose.current) {
      compose.current.open = true;
      compose.current.scrollIntoView?.({ block: "nearest" });
    }
  };
  const views = { pending: zh ? "待处理邀请" : "Pending offers", outgoing: zh ? "已发邀请" : "Outgoing",
    commitments: zh ? "已承诺" : "Commitments", history: zh ? "已结束" : "History" };
  const changes = { replace: zh ? "替换邀请" : "Replace offer", amend: zh ? "提出改约" : "Propose amendment",
    handoff: zh ? "提议交接" : "Propose handoff", transfer: zh ? "接手剩余工作" : "Take over remaining work" };
  const confirmations: Record<Confirmation, [string, string, string]> = {
    close: [zh ? "关闭直接联系" : "Close direct contact",
      (zh ? "将停止新的私信和邀请，并结束待定邀请。已有承诺仍有效。" :
        "This stops new direct messages and ends pending offers. Existing commitments remain.") + " " + peer,
      zh ? "确认关闭" : "Confirm closure"],
    accept: [zh ? "接受协作条款" : "Accept collaboration terms",
      (zh ? "确认承诺遵守上方完整条款，邀请 ID 为 " : "Commit to the exact terms displayed for invitation ") + offer?.invitation_id,
      zh ? "确认承诺" : "Confirm commitment"],
    negotiate: [zh ? "请求协商" : "Request negotiation",
      zh ? "从服务记录发送的时刻开始计时。到期后仍需你亲自决定是否退出。" :
        "The period starts at dispatch. You can choose to withdraw after it ends. This notice alone keeps you committed.",
      zh ? "确认请求协商" : "Confirm negotiation"],
    withdraw_at_deadline: [zh ? "到期退出" : "Withdraw at deadline",
      (zh ? "如未达成新约定，以下秒数过后将自动退出，届时未被接受的交接也将失效。" :
        "Unless replaced by agreement, the commitment ends automatically and open handoffs lapse after this many seconds. ") +
        String(offer?.withdrawal_seconds), zh ? "确认到期退出" : "Confirm automatic exit"],
    withdraw: [zh ? "现在退出" : "Withdraw now",
      zh ? "退出当前承诺，未被接受的交接将结束。" : "End this commitment and all open proposals for it.",
      zh ? "确认退出" : "Confirm withdrawal"],
    forward: [zh ? "转发给接手人" : "Forward to successor",
      (zh ? "只发送上方剩余工作条款。接手人接受前，原承诺仍有效。接手人 " :
        "Send only the terms above. Responsibility changes on acceptance by ") + offer?.successor_id,
      zh ? "确认转发" : "Confirm forwarding"],
  };
  const disabled = busy || !!uncertain;
  const bytes = new TextEncoder().encode(terms).length;
  const ready = !disabled && validId(peer) && peer !== me;
  const handoff = change?.change_kind === "handoff";
  const canSend = change ? !disabled && (!handoff || (validId(successor) && ![me, change.member_id].includes(successor))) : ready;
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
      <div className="flex flex-wrap gap-2">
        {(Object.keys(views) as View[]).map(key => <Button key={key} size="sm" aria-pressed={view === key}
          variant={view === key ? "primary" : "secondary"} onClick={() => {
            activeView.current = key;
            inspection.current++; setView(key); setInbox([]); setCursor(""); setOffer(undefined); setConfirm(undefined);
            void load();
          }}>{views[key]}</Button>)}
      </div>
      {!inbox.length && <p className="text-xs text-[var(--text-muted)]">{zh ? "暂无记录" : "No offers here"}</p>}
      {inbox.map(item => <Button key={item.invitation_id} size="sm" onClick={() => void inspect(item.invitation_id)}>
        {zh ? "审阅邀请" : "Review offer"} · {(item.inviter_id === me ? item.recipient_id : item.inviter_id).slice(0, 10)}
        {" · "}{translateState(item.state, lang)} · {formatTimestamp(item.deadline_ns || item.decision_ns || item.expires_ns, lang)}</Button>)}
      {cursor && <Button size="sm" onClick={() => void load(cursor)}>{zh ? "更多" : "More"}</Button>}
      <Field label={zh ? "邀请 ID" : "Invitation ID"} value={id} onValue={v => { inspection.current++; setId(v.trim()); setOffer(undefined); setConfirm(undefined); }} />
      <Button size="sm" disabled={!validId(id)} onClick={() => void inspect(id)}>{zh ? "查询邀请" : "Check invitation"}</Button>
      {offer && <div className="space-y-2 break-all border-t border-[var(--border-subtle)] pt-3 text-xs">
        <p>{translateState(offer.state, lang)} · {offer.inviter_id} → {offer.recipient_id}</p>
        {offer.change_kind && <p>{changes[offer.change_kind]} · {offer.parent_id}</p>}
        {offer.successor_id && <p>{zh ? "指定接手人" : "Named successor"} · {offer.successor_id}</p>}
        {offer.responsible_id && <p>{zh ? "本阶段负责人" : "Responsible for this stage"} · {offer.responsible_id}</p>}
        {offer.replacement_id && <p>{zh ? "后续邀请" : "Next invitation"} · {offer.replacement_id}</p>}
        {offer.ended_ns && <p>{zh ? "结束时间" : "Ended"} · {formatTimestamp(offer.ended_ns, lang)}</p>}
        {offer.deadline_ns && <p>{exiting ? zh ? "约定退出时间" : "Declared exit" :
          zh ? "协商期结束时间" : "Negotiation ends"} · {formatTimestamp(offer.deadline_ns, lang)}</p>}
        {offer.state === "accepted" && !active && <p>{zh ? "已到退出时间，刷新核对交接结果。" :
          "Exit deadline reached. Check the invitation for the latest outcome."}</p>}
        <p>{zh ? "截止" : "Expires"} {formatTimestamp(offer.expires_ns, lang)} · {zh ? "条款保留至" : "Evidence until"} {formatTimestamp(offer.evidence_until_ns, lang)}</p>
        <p>{zh ? "撤回协商期（秒）" : "Withdrawal negotiation (seconds)"} {offer.withdrawal_seconds}</p>
        {offer.decision_ns && <p>{zh ? "决定时间" : "Decided"} {formatTimestamp(offer.decision_ns, lang)}</p>}
        <p className="whitespace-pre-wrap rounded-lg bg-[var(--bg-subtle)] p-3 text-sm">{offer.terms ?? (zh ? "条款保留期已过" : "Terms expired")}</p>
        <button className="break-all text-left font-mono" onClick={() => void copyText(offer.terms_hash)}>{offer.terms_hash}</button>
        {open(now) && <div className="flex flex-wrap gap-2">
          {offer.recipient_id === me && <>
            {offer.change_kind === "handoff"
              ? <Button variant="primary" disabled={disabled} onClick={() => setConfirm("forward")}>{confirmations.forward[0]}</Button>
              : <Button variant="primary" disabled={disabled} onClick={() => setConfirm("accept")}>{zh ? "接受条款" : "Accept terms"}</Button>}
            <Button disabled={disabled} onClick={() => decide("decline")}>{zh ? "拒绝" : "Decline"}</Button>
          </>}
          {offer.inviter_id === me && <>
            <Button disabled={disabled} onClick={() => decide("revoke")}>{zh ? "撤销邀请" : "Revoke offer"}</Button>
            {offer.state === "pending" && <Button disabled={disabled} onClick={() => propose("replace")}>{changes.replace}</Button>}
          </>}
        </div>}
        {active && <div className="flex flex-wrap gap-2">
          <Button disabled={disabled} onClick={() => propose("amend")}>{changes.amend}</Button>
          <Button disabled={disabled} onClick={() => propose("handoff")}>{changes.handoff}</Button>
          {offer.responsible_id === me && !offer.notice && <>
            <Button disabled={disabled} onClick={() => setConfirm("negotiate")}>{confirmations.negotiate[0]}</Button>
            <Button disabled={disabled} onClick={() => setConfirm("withdraw_at_deadline")}>{confirmations.withdraw_at_deadline[0]}</Button>
          </>}
          {offer.responsible_id === me && offer.notice === "negotiate" && Number(offer.deadline_ns) <= now &&
            <Button disabled={disabled} onClick={() => setConfirm("withdraw")}>{confirmations.withdraw[0]}</Button>}
        </div>}
      </div>}
    </Card>
    <details ref={compose} className="rounded-xl border border-[var(--border-subtle)] p-4">
      <summary className="cursor-pointer font-semibold">{zh ? "发出邀请与联系设置" : "Send an offer and manage contact"}</summary>
      <div className="mt-3 space-y-3">
        {change ? <div className="space-y-2 break-all">
          <p>{changes[change.change_kind]} · {change.parent_id} → {change.member_id}</p>
          {handoff && <>
            <p>{zh ? "选择接手人。双方确认后，仅转发下方剩余工作条款，接手人接受后生效。" :
              "Choose a successor. Only the remaining work terms below will be forwarded after both parties agree. Transfer requires acceptance."}</p>
            <ContactField contacts={contacts} value={successor} onChange={setSuccessor} />
          </>}
          <Button size="sm" disabled={busy} onClick={() => setChange(undefined)}>{t.app.cancel}</Button>
        </div> : <>
          <ContactField contacts={contacts} value={peer} onChange={setPeer} />
          <div className="flex flex-wrap gap-2">
            <Button size="sm" disabled={!ready} onClick={() => setConfirm("close")}>{zh ? "关闭直接联系" : "Close direct contact"}</Button>
            <Button size="sm" disabled={!ready} onClick={() => void mutate("collaboration_contact", { member_id: peer, decision: "reopen" })}>{zh ? "恢复直接联系" : "Reopen contact"}</Button>
          </div>
        </>}
        <Label title={zh ? "完整协作条款" : "Exact offer terms"}>
          <textarea rows={4} disabled={busy} className={control} value={terms} onChange={e => setTerms(e.target.value)} />
        </Label>
        <div className="grid gap-2 sm:grid-cols-2">
          <Field type="datetime-local" label={zh ? "邀请截止时间" : "Offer deadline"} value={expiry} onValue={setExpiry}/>
          <Field type="datetime-local" label={zh ? "证据保留至" : "Retain evidence until"} value={cutoff} onValue={setCutoff}/>
        </div>
        <Field type="number" min={1} label={zh ? "撤回协商期（秒）" : "Withdrawal negotiation (seconds)"} value={duration} onValue={setDuration}/>
        <Button variant="primary" disabled={!canSend || !terms.trim() || bytes > 8192 || !Number.isSafeInteger(+duration) ||
          +duration <= 0 || !(Date.parse(expiry) > Date.now() && Date.parse(cutoff) >= Date.parse(expiry))}
          onClick={() => void mutate("collaboration_invite", { ...(change || { member_id: peer }),
            ...(handoff && { successor_id: successor }), terms, expires_at_ns: Date.parse(expiry) * 1e6,
            evidence_until_ns: Date.parse(cutoff) * 1e6, withdrawal_seconds: +duration })}>
          {change ? changes[change.change_kind] : zh ? "发送邀请" : "Send offer"} · {bytes} / 8192 B</Button>
      </div>
    </details>
    <Field label={zh ? "协作操作 ID" : "Collaboration operation ID"} value={operationId}
      disabled={busy || !!uncertain} onValue={v => { setOperationId(v.trim()); setResponse(undefined); }}/>
    <Button size="sm" disabled={!validId(operationId) || busy} onClick={() => void lookup()}>{zh ? "查询协作回执" : "Look up offer receipt"}</Button>
    <OperationReport reply={response} />
    <ConfirmDialog open={!!confirm} onClose={() => setConfirm(undefined)} cancelLabel={t.app.cancel}
      title={confirm ? confirmations[confirm][0] : ""} body={confirm ? confirmations[confirm][1] : ""}
      confirmLabel={confirm ? confirmations[confirm][2] : ""}
      onConfirm={() => {
        if (confirm === "close") void mutate("collaboration_contact", { decision: "close", member_id: peer });
        else if (confirm) decide(confirm);
        setConfirm(undefined);
      }} />
  </div>;
}
