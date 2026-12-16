import { useApp } from "../../state/AppContext";
import { Field, Label, control } from "../../components/ui/Field";

export interface Contact { member_id: string; name: string }

export function ContactField({ contacts, value, onChange }: {
  contacts: Contact[]; value: string; onChange: (s: string) => void;
}) {
  const { lang } = useApp();
  const zh = lang === "zh";
  return <div className="min-w-0 space-y-2">
    <Label title={zh ? "选择联系人" : "Choose a contact"}>
      <select className={control} value={contacts.some(m => m.member_id === value) ? value : ""}
        onChange={e => onChange(e.target.value)}>
        <option value="">{zh ? "使用下方 ID" : "Enter an ID below"}</option>
        {contacts.map(m => <option key={m.member_id} value={m.member_id}>{m.name}</option>)}
      </select>
    </Label>
    <Field label={zh ? "人类或 AI 的完整 ID" : "Full human or AI ID"} value={value}
      onValue={text => onChange(text.trim().toLowerCase())} spellCheck={false} placeholder={zh ? "32 位 ID" : "32-character ID"} />
  </div>;
}
