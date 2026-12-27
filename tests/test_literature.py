"""Literature database, Zotero catalog and reproduction tests."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from planarmag.knowledge.models import EngineeringKnowledgeEntry, ExtractedKnowledge, LiteratureRecord
from planarmag.knowledge.reproduction import reproduce_xie2026_three_layer
from planarmag.knowledge.zotero import export_zotero_catalog, zotero_stats

ROOT = Path(__file__).resolve().parents[1]


class TestLiterature(unittest.TestCase):
    def test_reproduction_matches_published_losses(self):
        res = reproduce_xie2026_three_layer()
        self.assertEqual(res.status, "REPRODUCED")
        self.assertTrue(all(c["pass"] for c in res.comparisons))
        p1 = res.outputs_local["scheme_1_coil_loss_w"]
        p2 = res.outputs_local["scheme_2_coil_loss_w"]
        self.assertAlmostEqual(p1, 1.229e-3, delta=1.229e-3 * 0.005)
        self.assertAlmostEqual(p2, 0.8726e-3, delta=0.8726e-3 * 0.005)
        self.assertTrue(any("Scheme-2" in d and "1.0310 mW" in d for d in res.discrepancies))

    def test_persisted_reproduction_artifact(self):
        path = ROOT / "artifacts" / "literature" / "reproduction_xie2026.json"
        self.assertTrue(path.exists())
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["status"], "REPRODUCED")
        self.assertEqual(data["doi"], "10.3390/electronics15102032")
        self.assertTrue((ROOT / "artifacts" / "literature" / "reproduction_xie2026.md").exists())

    def test_catalog_records_validate_and_include_source_paper(self):
        path = ROOT / "databases" / "literature" / "catalog.jsonl"
        self.assertTrue(path.exists())
        lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertGreaterEqual(len(lines), 80)
        records = [LiteratureRecord.model_validate_json(ln) for ln in lines]
        xie = [r for r in records if r.doi and "electronics15102032" in r.doi.lower()]
        self.assertEqual(len(xie), 1)
        self.assertIn("Xie", " ".join(xie[0].authors))
        self.assertTrue(xie[0].fulltext_available)
        self.assertTrue(any(a.exists for a in xie[0].attachments))

    def test_zotero_readonly_live_if_available(self):
        zdir = Path(r"D:\文献\ZoteroData\zotero.sqlite")
        if not zdir.exists():
            self.skipTest("local Zotero database not present on this machine")
        stats = zotero_stats()
        self.assertTrue(stats["exists"])
        self.assertEqual(stats["readonly_uri"], "mode=ro&immutable=1")
        self.assertGreater(stats["items"], 200)
        recs = export_zotero_catalog()
        self.assertGreater(len(recs), 80)
        self.assertTrue(any(r["doi"] == "10.3390/electronics15102032" for r in recs))

    def test_knowledge_files_validate(self):
        ex_path = ROOT / "databases" / "knowledge" / "literature_extractions.jsonl"
        kn_path = ROOT / "databases" / "knowledge" / "engineering_knowledge.jsonl"
        self.assertTrue(ex_path.exists() and kn_path.exists())
        ex = [ExtractedKnowledge.model_validate_json(l) for l in ex_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        kn = [EngineeringKnowledgeEntry.model_validate_json(l) for l in kn_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertGreaterEqual(len(ex), 8)
        self.assertGreaterEqual(len(kn), 12)
        # Key evidence provenance and limitations must be present
        dowell = next(k for k in kn if k.entry_id == "K-DOWELL-001")
        self.assertEqual(dowell.source_doi, "10.1049/piee.1966.0236")
        self.assertTrue(any("3-D" in x or "3D" in x for x in dowell.limitations))
        safety = next(k for k in kn if k.entry_id == "K-SAFETY-001")
        self.assertIn("NOT_RELEASED", safety.applicable_range)
        xie_kn = next(k for k in kn if k.entry_id == "K-LIT-XIE-001")
        self.assertEqual(xie_kn.validation_status.value, "REPRODUCED")

    def test_openalex_results_persisted(self):
        p = ROOT / "artifacts" / "literature" / "openalex_search_results.jsonl"
        c = ROOT / "artifacts" / "literature" / "openalex_doi_checks.json"
        self.assertTrue(p.exists() and c.exists())
        checks = json.loads(c.read_text(encoding="utf-8"))
        self.assertGreaterEqual(sum(1 for x in checks if x.get("found")), 7)
        n = sum(1 for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip())
        self.assertGreaterEqual(n, 12)


if __name__ == "__main__":
    unittest.main()
