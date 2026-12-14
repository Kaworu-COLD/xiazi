"""Request admission checks for the local app and trusted public proxy."""

import unittest
from email.message import Message

from web_access import RequestPolicy


def headers(*pairs):
    result = Message()
    for name, value in pairs:
        result[name] = value
    return result


class ProxyAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.policy = RequestPolicy(["https://xiazi.example"])
        self.public_headers = headers(("Host", "xiazi.example"),
                                      ("Origin", "https://xiazi.example"))

    def test_external_client_requires_one_matching_proxy_token(self):
        token = "a" * 64
        self.assertEqual(self.policy.check(self.public_headers, 8778, token, "198.51.100.4"),
                         "A trusted HTTPS proxy is required.")
        valid = headers(("Host", "xiazi.example"), ("Origin", "https://xiazi.example"),
                        ("X-Xiazi-Proxy-Token", token))
        self.assertIsNone(self.policy.check(valid, 8778, token, "198.51.100.4"))
        invalid = headers(("Host", "xiazi.example"), ("Origin", "https://xiazi.example"),
                          ("X-Xiazi-Proxy-Token", "wrong"))
        self.assertEqual(self.policy.check(invalid, 8778, token, "198.51.100.4"),
                         "A trusted HTTPS proxy is required.")

    def test_duplicate_tokens_are_rejected_and_loopback_health_checks_work(self):
        token = "b" * 64
        duplicate = headers(("Host", "xiazi.example"), ("Origin", "https://xiazi.example"),
                            ("X-Xiazi-Proxy-Token", token), ("X-Xiazi-Proxy-Token", token))
        self.assertEqual(self.policy.check(duplicate, 8778, token, "198.51.100.4"),
                         "A trusted HTTPS proxy is required.")
        self.assertIsNone(self.policy.check(self.public_headers, 8778, token, "127.0.0.1"))
        self.assertIsNone(self.policy.check(self.public_headers, 8778, token, "::1"))


if __name__ == "__main__":
    unittest.main()
