"""Offline controls for admission of the single SSH reverse relay."""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch


HERE = (Path(__file__).resolve().parents[4] / "experiments/legacy/g4_cognition")
sys.path.insert(0, str(HERE.parents[1] / "support/g2c"))
import experiments.legacy.g4_cognition.revision_witness as witness


class RelayAdmission(unittest.TestCase):
    port = 44331
    chain = [{"pid": 20, "comm": "python3"}, {"pid": 10, "comm": "sshd-session"}]
    listen = dict(local=["127.0.0.1", port], peer=["0.0.0.0", 0], state="0A", socket_inode=4)
    accepted = dict(local=["127.0.0.1", port], peer=["127.0.0.1", 45001], state="01", socket_inode=5)
    client = dict(local=accepted["peer"], peer=accepted["local"], state="01", socket_inode=6)

    def test_exact_reverse_forward_and_ancestor(self):
        with patch.object(witness, "socket_fds", return_value={"4": 6}):
            bound = witness.bind_relay(self.port, [self.listen, self.accepted, self.client],
                                       [self.listen, self.accepted], self.chain)
        self.assertEqual(bound["owners"], [{"identity": self.chain[0], "socket_fds": {"4": 6}}])

    def test_foreign_client_additional_listener_or_mismatched_tuple(self):
        for sock, extra, fd in ((self.client, [], 99), (self.client, [self.listen], 6),
                                (dict(self.client, local=["127.0.0.1", 45002]), [], 6)):
            with self.subTest(sock=sock, extra=extra, fd=fd), self.assertRaises(RuntimeError):
                with patch.object(witness, "socket_fds", return_value={"4": fd}):
                    witness.bind_relay(self.port, [self.listen, self.accepted, sock],
                                       [self.listen, self.accepted, *extra], self.chain)

    def test_plain_ssh_still_uses_the_original_strict_binding(self):
        with patch.object(witness.original, "bind_setup", return_value="original") as original:
            self.assertEqual(witness.bind_setup("tuple"), "original")
            original.assert_called_once_with("tuple")


if __name__ == "__main__":
    unittest.main()
