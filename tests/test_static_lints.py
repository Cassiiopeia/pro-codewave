#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for static_analyzer runtime lints preventing downstream/sibling regressions."""

import sys
import unittest
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from procodewave.static_analyzer import lint_runtime_and_security


class TestStaticRuntimeLints(unittest.TestCase):
    def test_detects_214118_class_runtime_risks(self):
        diff = """diff --git a/proj_ES9ProcModule/src/main/java/qs_es9/maili/model/search/dao/ESSearchServiceForSearchDaoImpl.java b/proj_ES9ProcModule/src/main/java/qs_es9/maili/model/search/dao/ESSearchServiceForSearchDaoImpl.java
--- a/proj_ES9ProcModule/src/main/java/qs_es9/maili/model/search/dao/ESSearchServiceForSearchDaoImpl.java
+++ b/proj_ES9ProcModule/src/main/java/qs_es9/maili/model/search/dao/ESSearchServiceForSearchDaoImpl.java
@@ -2250,6 +2250,12 @@
+        String mailGUID = item.fields() != null ? (String) item.fields().get("_parent") : null;
+        String safPath = ServerCfg.getPathWithGFSRoot((String) src.get("saf"));
+        Map<String, Object> jsonMapData = dao.getData(workDir, safPath, mailGUID, fileGUID, false);
+        if (safFilePath == null) {
+            return null;
+        }
"""
        runtime_warnings, security_warnings = lint_runtime_and_security(diff)
        types = {w["type"] for w in runtime_warnings}
        self.assertIn("ES_HIT_FIELDS_STRING_CAST", types)
        self.assertIn("GFS_PATH_EMPTY_RISK", types)
        self.assertIn("EXTERNAL_PROC_ARG_NULL_RISK", types)
        self.assertIn("NULL_ONLY_CHECK_ON_STRING_FIELD", types)
        self.assertEqual(security_warnings, [])

    def test_ignores_comments_and_test_files(self):
        diff = """diff --git a/src/test/java/dlpcenter/SampleTest.java b/src/test/java/dlpcenter/SampleTest.java
--- a/src/test/java/dlpcenter/SampleTest.java
+++ b/src/test/java/dlpcenter/SampleTest.java
@@ -10,0 +10,3 @@
+        String mailGUID = (String) item.fields().get("_parent");
+        String safPath = ServerCfg.getPathWithGFSRoot(raw);
+        if (safFilePath == null) { return null; }
diff --git a/src/main/java/dlpcenter/MainDao.java b/src/main/java/dlpcenter/MainDao.java
--- a/src/main/java/dlpcenter/MainDao.java
+++ b/src/main/java/dlpcenter/MainDao.java
@@ -20,0 +20,2 @@
+// String x = (String) item.fields().get("_parent");
+        if (StringUtils.isBlank(safFilePath)) { return null; }
"""
        runtime_warnings, _ = lint_runtime_and_security(diff)
        self.assertEqual(runtime_warnings, [])


if __name__ == "__main__":
    unittest.main()
