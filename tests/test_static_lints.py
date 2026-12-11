#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""java-web 규칙 팩 검사"""

import sys
import unittest
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from procodewave.analyzers.java_web.lints import lint_runtime_and_security


class TestStaticRuntimeLints(unittest.TestCase):
    def test_detects_runtime_risks(self):
        diff = """diff --git a/app/src/main/java/com/example/search/SearchDaoImpl.java b/app/src/main/java/com/example/search/SearchDaoImpl.java
--- a/app/src/main/java/com/example/search/SearchDaoImpl.java
+++ b/app/src/main/java/com/example/search/SearchDaoImpl.java
@@ -2250,6 +2250,12 @@
+        String parentId = item.fields() != null ? (String) item.fields().get("_parent") : null;
+        if (storedFilePath == null) {
+            return null;
+        }
"""
        runtime_warnings, security_warnings = lint_runtime_and_security(diff)
        types = {w["type"] for w in runtime_warnings}
        self.assertIn("ES_HIT_FIELDS_STRING_CAST", types)
        self.assertIn("NULL_ONLY_CHECK_ON_STRING_FIELD", types)
        self.assertEqual(security_warnings, [])

    def test_ignores_comments_and_test_files(self):
        diff = """diff --git a/src/test/java/com/example/SampleTest.java b/src/test/java/com/example/SampleTest.java
--- a/src/test/java/com/example/SampleTest.java
+++ b/src/test/java/com/example/SampleTest.java
@@ -10,0 +10,2 @@
+        String parentId = (String) item.fields().get("_parent");
+        if (storedFilePath == null) { return null; }
diff --git a/src/main/java/com/example/MainDao.java b/src/main/java/com/example/MainDao.java
--- a/src/main/java/com/example/MainDao.java
+++ b/src/main/java/com/example/MainDao.java
@@ -20,0 +20,2 @@
+// String x = (String) item.fields().get("_parent");
+        if (StringUtils.isBlank(storedFilePath)) { return null; }
"""
        runtime_warnings, _ = lint_runtime_and_security(diff)
        self.assertEqual(runtime_warnings, [])


if __name__ == "__main__":
    unittest.main()
