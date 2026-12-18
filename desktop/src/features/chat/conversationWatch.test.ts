import { expect, it } from "vitest";
import type { ChatMessage } from "../../types/reef";
import {
  DIRECTORY_BEAT_MS,
  HISTORY_BEAT_MS,
  beatDue,
  isLocalMessage,
  mergeHistory,
  outgoingMessage,
  replyInProgress,
} from "./conversationWatch";

const room = "c".repeat(32);
const human = "a".repeat(32);
const member = "b".repeat(32);

function message(id: string, body: string, author = human): ChatMessage {
  return {
    message_id: id,
    conversation_id: room,
    author_id: author,
    body,
    accepted_ns: 1,
    expires_ns: 2,
  };
}

it("draws one local line per send and retires it when history stores that copy", () => {
  const local = outgoingMessage(room, "d".repeat(32), "Hello", human);
  expect(isLocalMessage(local)).toBe(true);
  expect(local.retention_saved).toBe(false);
  const stored = message("e".repeat(32), "Hello");
  const older = message("f".repeat(32), "Hello");
  expect(mergeHistory([older, stored], [older, local], human, false).map((item) => item.message_id))
    .toEqual([older.message_id, stored.message_id]);
  const again = outgoingMessage(room, "1".repeat(32), "Hello", human);
  expect(mergeHistory([older, stored], [older, stored, again], human, false).map((item) => item.message_id))
    .toEqual([older.message_id, stored.message_id, again.message_id]);
});

it("keeps the local line when history has not stored it yet", () => {
  const local = outgoingMessage(room, "d".repeat(32), "Still sending", human);
  const prior = message("e".repeat(32), "Earlier");
  expect(mergeHistory([prior], [prior, local], human, false).at(-1)?.message_id).toBe(local.message_id);
});

it("shows a reply in progress only while the wake is writing", () => {
  const waiting = message("e".repeat(32), "Hi");
  waiting.wake = { member_id: member, state: "pending" };
  const writing = message("f".repeat(32), "Hi");
  writing.wake = { member_id: member, state: "admitted" };
  expect(replyInProgress([waiting])).toBe(false);
  expect(replyInProgress([writing])).toBe(true);
  expect(replyInProgress([])).toBe(false);
});

it("checks history every second and the directory every five", () => {
  expect(HISTORY_BEAT_MS).toBe(1000);
  expect(DIRECTORY_BEAT_MS).toBe(5000);
  expect(beatDue(5000, 0, DIRECTORY_BEAT_MS)).toBe(true);
  expect(beatDue(4999, 0, DIRECTORY_BEAT_MS)).toBe(false);
  expect(beatDue(1000, 0, HISTORY_BEAT_MS)).toBe(true);
});
