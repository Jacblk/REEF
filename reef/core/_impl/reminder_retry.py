"""One delivery failure summary per original reminder episode."""


def ensure(db):
    db.execute("""CREATE TABLE IF NOT EXISTS reminder_retries (
        kind TEXT NOT NULL, original_id TEXT NOT NULL, ready_ns INTEGER NOT NULL,
        failures INTEGER NOT NULL, first_ns INTEGER NOT NULL, last_ns INTEGER NOT NULL,
        next_ns INTEGER NOT NULL, PRIMARY KEY(kind, original_id, ready_ns))""")


def previous(db, episode):
    return db.execute("SELECT failures,next_ns FROM reminder_retries "
                      "WHERE kind=? AND original_id=? AND ready_ns=?", episode).fetchone()


def failed(db, episode, now):
    row = previous(db, episode)
    count = row["failures"] + 1 if row else 1
    delay = min(60, 2 ** min(count, 6)) * 60 * 10**9
    db.execute("""INSERT INTO reminder_retries VALUES (?,?,?,?,?,?,?)
        ON CONFLICT(kind,original_id,ready_ns) DO UPDATE SET
        failures=excluded.failures,last_ns=excluded.last_ns,next_ns=excluded.next_ns""",
        (*episode, count, now, now, now + delay))
    return count


class RetrySummary:
    def __init__(self):
        self.pending = self.failures = self.uncertain = 0

    def waiting(self, db, episode, now):
        row = previous(db, episode)
        if row and row["next_ns"] > now:
            self.record(row["failures"])
            return True
        return False

    def record(self, failures):
        self.pending += 1
        self.failures += failures

    def first_failure(self, db, episode, now):
        count = failed(db, episode, now)
        self.record(count)
        return count == 1

    def view(self):
        return {"retry_pending_count": self.pending, "delivery_failure_count": self.failures,
                "delivery_uncertain_count": self.uncertain}
