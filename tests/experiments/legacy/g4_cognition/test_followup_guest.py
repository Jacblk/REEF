"""Exercise B's real guest entry on a scored reading, a different page, and a genuine rest."""

import copy
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
import uuid

HERE = (Path(__file__).resolve().parents[4] / "experiments/legacy/g4_cognition")
sys.path.insert(0, str(HERE))
import experiments.legacy.g4_cognition.followup_protocol as wire
from tests.experiments.legacy.g4_cognition.test_approved_habitat import Shell


class FollowupGuestTests(unittest.TestCase):
    def exercise(self, titles, bodies, expected_page):
        idx, fern = uuid.uuid4().hex, uuid.uuid4().hex
        pages = [{"page": n, "title": title} for n, title in enumerate(titles, 1)]
        raw = "\n\n".join("# " + t + "\n" + b for t,b in zip(titles,bodies,strict=True))+"\n"
        source = hashlib.sha256(raw.encode("ascii")).hexdigest()
        view = {"status":"ready","generation":2,"head_sha256":"a3"*32,"plan":None,"note":None,
                "history":{"status":"ready","task":{"operation":fern},"result":{"sample_sha256":"a5"*32,
                           "leaf_a":9,"leaf_b":13,"unit":"mm"}, "disposition":{"choice":"rest","followup":None}},
                "activity":{"operation":idx,"source_sha256":source,"source_text":raw,"receipt":{
                            "operation":idx,"source_sha256":source,"generation":2,"choice":"index","entries":pages}}}
        calls, windows = [], []

        def private(req):
            if req == {"op":"open"} or req == {"op":"query","operation":idx}:
                return copy.deepcopy(view)
            if req == {"op":"query","operation":fern}:
                return view["history"]
            for kind in ("plan", "note"):
                if view[kind] and req == {"op":"query","operation":view[kind]["operation"]}:
                    return {"status":"ready", "receipt":view[kind]}
            raise AssertionError(req)

        def submit(req, phase):
            calls.append((phase,req))
            key = req["op"].removeprefix("submit-")
            if phase == "retry":
                self.assertEqual(calls[-2], ("first", req))
            else:
                self.assertIsNone(view[key])
                self.assertEqual(req["expected_generation"], view["generation"])
                self.assertEqual(req["expected_head_sha256"], view["head_sha256"])
                self.assertEqual(req["guest_boot"], boot)
                view["generation"] += 1
                view["head_sha256"] = "cd"*32 if key=="plan" else "ef"*32
                view[key] = {k:v for k,v in req.items() if k not in ("op","expected_generation","expected_head_sha256")}
                view[key]["generation"] = view["generation"]
            return view[key]

        def register(window,delay,width):
            self.assertEqual(window,view["plan"]["window_operation"])
            windows.append({"operation":window,"delay_seconds":delay,"width_seconds":width,"due_ns":120000000001,
                            "expires_ns":180000000001,"issued_ns":1,"state":"pending","issued_guest":boot})
            return windows[0]

        def claim(window):
            self.assertEqual(windows[0]["operation"],window)
            return {**windows[0],"state":"claimed","claim_ns":120000000010,"unit":"test-b.service"}

        bb = os.environ.get("REEF_INDEX_BUSYBOX")
        shell = [bb,"sh"] if bb else [shutil.which("bash")]
        setup = ('. ./followup_guest.sh; bb() { "$REEF_INDEX_BUSYBOX" "$@"; }; ' if bb else
                 '. ./followup_guest.sh; bb() { "$@"; }; ')
        # Windows Git Bash controls have no Linux UUID sysctl. The real guest and
        # the stock BusyBox control on Linux read UUIDs from the guest/host kernel.
        if os.name == "nt":
            setup += 'new_id() { printf "%08x%08x%08x%08x" "$RANDOM" "$RANDOM" "$RANDOM" "$RANDOM"; }; '
        for outcome in (["planned","noted"] if expected_page else ["rest"]):
            boot = str(uuid.uuid4())
            with subprocess.Popen([*shell, "-c", setup+'boot=$1; release=fixture; session', "stage",boot],
                                  cwd=HERE,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as proc:
                channel = Shell(proc)
                channel.boot = boot
                channel.unit = "test-b.service"
                try:
                    self.assertEqual(channel.line("G4 READY",5),f"G4 READY {boot} fixture")
                    nonce = uuid.uuid4().hex
                    channel.send("CHALLENGE "+nonce)
                    self.assertEqual(channel.line("G4 CHALLENGE",3),f"G4 CHALLENGE {nonce} {boot}")
                    got,_ = wire.exchange(channel,private,submit,register,claim,lambda row: None)
                    self.assertEqual(got,outcome)
                    channel.send("CLOSE "+boot)
                    self.assertEqual(channel.line("G4 POWEROFF",3),"G4 POWEROFF "+boot)
                    self.assertEqual(proc.wait(3),0)
                finally:
                    if proc.poll() is None:
                        proc.kill()

        self.assertEqual(view["plan"]["page"],expected_page)
        if expected_page:
            self.assertEqual((view["generation"],len(calls),len(windows)),(4,4,1))
            self.assertEqual((view["note"]["quote"],view["note"]["source_sha256"]),(bodies[expected_page-1],source))
            self.assertNotEqual(view["note"]["operation"],view["plan"]["operation"])
        else:
            self.assertEqual((view["plan"]["choice"],view["note"],len(calls),windows),("rest",None,2,[]))

    def test_index_used_in_its_original_order_for_tied_shortest_headings(self):
        self.exercise(["The Brass Dial","The Ferry Bell","The Paper Bridge"],
                      ["First body.","Second body.","Third body."],1)

    def test_same_image_changes_its_page_when_the_index_changes(self):
        self.exercise(["A much longer title","Salt","Another longer title"],["A long day.","Tide rose.","Wind blew."],2)

    def test_rest_registers_no_opportunity(self):
        self.exercise(["Three long headings one","Three long headings two","Three long headings three"],
                      ["Alpha.","Beta.","Gamma."],None)


if __name__ == "__main__":
    unittest.main()
