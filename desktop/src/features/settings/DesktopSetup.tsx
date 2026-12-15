import { useEffect, useRef, useState } from "react";
import type { DesktopSetupStatus, InstallResult, LinuxDesktopAPI } from "../../../electron/shared";
import { Globe, Keyboard, Monitor, RefreshCw, Type } from "lucide-react";
import { Button, Card, Modal, StatusPill } from "../../components/ui/Primitives";
import { useApp } from "../../state/AppContext";

export function DesktopSetup({ firstRun = false }: { firstRun?: boolean }) {
  const { client, connection } = useApp();
  if (!client.linuxDesktop || connection.mode === "demo") return null;
  return <Setup api={client.linuxDesktop} firstRun={firstRun} />;
}

function Setup({ api, firstRun }: { api: LinuxDesktopAPI; firstRun: boolean }) {
  const { lang, store, updatePreferences } = useApp();
  const zh = lang === "zh";
  const [busy, setBusy] = useState(false);
  const [selected, setSelected] = useState({ fonts: true, input: true });
  const [result, setResult] = useState<InstallResult>();
  const [status, setStatus] = useState<DesktopSetupStatus | null>(null);
  const initial = useRef<Promise<DesktopSetupStatus | null> | null>(null);

  useEffect(() => {
    let active = true;
    initial.current ??= api.check(firstRun);
    void initial.current.then(result => { if (active) setStatus(result); }).catch(() => {});
    return () => { active = false; };
  }, [api, firstRun]);

  const visible = !!status;
  useEffect(() => {
    if (firstRun && visible) void api.shown().catch(() => {});
  }, [api, firstRun, visible]);

  if (!status) return null;
  const close = () => { if (!busy) setStatus(null); };
  const shortcut = async () => {
    setBusy(true);
    const next = await api.createShortcut().catch(() => "unavailable" as const);
    setStatus({ ...status, shortcut: next });
    setBusy(false);
  };
  const fonts = status.fonts === "missing" && selected.fonts;
  const input = status.input === "missing" && selected.input;
  const missing = status.fonts === "missing" || status.input === "missing";
  const refresh = async (install: boolean) => {
    setBusy(true);
    setResult(undefined);
    try {
      if (install && (fonts || input)) {
        const outcome = await api.install(fonts && input ? "both" : fonts ? "fonts" : "input");
        setResult(outcome);
      }
      setStatus(await api.check());
    } catch {
      setResult("failed");
    } finally {
      setBusy(false);
    }
  };
  const feedback: Record<InstallResult, string> = zh ? {
    installed: "系统安装已完成。",
    cancelled: "已取消安装。",
    unchanged: "未发现需要安装的所选组件。",
    busy: "已有安装任务正在进行，请稍后重新检测。",
    failed: "安装未完成。请检查网络、系统授权与软件源，或使用系统软件管理器。",
    unavailable: "无法自动安装，请使用系统软件管理器。",
  } : {
    installed: "Installation finished.",
    cancelled: "Installation cancelled.",
    unchanged: "No selected packages needed installation.",
    busy: "An installation is already running. Check again when it finishes.",
    failed: "Reef couldn't install the packages. Check your connection, authorization and system software manager.",
    unavailable: "Use your system software manager to install these packages.",
  };
  const notes = {
    absent: status.portable
      ? (zh ? "请先将 AppImage 放在固定位置，移动后需重新创建。" : "Keep the AppImage in its current location after creating the shortcut.")
      : (zh ? "仅为当前用户添加图标。" : "Add a launcher for your Linux account."),
    present: zh ? "如果系统提示，请右键图标并选择「允许启动」。" : "If prompted, right-click the icon and allow launching.",
    conflict: zh ? "已有同名文件，未覆盖。请先将其移走或改名。" : "Reef.desktop already exists. Move or rename it to make room.",
    unavailable: zh ? "无法写入桌面。请检查桌面目录及权限。" : "Check that you have a writable desktop folder.",
  };
  const options = (
    <div className="space-y-4">
      <div className="flex items-center gap-3 border-b border-[var(--border-subtle)] pb-4">
        <Monitor className="h-4 w-4 shrink-0 text-[var(--accent-fg)]" />
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium">{zh ? "桌面快捷方式" : "Desktop shortcut"}</p>
          <p className="mt-1 text-xs text-[var(--text-muted)]">{notes[status.shortcut]}</p>
        </div>
        {status.shortcut === "absent" && <Button size="sm" disabled={busy} onClick={shortcut}>
          {zh ? "创建快捷方式" : "Create shortcut"}
        </Button>}
        {status.shortcut === "present" && <StatusPill tone="success" dot>{zh ? "已创建" : "Created"}</StatusPill>}
      </div>
      {(["fonts", "input"] as const).map(key => {
        const font = key === "fonts";
        const label = font ? (zh ? "中文字体" : "Chinese fonts") : (zh ? "中文输入法" : "Chinese input");
        const value = status[key];
        const Icon = font ? Type : Keyboard;
        const engine = status.engine === "ibus" ? "IBus" : "Fcitx 5";
        return (
          <label key={key} className="flex items-center gap-3">
            <Icon className="h-4 w-4 shrink-0 text-[var(--accent-fg)]" />
            <div className="min-w-0 flex-1">
              <span className="text-sm font-medium">{label}</span>
              {value === "missing" && <p className="text-xs text-[var(--text-muted)]">
                {font ? "Noto Sans CJK" : engine + (zh ? " 拼音" : " Pinyin")}
              </p>}
            </div>
            <StatusPill tone={value === "present" ? "success" : "neutral"} dot>
              {value === "present" ? (zh ? "已检测到" : "Detected") : value === "missing"
                ? (zh ? "未检测到" : "Not detected") : (zh ? "无法确认" : "Unknown")}
            </StatusPill>
            {status.canInstall && value === "missing" && <input type="checkbox" className="accent-indigo-600"
              aria-label={label} checked={selected[key]} disabled={busy}
              onChange={event => setSelected({ ...selected, [key]: event.target.checked })} />}
          </label>
        );
      })}
      {missing && status.canInstall && <p className="text-xs leading-relaxed text-[var(--text-muted)]">
        {zh ? "从系统软件源安装所选组件，需要网络和管理员授权。" :
          "Install selected packages from your system repositories. Internet access and administrator approval are required."}
      </p>}
      {((missing && !status.canInstall) || status.input === "unknown" || status.fonts === "unknown") &&
        <p className="text-xs text-[var(--text-muted)]">
          {zh ? "无法自动检查或安装的项目，请在系统软件管理器中查看中文字体和拼音输入法。" :
            "For any unavailable checks or installs, look for Chinese fonts and Pinyin in your system software manager."}
        </p>}
      {status.input === "present" && <p className="text-xs leading-relaxed text-[var(--text-muted)]">
        {zh ? "检测到中文输入法组件。如需启用，请在系统输入法设置中添加中文，必要时注销后重新登录。" :
          "To enable Chinese, add it in your system input settings. You may need to sign out and back in."}
      </p>}
      {(busy || result) && <p role="status" className="text-xs font-medium">
        {busy ? (zh ? "正在处理，请稍候…" : "Working…") : result && feedback[result]}
      </p>}
      <div className="flex flex-wrap items-center justify-end gap-2 border-t border-[var(--border-subtle)] pt-4">
        {firstRun && <Button size="sm" className="mr-auto" variant="ghost" disabled={busy}
          onClick={() => void updatePreferences({ ...store.preferences, language: zh ? "en" : "zh" })}>
          <Globe className="h-3.5 w-3.5" />{zh ? "English" : "简体中文"}
        </Button>}
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => void refresh(false)}>
          <RefreshCw className="h-3.5 w-3.5" />{zh ? "重新检测" : "Check again"}
        </Button>
        {firstRun && <Button size="sm" disabled={busy} onClick={close} autoFocus>
          {status.shortcut === "present" || result === "installed" ? (zh ? "完成" : "Done") : (zh ? "暂时跳过" : "Skip for now")}
        </Button>}
        {missing && status.canInstall && <Button size="sm" variant="primary" disabled={busy || (!fonts && !input)}
          onClick={() => void refresh(true)}>{zh ? "安装所选组件" : "Install selected"}</Button>}
      </div>
    </div>
  );

  if (!firstRun) return <Card className="p-5">{options}</Card>;
  return (
    <Modal open onClose={close} title={zh ? "设置本机桌面" : "Set up this desktop"}
      subtitle={zh ? "均为可选项，稍后可在「外观与语言」中设置。" : "All options are available later in Appearance & Language."}>
      {options}
    </Modal>
  );
}
