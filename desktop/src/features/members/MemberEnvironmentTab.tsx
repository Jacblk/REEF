import React, { useCallback, useEffect, useState } from "react";
import { Cpu, HardDrive, Network, RefreshCw, Sparkles } from "lucide-react";
import { GuestPanel } from "./MemberOperations";
import { useApp } from "../../state/AppContext";
import { translateReason, translateState } from "../../i18n/translations";
import { generateOperationId, HabitatDetail } from "../../types/reef";
import { Button, Card, ConfirmDialog, StatusPill, TechnicalDetails } from "../../components/ui/Primitives";

export const MemberEnvironmentTab: React.FC<{ memberId: string; canManage?: boolean }> = ({ memberId, canManage = true }) => {
  const {
    t, lang, request, pushToast, copyText, refreshSnapshot, connection,
    uncertainOps, recordUncertainOp, clearUncertainOp, trackRequest,
  } = useApp();
  const [habitat, setHabitat] = useState<HabitatDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [vcpus, setVcpus] = useState("1");
  const [memoryMb, setMemoryMb] = useState("1024");
  const [diskField, setDiskField] = useState("");
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const pendingOpId = uncertainOps.find((op) =>
    op.profileId === connection.profileId && op.kind === "hardware" && op.targetId === memberId
  )?.operationId;
  const [advisorNote, setAdvisorNote] = useState<string | null>(null);

  const loadHabitat = useCallback(async () => {
    setLoading(true);
    try {
      const reply = await request<Record<string, unknown>>("habitat", { member_id: memberId });
      if (reply.status === "known" && reply.result) {
        const r = reply.result;
        const state = (String(r.habitat_state || "unknown") as HabitatDetail["state"]);
        const initial = state === "unavailable";
        const defaults = (r.defaults && typeof r.defaults === "object"
          ? r.defaults
          : { vcpus: 1, memory_mb: 1024, disk_mb: 20480 }) as Record<string, unknown>;
        const mib = 1048576;
        const parsed: HabitatDetail = {
          member_id: memberId,
          state,
          initial,
          can_edit: canManage && (state === "unavailable" || state === "ready" || state === "stopped"),
          can_suggest: canManage && r.decision_model_configured === true && state !== "unknown",
          io_error: r.io_error === true,
          vcpus: Number(initial ? defaults.vcpus : r.vcpus) || 1,
          memory_mb: Number(initial ? defaults.memory_mb : r.memory_mb) || 1024,
          disk_mb: initial
            ? Number(defaults.disk_mb) || 20480
            : Math.floor((Number(r.disk_bytes) || 20480 * mib) / mib),
          data_disks_mb: Array.isArray(r.data_disk_bytes)
            ? r.data_disk_bytes.map((b) => Math.floor(Number(b) / mib))
            : [],
          port_range:
            typeof r.host_port_start === "number" && typeof r.host_port_end === "number"
              ? [r.host_port_start, r.host_port_end]
              : null,
        };
        setHabitat(parsed);
        setVcpus(String(parsed.vcpus));
        setMemoryMb(String(parsed.memory_mb));
        setDiskField(parsed.initial ? String(parsed.disk_mb) : "");
        setAdvisorNote(null);
      } else {
        pushToast("warning", translateReason(reply.reason, lang));
      }
    } finally {
      setLoading(false);
    }
  }, [lang, memberId, pushToast, request, canManage]);

  useEffect(() => {
    void loadHabitat();
  }, [loadHabitat]);

  const computeChanges = (): Record<string, number> | null => {
    if (!habitat || !habitat.can_edit) return null;
    const nextVcpus = Number(vcpus.trim());
    const nextMem = Number(memoryMb.trim());
    if (!Number.isInteger(nextVcpus) || nextVcpus < 1 || nextVcpus > 16) {
      pushToast("warning", lang === "zh" ? "CPU 核数需为 1–16 的整数。" : "vCPUs must be an integer between 1 and 16.");
      return null;
    }
    if (!Number.isInteger(nextMem) || nextMem < 128 || nextMem > 16384) {
      pushToast("warning", lang === "zh" ? "内存需为 128–16384 MiB 的整数。" : "Memory must be 128–16384 MiB.");
      return null;
    }
    const changes: Record<string, number> = {};
    if (habitat.initial || nextVcpus !== habitat.vcpus) changes.vcpus = nextVcpus;
    if (habitat.initial || nextMem !== habitat.memory_mb) changes.memory_mb = nextMem;
    const diskTrim = diskField.trim();
    if (habitat.initial) {
      const nextDisk = Number(diskTrim);
      if (!Number.isInteger(nextDisk) || nextDisk < habitat.disk_mb || nextDisk > 1048576) {
        pushToast(
          "warning",
          lang === "zh"
            ? `启动盘大小需不小于模板下限 ${habitat.disk_mb} MiB。`
            : `Boot disk must be at least ${habitat.disk_mb} MiB.`
        );
        return null;
      }
      changes.disk_mb = nextDisk;
    } else if (diskTrim) {
      const appendDisk = Number(diskTrim);
      if (!Number.isInteger(appendDisk) || appendDisk < 32 || appendDisk > 1048576) {
        pushToast("warning", lang === "zh" ? "新增数据盘需为 32–1048576 MiB。" : "Added disk must be 32–1048576 MiB.");
        return null;
      }
      changes.append_disk_mb = appendDisk;
    }
    if (Object.keys(changes).length === 0) {
      pushToast("info", lang === "zh" ? "硬件配置没有变化。" : "No hardware settings changed.");
      return null;
    }
    return changes;
  };

  const handleAskAdvisor = async () => {
    setBusy(true);
    try {
      const reply = await request<{ settings: Record<string, number> }>("habitat_suggest", { member_id: memberId });
      if (reply.status === "known" && reply.result?.settings) {
        const settings = reply.result.settings;
        if (typeof settings.vcpus === "number") setVcpus(String(settings.vcpus));
        if (typeof settings.memory_mb === "number") setMemoryMb(String(settings.memory_mb));
        if (typeof settings.append_disk_mb === "number") setDiskField(String(settings.append_disk_mb));
        if (typeof settings.disk_mb === "number") setDiskField(String(settings.disk_mb));
        setAdvisorNote(
          lang === "zh"
            ? "已载入建议配置预览，你可以自由调整后再点击保存。"
            : "Advisor preview loaded into the form. Review or edit before applying."
        );
      } else {
        pushToast("warning", translateReason(reply.reason, lang));
      }
    } finally {
      setBusy(false);
    }
  };

  const handleApply = async () => {
    if (!habitat || busy || pendingOpId) return;
    const changes = computeChanges();
    if (!changes) {
      setConfirmOpen(false);
      return;
    }
    setBusy(true);
    const opId = generateOperationId();
    const action = habitat.initial ? "allocate" : "habitat_configure";
    try {
      const payload = { member_id: memberId, operation_id: opId, ...changes };
      const reply = await trackRequest(
        { kind: "hardware", targetId: memberId, profileId: connection.profileId },
        payload, () => request(action, payload));
      setConfirmOpen(false);
      if (reply.status === "rejected") {
        pushToast("warning", translateReason(reply.reason, lang));
      } else {
        await checkOutcome(opId, reply.status === "known" ? reply.result : null);
      }
    } finally {
      setBusy(false);
    }
  };

  // A known receipt can still describe an accepted or running worker.
  const checkOutcome = async (operationId: string, receipt: Record<string, unknown> | null) => {
    const outcome = receipt?.outcome as Record<string, unknown> | undefined;
    if (receipt?.operation_id !== operationId || receipt.member_id !== memberId ||
        (receipt.action !== "allocate" && receipt.action !== "habitat_configure") ||
        (receipt.state !== "settled" && receipt.state !== "refused") ||
        (outcome?.status !== "known" && outcome?.status !== "rejected")) {
      recordUncertainOp({ kind: "hardware", targetId: memberId, profileId: connection.profileId, operationId });
      return;
    }
    clearUncertainOp(operationId);
    if (outcome.status === "known" && outcome.operation_state === "completed") {
      pushToast("success", lang === "zh" ? "硬件变更已应用。" : "Hardware settings saved.");
    } else {
      pushToast("warning", typeof outcome.reason === "string" ? translateReason(outcome.reason, lang)
        : lang === "zh" ? "未能确认硬件变更已应用。" : "Hardware changes could not be confirmed.");
    }
    await loadHabitat();
    await refreshSnapshot();
  };

  const handleCheckReceipt = async () => {
    if (!pendingOpId) return;
    const reply = await request("lookup", { operation_id: pendingOpId }, "priority");
    if (reply.status === "known") await checkOutcome(pendingOpId, reply.result);
    else pushToast("info", translateReason(reply.reason, lang));
  };

  return (
    <div className="space-y-4">
      <GuestPanel memberId={memberId} canManage={canManage} habitat={habitat} reload={loadHabitat} hardwareBusy={!!pendingOpId || busy} />
      <Card className="p-5 space-y-4">
        <div className="flex items-start justify-between gap-3">
          <div>
            <div className="flex items-center gap-2">
              <h3 className="text-sm font-semibold">{t.members.envTitle}</h3>
              {habitat && (
                <StatusPill
                  tone={
                    habitat.state === "running"
                      ? "success"
                      : habitat.state === "unknown"
                        ? "warning"
                        : "neutral"
                  }
                  dot
                >
                  {translateState(habitat.state, lang)}
                </StatusPill>
              )}
            </div>
            <p className="mt-0.5 text-xs text-[var(--text-muted)]">{t.members.envSubtitle}</p>
          </div>
          <Button size="sm" variant="secondary" disabled={loading} onClick={() => void loadHabitat()}>
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            <span>{t.app.refresh}</span>
          </Button>
        </div>

        {habitat && !habitat.can_edit && (
          <div className="rounded-xl bg-amber-50 px-3.5 py-2.5 text-xs text-amber-900 dark:bg-amber-500/15 dark:text-amber-200">
            {t.members.envReadOnlyRunning}
          </div>
        )}

        {advisorNote && (
          <div className="rounded-xl bg-indigo-50 px-3.5 py-2.5 text-xs text-indigo-800 dark:bg-indigo-500/15 dark:text-indigo-200">
            {advisorNote}
          </div>
        )}

        {pendingOpId && (
          <div className="flex items-center justify-between gap-3 rounded-xl border border-amber-300 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-900 dark:border-amber-500/40 dark:bg-amber-500/15 dark:text-amber-200">
            <span>
              {lang === "zh" ? "硬件操作回执待确认：" : "Pending hardware receipt: "}
              <code className="font-mono">{pendingOpId}</code>
            </span>
            <Button size="sm" variant="primary" onClick={() => void handleCheckReceipt()}>
              {t.settings.lookupAction}
            </Button>
          </div>
        )}

        {/* Hardware input grid */}
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <label className="space-y-1">
            <span className="flex items-center gap-1.5 text-xs font-medium text-[var(--text-secondary)]">
              <Cpu className="h-3.5 w-3.5 text-[var(--text-muted)]" />
              {t.members.envVcpus}
            </span>
            <input
              type="number"
              min={1}
              max={16}
              disabled={!habitat?.can_edit || busy || Boolean(pendingOpId)}
              value={vcpus}
              onChange={(e) => setVcpus(e.target.value)}
              className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-3 py-2 text-sm disabled:opacity-50"
            />
          </label>
          <label className="space-y-1">
            <span className="text-xs font-medium text-[var(--text-secondary)]">{t.members.envMemory}</span>
            <input
              type="number"
              min={128}
              max={16384}
              step={256}
              disabled={!habitat?.can_edit || busy || Boolean(pendingOpId)}
              value={memoryMb}
              onChange={(e) => setMemoryMb(e.target.value)}
              className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-3 py-2 text-sm disabled:opacity-50"
            />
          </label>
          <label className="space-y-1">
            <span className="flex items-center gap-1.5 text-xs font-medium text-[var(--text-secondary)]">
              <HardDrive className="h-3.5 w-3.5 text-[var(--text-muted)]" />
              {habitat?.initial ? t.members.envBootDisk : t.members.envAppendDisk}
            </span>
            <input
              type="number"
              min={32}
              max={1048576}
              placeholder={habitat?.initial ? "" : lang === "zh" ? "可选" : "Optional"}
              disabled={!habitat?.can_edit || busy || Boolean(pendingOpId)}
              value={diskField}
              onChange={(e) => setDiskField(e.target.value)}
              className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] px-3 py-2 text-sm disabled:opacity-50"
            />
          </label>
        </div>

        <p className="text-xs text-[var(--text-muted)]">{t.members.envAppendHint}</p>

        {/* Volumes & Ports summary */}
        {habitat && (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3 pt-1">
            <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] p-3 space-y-1.5">
              <div className="text-xs font-medium text-[var(--text-secondary)]">{t.members.envVolumes}</div>
              <div className="text-xs flex justify-between">
                <span className="text-[var(--text-muted)]">{t.members.envBootVolume}</span>
                <span className="font-medium">{habitat.disk_mb} MiB</span>
              </div>
              {habitat.data_disks_mb.map((size, idx) => (
                <div key={idx} className="text-xs flex justify-between">
                  <span className="text-[var(--text-muted)]">
                    {t.members.envDataVolume.replace("{n}", String(idx + 1))}
                  </span>
                  <span className="font-medium">{size} MiB</span>
                </div>
              ))}
            </div>
            <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-subtle)] p-3 space-y-1.5">
              <div className="flex items-center gap-1.5 text-xs font-medium text-[var(--text-secondary)]">
                <Network className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                {t.members.envPorts}
              </div>
              <div className="text-xs font-mono text-[var(--text-primary)]">
                {habitat.port_range ? `${habitat.port_range[0]} – ${habitat.port_range[1]} (TCP / UDP)` : "—"}
              </div>
            </div>
          </div>
        )}

        <div className="flex items-center justify-between pt-2 border-t border-[var(--border-subtle)]">
          <Button
            variant="secondary"
            disabled={!habitat?.can_suggest || busy || Boolean(pendingOpId)}
            onClick={() => void handleAskAdvisor()}
          >
            <Sparkles className="h-3.5 w-3.5" />
            <span>{t.members.envAskAdvisor}</span>
          </Button>
          <Button
            variant="primary"
            disabled={!habitat?.can_edit || busy || Boolean(pendingOpId)}
            onClick={() => {
              if (computeChanges()) setConfirmOpen(true);
            }}
          >
            {habitat?.initial ? t.members.envAllocate : t.members.envApply}
          </Button>
        </div>

        <TechnicalDetails
          label={t.app.technicalDetails}
          onCopy={(v) => void copyText(v)}
          entries={[
            { key: "member_id", value: memberId },
            { key: "habitat_state", value: habitat?.state },
            { key: "io_error", value: habitat ? String(habitat.io_error) : undefined },
            { key: "pending_operation_id", value: pendingOpId },
          ]}
        />
      </Card>

      <ConfirmDialog
        open={confirmOpen}
        onClose={() => setConfirmOpen(false)}
        onConfirm={() => void handleApply()}
        title={t.members.envConfirmTitle}
        body={t.members.envConfirmBody}
        confirmLabel={habitat?.initial ? t.members.envAllocate : t.members.envApply}
        cancelLabel={t.app.cancel}
        busy={busy}
      />
    </div>
  );
};
