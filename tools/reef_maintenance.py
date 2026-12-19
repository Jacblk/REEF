"""Local Linux maintenance console for the Core operator's own desktop."""

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import queue
import runpy
import secrets
import subprocess
import sys
import threading

ROOT = Path(__file__).resolve().parent.parent
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from reef import brains, core, members


PROGRAMS = {
    "core": ("reef.core", core.operator_parser, "Core profile · 主机目录"),
    "registry": ("reef.members", members.operator_parser, "Standalone registry · 独立注册表目录"),
    "agent": ("reef.brains.agent", brains.operator_parser, "Standalone agent · 独立大脑目录"),
}


# Explicit opt-in. Adding a CLI command requires a label and a review of its effect.
GROUPS = {
    "Core · 主机": {
        "init": "初始化 Core", "serve": "启动服务", "status": "检查连接状态",
        "set-enrollment": "设置成员上限", "expand-capacity": "扩展容量",
        "set-habitat-defaults": "设置新虚拟机默认值",
    },
    "Members · 成员": {
        "create": "指定连接创建成员", "rename": "重命名", "remove": "移除已停止的成员",
        "read": "读取成员状态", "run": "提交任务", "resume": "继续任务", "interrupt": "中断任务",
        "events": "按代次查看事件", "lookup-brain": "查询大脑回执", "lookup": "查询能力回执",
    },
    "Models · 模型": {
        "connections": "连接列表", "login": "登录提供商", "logout": "退出或移除密钥",
        "models": "查询在线模型", "register-deepseek": "注册 DeepSeek", "register-openai": "注册 OpenAI",
        "register-local": "注册本地连接", "register-api-key": "注册 API 连接",
        "set-default-connection": "设置默认连接", "set-api-key": "保存密钥", "key-status": "检查密钥",
        "remove-api-key": "移除密钥", "bind-model": "首次绑定", "rebind-model": "切换模型",
        "rotate-model": "隔离旧代次并切换", "migrate-connections": "迁移旧连接",
        "request-status": "请求策略", "configure-request": "修改请求限制",
        "compaction-status": "上下文压缩状态", "refresh-compaction": "刷新上下文窗口",
        "configure-compaction": "修改压缩策略",
    },
    "Guests · 虚拟机": {
        "habitat": "读取硬件配置", "habitat-capacity": "查看容量", "allocate": "分配磁盘",
        "resume-allocation": "继续原分配", "configure-habitat": "修改硬件", "start": "开机",
        "stop": "关机", "resume-habitat": "恢复因磁盘写满而暂停的虚拟机",
        "snapshot": "保存磁盘快照", "restore": "用快照覆盖磁盘",
        "migrate-ports": "迁移端口", "release-ports": "释放端口", "preview-deployment": "预览部署",
        "migrate-deployment": "迁移部署", "rollback-deployment": "回滚部署",
    },
    "Resources · 资源": {
        "resources": "资源概览", "check-resources": "检查资源", "measure-resources": "测量资源",
        "observe-resources": "导入观测证据", "resource-operation-id": "生成资源操作编号",
        "resource-history": "浏览历史", "compact-resources": "压缩历史",
        "recover-ledger-capacity": "校验归档并恢复账本容量",
        "preview-resource-deletion": "预览历史删除", "delete-resource-history": "永久删除指定历史",
    },
    "Recovery · 恢复": {
        "profile-doctor": "离线检查配置", "profile-migrate": "迁移旧模型配置",
        "profile-repair": "清除损坏的压缩配置", "profile-rollback": "还原原始配置",
        "recovery-status": "查看备份状态", "recovery-export-metadata": "导出控制元数据",
        "recovery-lookup": "导出回执", "recovery-stage": "验证并暂存只读归档",
        "recovery-view": "检查只读归档",
    },
    "Standalone registry · 独立注册表": {
        "registry.init": "初始化注册表", "registry.create": "注册成员", "registry.read": "查看元数据",
        "registry.activate": "首次活动", "registry.lookup": "查询原操作",
    },
    "Standalone agent · 独立大脑": {
        "agent.init": "初始化大脑与独立工作区", "agent.login": "关联 Codex 登录", "agent.logout": "解除关联",
        "agent.status": "查看关联状态", "agent.models": "查询模型", "agent.probe": "发送模型测试请求",
        "agent.read": "读取大脑状态", "agent.events": "查看事件", "agent.run": "提交大脑任务",
        "agent.resume": "恢复大脑任务", "agent.interrupt": "中断大脑任务",
    },
}
READS = frozenset("""
    status read events lookup-brain lookup connections key-status request-status compaction-status
    habitat habitat-capacity preview-deployment resources check-resources resource-operation-id
    resource-history preview-resource-deletion recovery-status recovery-lookup recovery-view profile-doctor
    registry.read registry.lookup agent.status agent.events agent.read
""".split())
DANGEROUS = frozenset("""
    remove restore snapshot logout remove-api-key delete-resource-history release-ports rotate-model
    migrate-deployment rollback-deployment compact-resources recover-ledger-capacity agent.logout
""".split())
PROFILE_CHANGES = {"profile-migrate", "profile-repair", "profile-rollback"}
ORIGINAL_ID = {"registry.lookup", "lookup", "lookup-brain", "recovery-lookup", "resume-allocation"}
SHARED = {"socket": "/run/reef-access/core/control.sock", "socket_mode": "0660",
          "account_socket": "/run/reef-access/accounts.sock"}


