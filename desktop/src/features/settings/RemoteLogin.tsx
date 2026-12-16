import { useEffect, useRef, useState, type FormEvent } from "react";
import { LockKeyhole, Server } from "lucide-react";
import { validateSshHost, validateSshUser, type ConnectionProfile } from "../../../electron/shared";
import { useApp } from "../../state/AppContext";
import { Button, Card } from "../../components/ui/Primitives";
import { Field } from "../../components/ui/Field";
import { translateReason } from "../../i18n/translations";
import { generateOperationId } from "../../types/reef";

export function PasswordFields({ value, repeat, setValue, setRepeat }: {
  value: string; repeat: string; setValue: (v: string) => void; setRepeat: (v: string) => void;
}) {
  const zh = useApp().lang === "zh";
  return <>
    <Field label={zh ? "新密码" : "New password"} type="password" autoComplete="new-password"
      value={value} onValue={setValue} minLength={12} maxLength={128} required />
    <Field label={zh ? "再次输入新密码" : "Repeat new password"} type="password" autoComplete="new-password"
      value={repeat} onValue={setRepeat} required />
    <p className="text-xs text-[var(--text-muted)]">{zh
      ? "12 至 128 个可打印字符，不含英文冒号。改密后其他会话将退出。"
      : "Use 12–128 printable characters without colons. Other sessions will be signed out."}</p>
  </>;
}

export function RemoteLogin() {
  const { lang, activeProfile, store, saveProfiles, connectProfile, connection, disconnect } = useApp();
  const zh = lang === "zh";
  const [address, setAddress] = useState("");
  const [port, setPort] = useState("22");
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [useKey, setUseKey] = useState(false);
  const [changing, setChanging] = useState(false);
  const [next, setNext] = useState("");
  const [repeat, setRepeat] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const attempt = useRef(0);
  useEffect(() => () => { attempt.current++; }, []);
  useEffect(() => {
    if (activeProfile?.sshAuth) {
      setUseKey(activeProfile.sshAuth === "system");
      setAddress(activeProfile.sshHost || "");
      setPort(String(activeProfile.sshPort ?? 22));
      setName(activeProfile.sshUser || "");
    }
  }, [activeProfile?.id]);

  const signIn = async (event: FormEvent) => {
    event.preventDefault();
    if (busy) return;
    if (changing && (next !== repeat || next === password || next.includes(":"))) {
      setError(zh ? "两次新密码必须相同，且不能沿用原密码或包含英文冒号。" :
        "Match both new passwords and choose a different password without colons.");
      return;
    }
    const ticket = ++attempt.current;
    setBusy(true);
    setError("");
    try {
      const sshHost = validateSshHost(address);
      const sshUser = validateSshUser(name);
      const sshPort = Number(port);
      const sshAuth = useKey ? "system" : "password";
      const existing = store.profiles.find(p => p.sshAuth === sshAuth && p.sshHost === sshHost &&
        p.sshUser === sshUser && (p.sshPort ?? 22) === sshPort);
      const profile: ConnectionProfile = existing ?? {
        id: generateOperationId(), name: sshUser + "@" + sshHost, mode: "ssh", coreRoot: "",
        sshAuth, sshHost, sshUser, sshPort,
      };
      if (!existing) await saveProfiles({ ...store, profiles: [...store.profiles, profile] });
      if (attempt.current !== ticket) return;
      const state = await connectProfile(profile.id, useKey ? undefined : { password, ...(changing ? { newPassword: next } : {}) });
      if (attempt.current !== ticket) return;
      setRepeat("");
      setNext("");
      if (!useKey && (state.detail === "password_change_required" || state.detail === "invalid_new_password")) setChanging(true);
      else {
        setChanging(false);
        setPassword("");
      }
      if (state.detail && !state.connected) setError(translateReason(state.detail, lang));
    } catch {
      if (attempt.current !== ticket) return;
      setNext(""); setRepeat("");
      setError(translateReason("invalid_connection_profile", lang));
      setPassword("");
      setChanging(false);
    } finally {
      if (attempt.current === ticket) setBusy(false);
    }
  };
  return <Card className="mx-auto max-w-md p-6">
    <div className="mb-5 flex items-center gap-3">
      <span className="rounded-xl bg-[var(--accent-soft)] p-3 text-[var(--accent-fg)]"><Server size={20} /></span>
      <div>
        <h1 className="font-semibold">{zh ? "登录远程 Reef" : "Sign in to a remote Reef"}</h1>
        <p className="text-xs text-[var(--text-muted)]">{zh ? "使用管理员分配的个人账户" : "Use the account provided by your administrator"}</p>
      </div>
    </div>
    <form className="space-y-3" onSubmit={signIn}>
      <fieldset disabled={busy || changing} className="space-y-3">
        <div className="grid grid-cols-[1fr_6rem] gap-2">
          <Field label={zh ? "服务器地址" : "Server address"} placeholder="reef.example.org" value={address}
            required autoCapitalize="none" spellCheck={false} onValue={setAddress} />
          <Field label={zh ? "端口" : "Port"} type="number" value={port} required min="1" max="65535" onValue={setPort} />
        </div>
        <Field label={zh ? "Linux 用户名" : "Linux username"} autoComplete="username"
          required value={name} onValue={setName} spellCheck={false} />
        {useKey ? <p className="text-xs text-[var(--text-secondary)]">{zh
          ? "使用系统 OpenSSH 已验证的主机指纹和密钥，连接 REEF 管理界面。"
          : "Use a host key already verified in OpenSSH and your existing SSH key to open REEF."}</p> :
          <Field label={zh ? "密码" : "Password"} autoComplete="current-password" type="password"
            required value={password} onValue={setPassword} />}
        <label className="flex items-center gap-2 text-xs text-[var(--text-secondary)]">
          <input type="checkbox" checked={useKey} onChange={event => {
            setUseKey(event.target.checked); setPassword(""); setError("");
          }} />
          {zh ? "使用 Core 运行账户的系统 SSH 密钥" : "Use the Core owner’s system SSH key"}
        </label>
      </fieldset>
      {changing && <PasswordFields value={next} repeat={repeat} setValue={setNext} setRepeat={setRepeat} />}
      {(error || connection.detail === "session_revoked") && <p role="status" className="text-sm text-[var(--text-secondary)]">
        {error || translateReason(connection.detail, lang)}
      </p>}
      <Button type="submit" variant="primary" className="w-full" loading={busy}>
        <LockKeyhole size={15} />
        {busy ? zh ? "正在登录…" : "Signing in…" : changing ? zh ? "改密并登录" : "Change password and sign in"
          : zh ? "通过 SSH 登录" : "Sign in with SSH"}
      </Button>
      {(changing || busy) && <Button variant="ghost" type="button" onClick={() => {
        attempt.current++; setBusy(false); setChanging(false); setNext(""); setRepeat(""); setPassword(""); setError(""); void disconnect();
      }}>{zh ? "取消" : "Cancel"}</Button>}
    </form>
  </Card>;
}
