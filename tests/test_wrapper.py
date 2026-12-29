#!/usr/bin/env python3
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from apply_packet import build_packet, detect_country, job_country, load_answer_bank, match_field, parse_steps  # noqa: E402
from check_company import load_preferences, match_blacklist, match_title_exclusion  # noqa: E402
from pick_cv import load_variants, recommend  # noqa: E402


class PickCvTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_variants()

    def test_ml_job(self):
        res = recommend(
            "We need a data scientist to build tabular foundation model benchmarks with TabPFN, TabICL and statistical evaluation.",
            "Data Scientist",
            self.config,
        )
        self.assertEqual(res["recommended"], "ml")

    def test_analytics_job(self):
        res = recommend(
            "Senior Data Analyst / Analytics Engineer: SQL, dbt, Tableau dashboards, data quality and management information.",
            "Analytics Engineer",
            self.config,
        )
        self.assertEqual(res["recommended"], "analytics")

    def test_manual_override(self):
        res = recommend("anything", "anything", self.config, manual_variant="lead")
        self.assertEqual(res["recommended"], "lead")
        self.assertTrue(res["manual_override"])


class AnswerBedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        real = ROOT / "config" / "answer_bank.json"
        if real.exists():
            cls.bank = load_answer_bank(real)
            return
        # Clean checkout (CI): build the minimal bank these tests assert on
        # from the sanitized example, restoring the expected test values.
        example = json.loads((ROOT / "config" / "answer_bank.example.json").read_text(encoding="utf-8"))
        values = {"first_name": "Scott", "email": "scottlhawes@gmail.com", "right_to_work_uk": "Yes"}
        for field in example["fields"]:
            if field["key"] in values:
                field["value"] = values[field["key"]]
                field["confirmed"] = True
        cls.bank = example["fields"]

    def test_match_standard_fields(self):
        self.assertEqual(match_field("First name", self.bank)["key"], "first_name")
        self.assertEqual(match_field("Email address", self.bank)["key"], "email")
        self.assertEqual(match_field("Phone country code", self.bank)["key"], "phone_country_code")
        self.assertEqual(match_field("Location (city)", self.bank)["key"], "city")
        self.assertEqual(match_field("Are you authorised to work in the UK?", self.bank)["key"], "right_to_work_uk")
        self.assertIsNone(match_field("What makes you a great fit for this team?", self.bank))

    def test_packet_resolution(self):
        cv = recommend("data scientist tabular foundation model", "Data Scientist", load_variants())
        form = {
            "form": {
                "steps": [
                    {
                        "heading": "Contact info",
                        "fields": [
                            {"label": "First name", "type": "text", "required": True, "value": "Scott"},
                            {"label": "Email address", "type": "text", "required": True},
                            {"label": "Authorized to work in the UK?", "type": "radio", "required": True, "options": ["Yes", "No"]},
                        ],
                    },
                    {
                        "heading": "Resume",
                        "fields": [{"label": "Upload resume", "type": "file", "required": True}],
                    },
                ]
            }
        }
        # The label names its own country, so it resolves even though the job
        # record carries no location.
        packet = build_packet({"job_id": "1", "title": "Data Scientist", "company": "Acme"}, cv, form, self.bank, {})
        # `ready` also requires the local CV PDF to exist (absent in CI);
        # the resolution behaviour under test is that nothing needs review.
        self.assertEqual(packet["needs_review"], [])
        self.assertEqual(packet["answers"]["First name"], "Scott")
        self.assertEqual(packet["answers"]["Authorized to work in the UK?"], "Yes")
        self.assertEqual(packet["answers"]["Upload resume"], cv["pdf"])

        packet2 = build_packet(
            {"job_id": "1", "title": "Data Scientist", "company": "Acme"},
            cv,
            form,
            self.bank,
            {"Authorized to work in the UK?": "Yes"},
        )
        self.assertEqual(packet2["needs_review"], [])
        self.assertEqual(packet2["answers"]["Authorized to work in the UK?"], "Yes")

    def test_country_scoped_answers(self):
        cv = recommend("data engineer azure sql", "Data Engineer", load_variants())

        def form(label):
            return {"form": {"steps": [{"heading": "Q", "fields": [
                {"label": label, "type": "radio", "required": True, "options": ["Yes", "No"]}
            ]}]}}

        def answer(job, label):
            packet = build_packet(job, cv, form(label), self.bank, {})
            return packet["answers"].get(label), packet

        # Switzerland job, generic label -> no right to work, sponsorship needed.
        ch_job = {"job_id": "2", "title": "Data Engineer", "company": "Acme", "location": "Zurich, Switzerland"}
        self.assertEqual(answer(ch_job, "Are you authorized to work in this country?")[0], "No")
        self.assertEqual(answer(ch_job, "Will you require visa sponsorship?")[0], "Yes")

        # UK job, generic label -> unchanged base answers.
        uk_job = {"job_id": "3", "title": "Data Engineer", "company": "Acme", "location": "Bristol, England, United Kingdom"}
        self.assertEqual(answer(uk_job, "Are you authorized to work in this country?")[0], "Yes")
        self.assertEqual(answer(uk_job, "Will you require visa sponsorship?")[0], "No")

        # The label's own country beats the job country: a Swiss employer may
        # still ask about UK right to work.
        self.assertEqual(answer(ch_job, "Are you authorized to work in the United Kingdom?")[0], "Yes")

        # Unknown country must never silently inherit the UK answer.
        unknown = {"job_id": "4", "title": "Data Engineer", "company": "Acme"}
        value, packet = answer(unknown, "Are you authorized to work in this country?")
        self.assertIsNone(value)
        self.assertFalse(packet["ready"])
        self.assertTrue(packet["warnings"])

    def test_detect_country(self):
        self.assertEqual(job_country({"location": "Geneva, Switzerland"}), "CH")
        self.assertEqual(job_country({"country": "Switzerland"}), "CH")
        self.assertEqual(job_country({"description": "Role based in Basel for a UK team"}), "CH")
        # The location field wins over the description when both are readable.
        self.assertEqual(job_country({"location": "Zurich, Switzerland", "description": "UK-based team"}), "CH")
        self.assertEqual(job_country({"location": "Remote", "description": "Manchester, England"}), "GB")
        self.assertIsNone(job_country({"description": "Remote role, no location named"}))
        # A label naming its own country is read directly.
        self.assertEqual(detect_country("Are you authorized to work in Switzerland?"), "CH")
        self.assertEqual(detect_country("Are you authorized to work in the United Kingdom?"), "GB")

    def test_language_answers(self):
        cv = recommend("data engineer", "Data Engineer", load_variants())
        form = {"form": {"steps": [{"heading": "L", "fields": [
            {"label": "English language", "type": "select", "required": True,
             "options": ["Native or bilingual", "Full professional", "Limited working", "None"]},
            {"label": "German language", "type": "select", "required": True,
             "options": ["Native or bilingual", "Full professional", "Limited working", "None"]},
        ]}]}}
        packet = build_packet({"job_id": "5", "location": "Zurich, Switzerland"}, cv, form, self.bank, {})
        # "Native" resolves to LinkedIn's own closest option, "Native or bilingual".
        self.assertEqual(packet["answers"]["English language"], "Native or bilingual")
        self.assertEqual(packet["answers"]["German language"], "None")
        self.assertEqual(packet["needs_review"], [])

    def test_parse_steps(self):
        self.assertEqual(len(parse_steps({"form": {"steps": [{"fields": []}]}})), 1)
        self.assertEqual(len(parse_steps([{"fields": []}])), 1)


class BlacklistTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.prefs = load_preferences(ROOT / "config" / "preferences.json")

    def test_howden_is_blocked(self):
        for name in ["Howden", "howden", "Howden Group", "Howden Broking Group", "Senior Data Engineer - Howden Insurance"]:
            self.assertIsNotNone(match_blacklist(name, self.prefs), name)

    def test_similar_names_are_allowed(self):
        for name in ["Howdens", "Cloud Decisions", "Acme Ltd", ""]:
            self.assertIsNone(match_blacklist(name, self.prefs), name)

    def test_apply_packet_refuses_blacklisted_company(self):
        import subprocess
        with tempfile.TemporaryDirectory() as td:
            form = Path(td) / "form.json"
            form.write_text(json.dumps({"form": {"steps": [{"fields": [{"label": "First name", "type": "text", "required": True}]}]}}), encoding="utf-8")
            cmd = [
                sys.executable, str(ROOT / "scripts" / "apply_packet.py"),
                "--job-id", "999", "--title", "Data Engineer", "--company", "Howden",
                "--description-file", str(form), "--form-file", str(form),
                "--out-dir", str(Path(td) / "packets"),
            ]
            r = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(r.returncode, 2)
            self.assertIn("BLOCKED", r.stderr)
            self.assertFalse((Path(td) / "packets").exists())


