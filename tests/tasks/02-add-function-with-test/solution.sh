cat >> text_utils.py <<'E'


def slugify(title):
    import re
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
E
printf 'import unittest\nfrom text_utils import slugify\n\n\nclass T(unittest.TestCase):\n    def test(self):\n        self.assertEqual(slugify("A b"), "a-b")\n' > test_text_utils.py
