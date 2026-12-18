import type { ChatMessage } from "../../types/reef";

/**
 * One filtered watch for the open conversation.
 *
 * Zulip's web and mobile clients share one event queue: a cursor for new
 * messages, and a slower refresh for everything else. This module is that
 * filter for the desktop. History is the live cursor. The directory, invitations,
 * and group roster share one slower beat on the same clock.
 */
export const HISTORY_BEAT_MS = 1000;
export const DIRECTORY_BEAT_MS = 5000;

export const LOCAL_MESSAGE_PREFIX = "local:";

const WRITING = new Set(["admitted", "running", "dispatching"]);

export function beatDue(now: number, last: number, every: number): boolean {
  return now - last >= every;
}

export function localMessageId(operationId: string): string {
  return LOCAL_MESSAGE_PREFIX + operationId;
}

export function isLocalMessage(message: { message_id: string }): boolean {
  return message.message_id.startsWith(LOCAL_MESSAGE_PREFIX);
}

export function outgoingMessage(
  conversationId: string,
  operationId: string,
  body: string,
  authorId: string,
): ChatMessage {
  const accepted = Date.now() * 1_000_000;
  return {
    message_id: localMessageId(operationId),
    conversation_id: conversationId,
    author_id: authorId,
    body,
    accepted_ns: accepted,
    expires_ns: accepted + 1,
    retention_saved: false,
  };
}

export function replyInProgress(messages: Array<Pick<ChatMessage, "wake" | "wakes">>): boolean {
  return messages.some((message) => {
    const wakes = message.wakes ?? (message.wake ? [message.wake] : []);
    return wakes.some((wake) => WRITING.has(wake.activity_state ?? wake.state));
  });
}

function sameAuthor(local: ChatMessage, saved: ChatMessage, humanId: string): boolean {
  if (local.author_id && local.author_id === saved.author_id) return true;
  return saved.author_id === humanId && (!local.author_id || local.author_id === humanId);
}

/** Replace a local line with the stored copy once history contains that send. */
export function mergeHistory(
  server: ChatMessage[],
  previous: ChatMessage[],
  humanId: string,
  older: boolean,
): ChatMessage[] {
  if (older) {
    const kept = previous.filter((message) => !isLocalMessage(message));
    const seen = new Set(kept.map((message) => message.message_id));
    return [...server.filter((message) => !seen.has(message.message_id)), ...kept];
  }
  const known = new Set(previous.filter((message) => !isLocalMessage(message)).map((message) => message.message_id));
  const fresh = server.filter((message) => !known.has(message.message_id));
  const echoed = new Set<string>();
  const pending = previous.filter((message) => {
    if (!isLocalMessage(message)) return false;
    const match = fresh.find((saved) =>
      !echoed.has(saved.message_id) && saved.body === message.body && sameAuthor(message, saved, humanId));
    if (!match) return true;
    echoed.add(match.message_id);
    return false;
  });
  return [...server, ...pending];
}