class BatchPrepareTests(unittest.TestCase):
    def test_batch_prepare_dedupes_blocks_and_builds_packets(self):
        import subprocess

        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            jobs_dir = td / "data" / "jobs"
            forms_dir = td / "data" / "forms"
            packets_dir = td / "packets"
            jobs_dir.mkdir(parents=True)
            forms_dir.mkdir(parents=True)
            form = {
                "form": {
                    "steps": [
                        {"heading": "Contact", "fields": [{"label": "Email address", "type": "text", "required": True}]},
                        {"heading": "Resume", "fields": [{"label": "Upload resume", "type": "file", "required": False}]},
                    ]
                }
            }
            (forms_dir / "111.json").write_text(json.dumps(form), encoding="utf-8")
            manifest = [
                {"job_id": "111", "title": "Data Scientist", "company": "Acme", "url": "https://www.linkedin.com/jobs/view/111/", "location": "Zurich, Switzerland", "country": "CH", "description": "Data scientist tabular foundation model TabPFN machine learning Python"},
                {"job_id": "111", "title": "Data Scientist", "company": "Acme", "url": "https://www.linkedin.com/jobs/view/111/", "description": "duplicate"},
                {"job_id": "222", "title": "Senior Data Platform Consultant", "company": "Howden", "url": "https://www.linkedin.com/jobs/view/222/", "description": "Microsoft Fabric"},
                {"job_id": "333", "title": "Data Engineer", "company": "Globex", "url": "https://www.linkedin.com/jobs/view/333/", "description": "Azure Data Factory SQL pipelines"},
            ]
            manifest_path = td / "manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            out_path = td / "summary.json"
            cmd = [
                sys.executable, str(ROOT / "scripts" / "batch_prepare.py"),
                "--manifest", str(manifest_path),
                "--data-dir", str(td / "data"),
                "--packets-dir", str(packets_dir),
                "--tracker-db", str(td / "data" / "applications.sqlite"),
                "--answer-bank", str(ROOT / "config" / "answer_bank.example.json"),
                "--output", str(out_path),
            ]
            r = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            summary = json.loads(out_path.read_text(encoding="utf-8"))
            statuses_111 = [j["status"] for j in summary["jobs"] if j["job_id"] == "111"]
            # Packet readiness also requires the local CV PDF, absent in CI.
            expected_first = "ready" if Path("/Users/Scott/cv/pdf/scott-hawes-ml.pdf").exists() else "needs_review"
            self.assertEqual(statuses_111, [expected_first, "duplicate_in_batch"])
            by_id = {j["job_id"]: j for j in summary["jobs"] if j["job_id"] != "111"}
            self.assertEqual(by_id["222"]["status"], "blocked")
            self.assertEqual(by_id["333"]["status"], "needs_form")
            self.assertEqual(summary["counts"].get("duplicate_in_batch"), 1)
            self.assertTrue((packets_dir / "111.packet.json").exists())
            self.assertTrue((td / "data" / "jobs" / "333.json").exists())
            # Country must survive the round trip: batch_prepare rebuilds a
            # clean job record, which used to drop location and country.
            packet111 = json.loads((packets_dir / "111.packet.json").read_text(encoding="utf-8"))
            self.assertEqual(packet111["country"], "CH")
            job111 = json.loads((jobs_dir / "111.json").read_text(encoding="utf-8"))
            self.assertEqual(job111["country"], "CH")
            self.assertEqual(job111["location"], "Zurich, Switzerland")
            summary_111 = next(j for j in summary["jobs"] if j["job_id"] == "111" and j["status"] == "ready")
            self.assertEqual(summary_111["country"], "CH")


class TitleExclusionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.prefs = load_preferences(ROOT / "config" / "preferences.json")

    def test_senior_data_science_titles_are_excluded(self):
        for title in [
            "Senior Data Scientist",
            "Senior Data Scientist - Pricing",
            "Lead Data Scientist",
            "Principal Data Scientist",
            "Senior Machine Learning Engineer",
            "Staff ML Engineer",
        ]:
            self.assertIsNotNone(match_title_exclusion(title, self.prefs), title)

    def test_allowed_titles_are_not_excluded(self):
        for title in [
            "Data Scientist",
            "Machine Learning Engineer",
            "Machine Learning Scientist",
            "Senior Data Engineer",
            "Principal Data Engineer",
            "Lead Data Engineer",
        ]:
            self.assertIsNone(match_title_exclusion(title, self.prefs), title)


READY_STATUS = {"session": {"stored": True, "profile": True, "cookies": True}, "setup": "ready", "account_restricted": False}


class BatchGuardTests(unittest.TestCase):
    def test_preflight_allows_stored_ready_session(self):
        from batch_guard import preflight_ok

        self.assertTrue(preflight_ok(READY_STATUS))

    def test_preflight_blocks_missing_or_restricted_session(self):
        from batch_guard import preflight_ok

        for broken in [
            {**READY_STATUS, "session": {"stored": False, "profile": True, "cookies": True}},
            {**READY_STATUS, "session": {"stored": True, "profile": False, "cookies": True}},
            {**READY_STATUS, "session": {"stored": True, "profile": True, "cookies": False}},
            {**READY_STATUS, "setup": "downloading"},
            {**READY_STATUS, "account_restricted": True},
            # Fails closed on missing/malformed fields rather than throwing.
            {k: v for k, v in READY_STATUS.items() if k != "account_restricted"},
            {**READY_STATUS, "session": True},
            {},
        ]:
            self.assertFalse(preflight_ok(broken), broken)

    def test_circuit_opens_after_consecutive_failures_and_success_resets(self):
        from batch_guard import circuit_open

        self.assertFalse(circuit_open([]))
        self.assertFalse(circuit_open(["success", "unknown", "unknown", "unknown", "unknown"]))
        self.assertTrue(circuit_open(["unknown"] * 5))
        self.assertFalse(circuit_open(["unknown"] * 4 + ["success"] + ["unknown"] * 4))
        self.assertTrue(circuit_open(["unknown"] * 4 + ["success"] + ["unknown"] * 5))
        # Only the trailing streak matters: a later success closes the circuit.
        self.assertFalse(circuit_open(["unknown"] * 5 + ["success"]))
        # Skips (deliberate, answered) do not reset the failure streak.
        self.assertTrue(circuit_open(["unknown"] * 4 + ["skipped"] + ["unknown"]))

    def test_preflight_cli_exit_codes(self):
        import subprocess

        guard = str(ROOT / "scripts" / "batch_guard.py")
        with tempfile.TemporaryDirectory() as td:
            good = Path(td) / "good.json"
            good.write_text(json.dumps(READY_STATUS), encoding="utf-8")
            r = subprocess.run([sys.executable, guard, "preflight", str(good)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            bad = Path(td) / "bad.json"
            bad.write_text(json.dumps({}), encoding="utf-8")
            r = subprocess.run([sys.executable, guard, "preflight", str(bad)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 3)


class TrackerSmokeTest(unittest.TestCase):
    def test_sqlite_add_check_update(self):
        import subprocess
        tracker = str(ROOT / "scripts" / "tracker.py")
        with tempfile.TemporaryDirectory() as td:
            db = str(Path(td) / "apps.sqlite")
            r = subprocess.run([sys.executable, tracker, "--db", db, "add", "--job-id", "123", "--title", "Data Scientist", "--company", "Acme", "--variant", "ml", "--status", "drafted"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run([sys.executable, tracker, "--db", db, "check", "--job-id", "123"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0)
            self.assertIn("status=drafted", r.stdout)
            r = subprocess.run([sys.executable, tracker, "--db", db, "update", "--job-id", "123", "--status", "submitted"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run([sys.executable, tracker, "--db", db, "show", "--job-id", "123"], capture_output=True, text=True)
            data = json.loads(r.stdout)
            self.assertEqual(data["status"], "submitted")
            self.assertIsNotNone(data["submitted_at"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