@dataclass(frozen=True)
class Command:
    family: str
    name: str
    label: str
    fields: tuple[argparse.Action, ...]
    help: str


def _commands():
    parsers = {key: next(a for a in parser()._actions if a.dest == "action")
               for key, (_, parser, _) in PROGRAMS.items()}
    operations = {}
    for group in GROUPS.values():
        for action, label in group.items():
            prefix, _, name = action.rpartition(".")
            family = prefix or "core"
            cli = parsers[family]
            help_text = next((a.help for a in cli._choices_actions if a.dest == name), "")
            fields = tuple(field for field in cli.choices[name]._actions if field.dest not in {"help", "stdin"})
            operations[action] = Command(family, name, label, fields, help_text)
    return operations


COMMANDS = _commands()


def _require_operator():
    if sys.platform != "linux" or os.getuid() == 0 or os.getuid() != os.geteuid():
        raise ValueError("Use the non-root Linux account that owns Core.")


def build_arguments(profile, action, values, secret):
    """Validate the typed form. Keep private text on a pipe, including the API key."""
    _require_operator()
    if not str(profile).strip() or action not in COMMANDS:
        raise ValueError("Select a private profile and a local operation.")
    root = Path(profile).expanduser().absolute()
    if root.resolve() != root or root.is_symlink() or (
            root.exists() and (not root.is_dir() or root.stat().st_uid != os.getuid())):
        raise ValueError("Select your own unredirected profile.")
    operation = COMMANDS[action]
    fields = operation.fields
    if set(values) - {f.dest for f in fields}:
        raise ValueError("Unknown field")
    args = [f"--root={root}", operation.name]
    for field in fields:
        value = values.get(field.dest, "")
        if field.nargs == 0:
            if field.required and not value:
                raise ValueError(f"Required · 必填 — {field.dest}")
            if value:
                args.append(field.option_strings[0])
            continue
        if not value.strip():
            if field.required:
                raise ValueError(f"Required · 必填 — {field.dest}")
            continue
        items = value.splitlines() if isinstance(field, argparse._AppendAction) else [value]
        for item in items:
            if field.dest not in {"objective", "note"}:
                item = item.strip()
            if not item:
                continue
            if field.type:
                try:
                    field.type(item)
                except (ValueError, argparse.ArgumentTypeError) as error:
                    raise ValueError(f"Check · 检查 — {field.dest}") from error
            if field.choices and item not in field.choices:
                raise ValueError(f"Invalid choice — {field.dest}")
            if field.option_strings:
                args.append(f"{field.option_strings[0]}={item}")
            elif item.startswith("-"):
                raise ValueError("Invalid provider")
            else:
                args.append(item)
    if secret:
        if action not in {"set-api-key", "login"} or str(values.get("service", "")).strip() == "codex":
            raise ValueError("This operation does not accept API keys.")
        if len(secret) > 16384 or any(c in secret for c in "\r\n\0"):
            raise ValueError("Enter a single API key.")
        args.append("--stdin")
    elif action == "set-api-key":
        raise ValueError("API key required · 需要密钥")
    # Validate mutually exclusive groups and types with the same parser as the CLI.
    parser = PROGRAMS[operation.family][1]()

    def invalid(reason):
        raise ValueError(reason)

    parser.error = invalid
    for child in next(a.choices for a in parser._actions if a.dest == "action").values():
        child.error = invalid
    parser.parse_args(args)
    return args


def worker_command():
    return [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--worker"]


def start_worker(args, secret, *, action=None):
    selected = action or args[1]
    if selected not in COMMANDS or args[1] != COMMANDS[selected].name:
        raise ValueError("Invalid local operation")
    message = [args[0], selected, *args[2:]]
    child = subprocess.Popen(worker_command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        child.stdin.write(json.dumps(message).encode("ascii") + b"\n" + secret.encode("utf-8"))
        child.stdin.close()
        child.stdin = None
    except OSError:
        child.wait()
        raise
    return child


def _worker():
    _require_operator()
    args = json.loads(sys.stdin.readline())
    if not isinstance(args, list) or len(args) < 2 or args[1] not in COMMANDS:
        raise ValueError("Invalid local operation")
    command = COMMANDS[args[1]]
    sys.argv[1:] = [args[0], command.name, *args[2:]]
    runpy.run_module(PROGRAMS[command.family][0], run_name="__main__", alter_sys=True)


class Maintenance:
    """A single operator process per window. A missing reply never causes a retry."""

    def __init__(self, window, profile):
        import tkinter as tk
        from tkinter import ttk
        from tkinter.scrolledtext import ScrolledText

        self.window = window
        self.running = None
        self.worker = None
        self.results = queue.SimpleQueue()
        self.family = "core"
        self.profiles = {}
        self.profile = tk.StringVar(window, str(profile or ""))
        self.secret = tk.StringVar(window)
        self.search = tk.StringVar(window)
        self.status = tk.StringVar(window, "Ready · 就绪")
        self.action = None
        window.title("REEF  /  Linux maintenance · 本机维护")
        window.geometry("1040x770")
        window.minsize(740, 500)
        window.protocol("WM_DELETE_WINDOW", self.close)
        window.columnconfigure(1, weight=1)
        window.rowconfigure(1, weight=1)
        top = ttk.Frame(window, padding=12)
        top.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.profile_label = ttk.Label(top, text=PROGRAMS[self.family][2])
        self.profile_label.pack(side="left")
        ttk.Entry(top, textvariable=self.profile).pack(side="left", padx=10, fill="x", expand=True)
        ttk.Button(top, text="Browse · 选择", command=lambda: self.browse(self.profile, True)).pack(side="right")
        left = ttk.Frame(window, padding=(12, 0, 0, 12))
        left.grid(row=1, column=0, sticky="ns")
        ttk.Label(left, text="Find operation · 搜索命令").pack(anchor="w")
        ttk.Entry(left, textvariable=self.search).pack(fill="x", pady=(3, 8))
        bar = ttk.Scrollbar(left)
        bar.pack(side="right", fill="y")
        self.listing = ttk.Treeview(left, show="tree", selectmode="browse", yscrollcommand=bar.set)
        self.listing.column("#0", width=250, minwidth=150)
        self.listing.pack(fill="both", expand=True)
        bar.config(command=self.listing.yview)
        self.search.trace_add("write", self.populate)
        self.listing.bind("<<TreeviewSelect>>", self.pick)
        self.populate()
        panel = ttk.Frame(window, padding=(16, 0, 12, 12))
        panel.grid(row=1, column=1, sticky="nsew")
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(2, weight=3)
        panel.rowconfigure(5, weight=2)
        self.title = ttk.Label(panel, font=("TkDefaultFont", 14, "bold"))
        self.title.grid(row=0, column=0, sticky="ew")
        self.describe = ttk.Label(panel, wraplength=580, justify="left")
        self.describe.grid(row=1, column=0, sticky="ew", pady=(5, 10))
        frame = ttk.Frame(panel)
        frame.grid(row=2, column=0, sticky="nsew")
        self.canvas = tk.Canvas(frame, highlightthickness=0, width=1, height=220)
        scrolling = ttk.Scrollbar(frame, command=self.canvas.yview)
        scrolling.pack(side="right", fill="y")
        self.canvas.configure(yscrollcommand=scrolling.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.fields = ttk.Frame(self.canvas, padding=(4, 6))
        self.fields.columnconfigure(1, weight=1)
        box = self.canvas.create_window((0, 0), anchor="nw", window=self.fields)
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(box, width=e.width))
        self.fields.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        controls = ttk.Frame(panel)
        controls.grid(row=3, column=0, sticky="ew", pady=10)
        self.submit = ttk.Button(controls, command=self.execute)
        self.submit.pack(side="right")
        self.stop = ttk.Button(controls, text="Stop service · 关闭服务", command=self.stop_service, state="disabled")
        self.stop.pack(side="right", padx=6)
        ttk.Button(controls, text="Clear · 清空结果", command=lambda: self.write("")).pack(side="left")
        ttk.Label(panel, textvariable=self.status, wraplength=600).grid(row=4, column=0, sticky="ew")
        self.output = ScrolledText(panel, font="TkFixedFont", width=1, height=9, wrap="word", state="disabled")
        self.output.grid(row=5, column=0, sticky="nsew", pady=(6, 0))
        self.write("Run as the Core owner. Stop the service before exclusive maintenance.\n"
                   "Use lookup with the original operation ID after an unknown result.\n"
                   "请使用运行 Core 的 Linux 账户。独占维护前先停止服务。结果不明时请用原编号查询。")
        self.listing.selection_set("status")
        self.select("status")

    def populate(self, *_):
        self.listing.delete(*self.listing.get_children())
        needle = self.search.get().strip().casefold()
        for group, commands in GROUPS.items():
            matches = {k: v for k, v in commands.items() if needle in f"{group} {k} {v}".casefold()}
            if matches:
                parent = self.listing.insert("", "end", text=group, open=True)
                for command, label in matches.items():
                    self.listing.insert(parent, "end", iid=command, text=f"{label}  ·  {command}")

    def pick(self, _):
        selected = self.listing.selection()
        if selected and selected[0] in COMMANDS and self.action != selected[0]:
            self.select(selected[0])

    def select(self, action):
        import tkinter as tk
        from tkinter import ttk

        self.secret.set("")
        for widget in self.fields.winfo_children():
            widget.destroy()
        self.values = {}
        self.multiline = {}
        self.action = action
        operation = COMMANDS[action]
        if operation.family != self.family:
            self.profiles[self.family] = self.profile.get()
            self.family = operation.family
            self.profile_label.configure(text=PROGRAMS[self.family][2])
            self.profile.set(self.profiles.get(self.family, ""))
            self.write("")
        self.title.configure(text=f"{operation.label}  /  {action}")
        self.describe.configure(text=operation.help or PROGRAMS[self.family][2])
        self.submit.configure(text="Read · 查询" if action in READS else "Review · 检查并执行")
        row = 0
        if action == "serve":
            ttk.Button(self.fields, text="Use installed multi-user sockets · 使用已安装的多用户接入配置",
                       command=self.shared).grid(row=row, column=0, columnspan=3, sticky="w", pady=4)
            row += 1
        for field in operation.fields:
            key = field.dest
            flag = field.nargs == 0
            default = "" if field.default is None or isinstance(field.default, list) else str(field.default)
            value = tk.BooleanVar(self.window, False) if flag else tk.StringVar(self.window, default)
            self.values[key] = value
            label = field.option_strings[0].lstrip("-") if field.option_strings else key
            if field.required:
                label += " *"
            ttk.Label(self.fields, text=label).grid(row=row, column=0, sticky="nw", padx=(0, 10), pady=5)
            if flag:
                widget = ttk.Checkbutton(self.fields, variable=value)
            elif field.choices:
                choices = list(field.choices)
                if not field.required:
                    choices.insert(0, "")
                widget = ttk.Combobox(self.fields, textvariable=value, values=choices, state="readonly")
            elif key in {"objective", "note"} or isinstance(field, argparse._AppendAction):
                widget = tk.Text(self.fields, width=10, height=3, wrap="word", undo=False)
                widget.insert("1.0", default)
                self.multiline[key] = widget
            else:
                widget = ttk.Entry(self.fields, textvariable=value, width=10)
            widget.grid(row=row, column=1, sticky="ew", pady=3)
            if field.type is Path or key == "qemu_binary":
                directory = key in {"bundle", "destination", "subscription_evidence_dir", "workspace"}
                ttk.Button(self.fields, text="…", width=4, command=lambda v=value, d=directory: self.browse(v, d)
                           ).grid(row=row, column=2)
            if key == "operation_id" and action not in ORIGINAL_ID:
                ttk.Button(self.fields, text="New · 新建", command=lambda v=value: v.set(secrets.token_hex(16))
                           ).grid(row=row, column=2, padx=3)
            hint = "One per line · 每行一个" if isinstance(field, argparse._AppendAction) else field.help
            if hint and hint != argparse.SUPPRESS:
                row += 1
                ttk.Label(self.fields, text=hint, wraplength=460, foreground="#455468").grid(
                    row=row, column=0, columnspan=3, sticky="w", pady=(0, 4))
            row += 1
        if action in {"set-api-key", "login"}:
            ttk.Label(self.fields, text="API key · 密钥").grid(row=row, column=0, sticky="w", pady=5)
            ttk.Entry(self.fields, textvariable=self.secret, show="•", exportselection=False).grid(
                row=row, column=1, sticky="ew")
        self.canvas.yview_moveto(0)

    def shared(self):
        for key, value in SHARED.items():
            self.values[key].set(value)

    def browse(self, value, directory):
        from tkinter import filedialog
        picked = (filedialog.askdirectory if directory else filedialog.askopenfilename)(parent=self.window)
        if picked:
            value.set(picked)

    def write(self, message):
        self.output.configure(state="normal")
        self.output.delete("1.0", "end")
        self.output.insert("1.0", message)
        self.output.configure(state="disabled")

    def execute(self):
        from tkinter import messagebox, simpledialog

        if self.running:
            return
        action = self.action
        values = {key: value.get() for key, value in self.values.items()}
        for key, widget in self.multiline.items():
            values[key] = widget.get("1.0", "end-1c")
        secret = self.secret.get()
        self.secret.set("")
        try:
            args = build_arguments(self.profile.get(), action, values, secret)
        except (ValueError, OSError) as error:
            messagebox.showerror("Check input · 检查输入", str(error), parent=self.window)
            return
        title = f"{COMMANDS[action].label}  /  {action}"
        review = "\n".join(a for a in args if not a.startswith(("--objective=", "--note=", "--stdin")))
        if action in {"agent.probe", "agent.run", "agent.resume", "run", "resume"}:
            review += "\nMay send requests to the configured model and incur charges.\n可能调用模型并产生费用。"
        preview = action in PROFILE_CHANGES and "--apply" not in args
        if action in DANGEROUS or action in PROFILE_CHANGES and not preview:
            confirm = simpledialog.askstring(title, f"{review}\n\nThis can discard data or access.\n"
                f"可能造成数据或访问权限丢失。\nType · 输入  {action}", parent=self.window)
            if confirm != action:
                return
        elif not preview and action not in READS and not messagebox.askokcancel(
                title, f"{review}\n\nProceed on this Linux host? · 在此主机上执行？", parent=self.window):
            return
        self.running = action
        self.submit.state(["disabled"])
        self.status.set(f"Running · 执行中  /  {action}  {values.get('operation_id', '')}")
        self.write(review)
        threading.Thread(target=self._run, args=(action, args, secret), daemon=True).start()
        self.window.after(100, self.poll)

    def _run(self, action, args, secret):
        try:
            self.worker = start_worker(args, secret, action=action)
            secret = None
            stdout, _ = self.worker.communicate()
            self.results.put(json.loads(stdout))
        except (ValueError, OSError):
            self.results.put({"status": "unknown", "reason": "missing_operator_reply"})

    def poll(self):
        try:
            result = self.results.get_nowait()
        except queue.Empty:
            if self.worker and self.running == "serve":
                self.stop.state(["!disabled"])
            self.window.after(150, self.poll)
            return
        self.stop.state(["disabled"])
        self.submit.state(["!disabled"])
        self.status.set(self.status.get().replace("Running · 执行中", result.get("status", "unknown")))
        self.write(json.dumps(result, ensure_ascii=False, indent=2))
        self.running = self.worker = None

    def stop_service(self):
        from tkinter import messagebox
        if self.running == "serve" and self.worker and messagebox.askokcancel(
                "Core", "Stop this service for all users? · 为所有用户停止此服务？", parent=self.window):
            self.worker.terminate()

    def close(self):
        from tkinter import messagebox
        if self.running:
            messagebox.showinfo("Core", "Wait for completion or stop the service you started here.\n"
                                "请等待当前操作结束或先停止此窗口启动的服务。", parent=self.window)
            return
        self.window.destroy()


def main():
    if sys.argv[1:] == ["--worker"]:
        return _worker()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path)
    options = parser.parse_args()
    try:
        _require_operator()
        import tkinter as tk
    except (ImportError, ValueError) as error:
        parser.error(str(error))
    try:
        root = tk.Tk()
    except tk.TclError:
        parser.error("Run this on the Linux desktop with Python Tk and a working display.")
    Maintenance(root, options.root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
