"""Backend tests for the flood relief planning engine.

The messages used here are synthetic test fixtures.  They are not the sample
pack, and the engine never contains them.  Model responses are either served
by a local stub HTTP server or injected through the transport hook, so the
tests never call a real provider.
"""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from engine import facts as ledger
from engine import llm, pipeline, reader, trace


def fact(area, fact_type, value, sources, **extra):
    payload = {
        "area": area,
        "fact_type": fact_type,
        "value": value,
        "source_message_ids": list(sources),
    }
    payload.update(extra)
    return payload


def extraction(facts, assessments=None, conflicts=None):
    return json.dumps(
        {
            "message_assessments": assessments or [],
            "facts": facts,
            "conflicts": conflicts or [],
        }
    )


def provider_reply(content, prompt_tokens=100, completion_tokens=20, total_tokens=120):
    return {
        "model": "fake-model",
        "choices": [{"message": {"role": "assistant", "content": content}}],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
        },
    }


class FakeProvider:
    """Injected transport that returns prepared responses and records requests."""

    def __init__(self, contents):
        self.contents = list(contents)
        self.requests = []

    def __call__(self, url, api_key, payload, timeout=60):
        self.requests.append(payload)
        if len(self.contents) > 1:
            content = self.contents.pop(0)
        elif self.contents:
            content = self.contents[0]
        else:
            content = "{}"
        return provider_reply(content)


class EngineTestCase(unittest.TestCase):
    def setUp(self):
        self._saved_config = dict(llm._config)
        self._saved_env = {
            key: __import__("os").environ.get(key)
            for key in ("LLM_API_KEY", "OPENAI_API_KEY")
        }
        __import__("os").environ.pop("LLM_API_KEY", None)
        __import__("os").environ.pop("OPENAI_API_KEY", None)
        llm.configure_model(api_key="test-key", model="fake-model", base_url="http://fake.local/v1")
        trace.reset_trace()
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.directory = Path(self._temp.name)

    def tearDown(self):
        llm._config.clear()
        llm._config.update(self._saved_config)
        __import__("os").environ.update(
            {key: value for key, value in self._saved_env.items() if value is not None}
        )
        trace.reset_trace()

    def messages_file(self, text, name="messages.txt"):
        path = self.directory / name
        path.write_text(text, encoding="utf-8")
        return path

    def run_initial(self, text, contents):
        provider = FakeProvider(contents)
        path = self.messages_file(text)
        with mock.patch.object(llm, "_post_json", provider):
            state = pipeline.run_initial(path, output_dir=str(self.directory / "output"))
        return state, provider


# ---------------------------------------------------------------------------
# Reader
# ---------------------------------------------------------------------------


class ReaderTests(unittest.TestCase):
    def test_blank_line_blocks_preserve_content_and_read_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "messages.txt"
            path.write_text(
                "[MSG-001] 2025-08-01 — District Office\n"
                "We need 500 tents at Camp Alpha.\n"
                "\n"
                "[MSG-002] 2025-08-02 — NGO Field Team\n"
                "Water is low at Camp Beta.\n",
                encoding="utf-8",
            )
            messages = reader.read_messages(path)

        self.assertEqual([message["id"] for message in messages], ["MSG-001", "MSG-002"])
        self.assertEqual(
            messages[0]["content"],
            "[MSG-001] 2025-08-01 — District Office\nWe need 500 tents at Camp Alpha.",
        )
        self.assertEqual(messages[0]["sender"], "District Office")
        self.assertEqual(messages[0]["date"], "2025-08-01")
        self.assertEqual(messages[0]["status"], "pending")

    def test_one_message_per_line_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "messages.txt"
            path.write_text(
                "MSG-1: Camp Alpha needs water.\nMSG-2: Camp Beta needs food.\n",
                encoding="utf-8",
            )
            messages = reader.read_messages(path)

        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[0]["id"], "MSG-1")
        self.assertEqual(messages[1]["id"], "MSG-2")

    def test_ids_are_stable_when_messages_are_appended(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "messages.txt"
            path.write_text("Camp Alpha needs water.", encoding="utf-8")
            first = reader.read_messages(path)

            path.write_text(
                "Camp Alpha needs water.\n\nCamp Beta needs food.", encoding="utf-8"
            )
            second = reader.read_messages(path)

        self.assertEqual(first[0]["id"], second[0]["id"])
        self.assertEqual(len(second), 2)

    def test_missing_file_raises_file_not_found(self):
        with self.assertRaises(FileNotFoundError):
            reader.read_messages("does/not/exist.txt")


# ---------------------------------------------------------------------------
# Model integration and genuine token tracking
# ---------------------------------------------------------------------------


class _ChatHandler(BaseHTTPRequestHandler):
    reply = {}
    last_body = None
    last_authorization = None

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        _ChatHandler.last_body = json.loads(self.rfile.read(length).decode("utf-8"))
        _ChatHandler.last_authorization = self.headers.get("Authorization")
        data = json.dumps(_ChatHandler.reply).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class LlmTransportTests(EngineTestCase):
    def test_real_http_call_records_provider_token_usage(self):
        assistant_content = extraction(
            [fact("shelter", "affected_people", 250, ["MSG-HTTP"])]
        )
        _ChatHandler.reply = provider_reply(
            assistant_content, prompt_tokens=111, completion_tokens=22, total_tokens=133
        )
        _ChatHandler.reply["model"] = "provider-model"

        server = ThreadingHTTPServer(("127.0.0.1", 0), _ChatHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        llm.configure_model(
            api_key="secret-key",
            model="test-model",
            base_url=f"http://127.0.0.1:{server.server_port}/v1",
        )
        message = {
            "id": "MSG-HTTP",
            "content": "About 250 people need shelter.",
            "status": "pending",
            "sender": "District Office",
            "date": "2025-08-01",
        }

        result = llm.extract_facts([message], time_budget_seconds=10)

        self.assertIsNone(result["model_error"])
        self.assertEqual(len(result["facts"]), 1)
        self.assertEqual(_ChatHandler.last_body["model"], "test-model")
        self.assertEqual(_ChatHandler.last_authorization, "Bearer secret-key")

        entries = trace.get_trace()
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry["call_number"], 1)
        self.assertEqual(entry["area"], "reading")
        self.assertEqual(entry["model"], "provider-model")
        self.assertEqual((entry["input_tokens"], entry["output_tokens"], entry["total_tokens"]), (111, 22, 133))
        self.assertEqual(entry["usage_source"], "provider")
        self.assertEqual(entry["output"], assistant_content)
        self.assertIn("MSG-HTTP", entry["input"])

    def test_missing_api_key_returns_error_without_a_call(self):
        llm._config.update({"api_key": None, "model": "fake-model", "base_url": "http://fake.local/v1"})

        result = llm.extract_facts([{"id": "A", "content": "hello"}], time_budget_seconds=5)

        self.assertEqual(result["calls"], 0)
        self.assertIn("API key", result["model_error"])
        self.assertEqual(trace.get_trace(), [])

    def test_non_json_provider_response_is_reported_not_raised(self):
        provider = FakeProvider(["not json at all"])
        llm._config.update({"api_key": "test-key"})
        with mock.patch.object(llm, "_post_json", provider):
            result = llm.extract_facts([{"id": "A", "content": "hello"}], max_calls=2)

        self.assertIsNotNone(result["model_error"])
        self.assertEqual(result["facts"], [])
        # Both attempts are real calls, so both are traced.
        self.assertEqual(len(trace.get_trace()), 2)


# ---------------------------------------------------------------------------
# Full initial plan
# ---------------------------------------------------------------------------


INITIAL_MESSAGES = """[MSG-1] 2025-08-01 — District Office
Flood displaced 1200 people in 200 families. Government School can shelter 800 people.
Women and children need separate shelter. Rations are 2 kg rice per person per day for five days.
300 kg of rice is in stock. Rice costs 300 PKR per kg.
4 doctors are available; the requirement is 2 doctors per 1000 people.
10 volunteers can work 8 hours a day. Shifts are 8 hours and the camp runs 24 hours.
Total budget is 2,000,000 PKR. Vaccines must be stored at 5 celsius; the hospital cold store holds 8 celsius.
Road B has a 3000 kg weight limit. 2 trucks are available, each carrying 2000 kg with 2 trips per day.

[MSG-2] 2025-08-01 — District Office
Correction: 1500 people are displaced, not 1200.

[MSG-3] 2025-08-01 — Volunteer
Our own count is 900 people.
"""


class InitialPipelineTests(EngineTestCase):
    def initial_contents(self):
        return extraction(
            [
                fact("shelter", "affected_people", 1200, ["MSG-1"], authority="high"),
                fact(
                    "shelter",
                    "affected_people",
                    1500,
                    ["MSG-2"],
                    authority="high",
                    correction=True,
                    supersedes=["MSG-1"],
                ),
                fact("shelter", "affected_people", 900, ["MSG-3"], authority="low"),
                fact("shelter", "affected_families", 200, ["MSG-1"], authority="high"),
                fact("shelter", "shelter_capacity", 800, ["MSG-1"], authority="high"),
                fact("shelter", "separate_facilities_required", True, ["MSG-1"], authority="high"),
                fact("food", "ration_per_person_per_day", 2, ["MSG-1"], subject="rice", unit="kg"),
                fact("food", "food_stock", 300, ["MSG-1"], subject="rice", unit="kg"),
                fact("budget", "unit_cost", 300, ["MSG-1"], subject="rice", unit="kg"),
                fact("medical", "medical_staff", 4, ["MSG-1"], subject="doctors"),
                fact("medical", "medical_staff_coverage_ratio", 1000, ["MSG-1"], subject="doctors"),
                fact("medical", "cold_chain_requirement", 5, ["MSG-1"], subject="vaccines", unit="celsius"),
                fact(
                    "medical",
                    "cold_storage_temp_capability",
                    8,
                    ["MSG-1"],
                    subject="hospital cold store",
                    unit="celsius",
                ),
                fact("transport", "route_weight_limit", 3000, ["MSG-1"], subject="Road B"),
                fact("transport", "vehicle_available", 2, ["MSG-1"], subject="truck"),
                fact("transport", "vehicle_capacity", 2000, ["MSG-1"], subject="truck", unit="kg"),
                fact("transport", "trips_per_day", 2, ["MSG-1"], subject="truck"),
                fact("budget", "total_budget", 2000000, ["MSG-1"]),
                fact("shifts", "volunteer_count", 10, ["MSG-1"], subject="general"),
                fact("shifts", "max_hours_per_volunteer_per_day", 8, ["MSG-1"]),
                fact("shifts", "shift_duration_hours", 8, ["MSG-1"]),
                fact("shifts", "camp_operating_hours_per_day", 24, ["MSG-1"]),
            ]
        )

    def test_plan_numbers_conflicts_violations_and_trace(self):
        state, provider = self.run_initial(INITIAL_MESSAGES, [self.initial_contents()])

        shelter = state["plan"]["shelter"]
        self.assertEqual(shelter["total_people"], 1500)
        self.assertEqual(shelter["total_families"], 200)
        self.assertEqual(shelter["capacity_people"], 800)
        self.assertEqual(shelter["capacity_gap_people"], 700)
        self.assertEqual(shelter["status"], "invalid")

        rice = state["plan"]["food"]["items"][0]
        self.assertEqual(rice["item"], "rice")
        self.assertEqual(rice["required"], 15000)  # 2 kg x 1500 people x 5 days
        self.assertEqual(rice["stock"], 300)
        self.assertEqual(rice["shortfall"], 14700)
        self.assertEqual(rice["cost"], 4410000)  # 14700 kg x 300

        transport = state["plan"]["transport"]
        self.assertEqual(transport["cargo_kg"], 15000)
        self.assertEqual(transport["daily_cargo_kg"], 3000)
        self.assertEqual(transport["vehicles_needed"], 1)
        self.assertEqual(transport["vehicles_available"], 2)

        shifts = state["plan"]["shifts"]
        self.assertEqual(shifts["shifts_per_day"], 3)
        self.assertEqual(shifts["volunteers_per_shift"], 3)
        self.assertEqual(shifts["unstaffed_shifts"], 0)

        budget = state["plan"]["budget"]
        self.assertEqual(budget["available_funds"], 2000000)
        self.assertEqual(budget["planned_costs"]["food"], 4410000)
        self.assertIsNone(budget["remaining_funds"])

        rules = {violation["rule"] for violation in pipeline.collect_violations(state)}
        self.assertIn("shelter_capacity_exceeded", rules)
        self.assertIn("budget_exceeded", rules)
        self.assertIn("cold_chain_temperature_exceeded", rules)

        statuses = {
            item["value"]: item["status"]
            for item in state["facts"]
            if item["fact_type"] == "affected_people"
        }
        self.assertEqual(statuses[1500], "accepted")
        self.assertEqual(statuses[1200], "superseded")
        self.assertEqual(statuses[900], "superseded")

        messages = {message["id"]: message["status"] for message in state["messages"]}
        self.assertEqual(messages["MSG-2"], "accepted")
        self.assertEqual(messages["MSG-3"], "outdated")

        self.assertEqual(len(state["trace"]), 1)
        self.assertEqual(state["trace"][0]["total_tokens"], 120)
        self.assertEqual(state["trace"][0]["area"], "reading")
        self.assertEqual(len(provider.requests), 1)

        output = self.directory / "output"
        for name in ("state.json", "plan.json", "facts.json", "trace.json", "report.md"):
            self.assertTrue((output / name).exists(), name)

    def test_equal_reports_are_not_double_counted(self):
        text = (
            "[A-1] 2025-08-01 — NGO One\n500 people are in the camp.\n\n"
            "[B-1] 2025-08-01 — NGO Two\n500 people are in the camp."
        )
        contents = extraction(
            [
                fact("shelter", "affected_people", 500, ["A-1"], authority="medium"),
                fact("shelter", "affected_people", 500, ["B-1"], authority="medium"),
            ]
        )
        state, _ = self.run_initial(text, [contents])

        self.assertEqual(state["plan"]["shelter"]["total_people"], 500)
        statuses = [item["status"] for item in state["facts"]]
        self.assertEqual(sorted(statuses), ["accepted", "duplicate"])

    def test_unresolvable_conflict_is_flagged_and_excluded(self):
        text = (
            "[C-1] 2025-08-01 — NGO One\nThere are 400 people in the camp.\n\n"
            "[C-2] 2025-08-01 — NGO Two\nThere are 700 people in the camp."
        )
        contents = extraction(
            [
                fact("shelter", "affected_people", 400, ["C-1"], authority="medium"),
                fact("shelter", "affected_people", 700, ["C-2"], authority="medium"),
            ]
        )
        state, _ = self.run_initial(text, [contents])

        self.assertIsNone(state["plan"]["shelter"]["total_people"])
        self.assertEqual(len(state["unresolved_conflicts"]), 1)
        self.assertEqual(len(state["unresolved_conflicts"][0]["candidates"]), 2)
        self.assertEqual(
            sorted(item["status"] for item in state["facts"]),
            ["conflict", "conflict"],
        )
        self.assertEqual(
            sorted(message["status"] for message in state["messages"]),
            ["conflict", "conflict"],
        )

    def test_malformed_and_invalid_model_facts_do_not_crash(self):
        text = "[M-1] 2025-08-01 — Volunteer\nSomething is happening in the district."
        contents = extraction(
            [
                "not a fact object",
                fact("shelter", "affected_people", 100, ["DOES-NOT-EXIST"]),
                fact("shelter", "affected_families", "2.5 million", ["M-1"]),
                fact("food", "weird_custom_fact", "note", ["M-1"]),
            ]
        )
        state, _ = self.run_initial(text, [contents])

        rules = {entry["rule"] for entry in state["rejected_messages"]}
        self.assertIn("invalid_model_fact", rules)
        self.assertIn("unknown_source", rules)
        self.assertIn("invalid_value", rules)

        review_facts = [item for item in state["facts"] if item["status"] == "review"]
        self.assertEqual(len(review_facts), 1)
        self.assertEqual(review_facts[0]["fact_type"], "weird_custom_fact")
        self.assertEqual(state["plan"]["shelter"]["total_people"], None)

    def test_model_failure_marks_messages_rejected_without_crashing(self):
        text = "[M-1] 2025-08-01 — Volunteer\nCamp Alpha needs water."
        state, _ = self.run_initial(text, ["I cannot produce JSON today."])

        self.assertEqual(state["messages"][0]["status"], "rejected")
        self.assertEqual(state["rejected_messages"][-1]["rule"], "model_unavailable")
        self.assertEqual(len(state["trace"]), 2)  # original attempt plus one repair attempt
        self.assertEqual(pipeline.overall_status(state), "incomplete")

    def test_empty_message_file_produces_an_incomplete_plan(self):
        path = self.messages_file("")

        with mock.patch.object(llm, "_post_json", FakeProvider([])):
            state = pipeline.run_initial(path, output_dir=str(self.directory / "output"))

        self.assertEqual(state["messages"], [])
        self.assertEqual(state["trace"], [])
        self.assertIsNone(state["plan"]["shelter"]["total_people"])
        self.assertEqual(pipeline.overall_status(state), "incomplete")


# ---------------------------------------------------------------------------
# Incremental updates
# ---------------------------------------------------------------------------


UPDATE_MESSAGES = """[U-A] 2025-08-01 — District Office
500 people need shelter. Camp One has capacity for 600 people.
5 volunteers can work 8 hours per day. Shifts are 8 hours and the camp runs 24 hours.
"""


class UpdateTests(EngineTestCase):
    def test_update_only_sends_new_messages_and_preserves_unaffected_plan(self):
        initial_facts = extraction(
            [
                fact("shelter", "affected_people", 500, ["U-A"], authority="high"),
                fact("shelter", "shelter_capacity", 600, ["U-A"], authority="high"),
                fact("shifts", "volunteer_count", 5, ["U-A"], subject="general"),
                fact("shifts", "max_hours_per_volunteer_per_day", 8, ["U-A"]),
                fact("shifts", "shift_duration_hours", 8, ["U-A"]),
                fact("shifts", "camp_operating_hours_per_day", 24, ["U-A"]),
            ]
        )
        update_facts = extraction(
            [
                fact("medical", "medical_staff", 1, ["U-B"], subject="doctor"),
                fact("medical", "medical_staff", 6, ["U-B"], subject="nurse"),
            ]
        )
        state, provider = self.run_initial(UPDATE_MESSAGES, [initial_facts, update_facts])
        before = {
            key: state["plan"]["shelter"][key]
            for key in ("total_people", "capacity_people", "capacity_gap_people")
        }

        new_message = {
            "id": "U-B",
            "content": "Medical update: 1 doctor and 6 nurses are available.",
            "status": "pending",
            "sender": "NGO",
            "date": "2025-08-02",
        }
        with mock.patch.object(llm, "_post_json", provider):
            updated = pipeline.process_update(
                [new_message], state, output_dir=str(self.directory / "output")
            )

        self.assertEqual(len(updated["messages"]), 2)
        self.assertEqual(len(provider.requests), 2)
        second_user_input = provider.requests[1]["messages"][1]["content"]
        self.assertIn("U-B", second_user_input)
        self.assertNotIn("U-A", second_user_input)

        after = {
            key: updated["plan"]["shelter"][key]
            for key in ("total_people", "capacity_people", "capacity_gap_people")
        }
        self.assertEqual(before, after)

        roles = {member["role"] for member in updated["plan"]["medical"]["staff"]}
        self.assertEqual(roles, {"doctor", "nurse"})
        self.assertEqual(len(updated["trace"]), 2)
        self.assertEqual(sum(entry["total_tokens"] for entry in updated["trace"]), 240)

    def test_update_accepts_a_plain_string_and_generates_a_stable_id(self):
        initial_facts = extraction([fact("shelter", "affected_people", 300, ["U-A"])])
        state, provider = self.run_initial(UPDATE_MESSAGES, [initial_facts])

        new_text = "Medical update: 2 doctors are available."
        new_id = reader.content_id(new_text)
        update_facts = extraction([fact("medical", "medical_staff", 2, [new_id], subject="doctor")])
        provider.contents = [update_facts]

        with mock.patch.object(llm, "_post_json", provider):
            updated = pipeline.process_update(new_text, state)

        self.assertEqual(len(updated["messages"]), 2)
        self.assertEqual(updated["messages"][1]["id"], new_id)
        self.assertEqual(updated["plan"]["medical"]["staff"][0]["available"], 2)

    def test_reloaded_state_continues_the_saved_trace(self):
        text = "[P-1] 2025-08-01 — District Office\n500 people need shelter."
        initial_facts = extraction(
            [fact("shelter", "affected_people", 500, ["P-1"], authority="high")]
        )
        state, provider = self.run_initial(text, [initial_facts])
        state_path = self.directory / "saved_state.json"
        pipeline.save_state(state, state_path)

        trace.reset_trace()
        loaded = pipeline.load_state(state_path)
        self.assertIsNotNone(loaded)

        provider.contents = [
            extraction([fact("medical", "medical_staff", 1, ["P-2"], subject="doctor")])
        ]
        update_message = {
            "id": "P-2",
            "content": "One doctor is now available.",
            "status": "pending",
            "sender": "NGO",
            "date": "2025-08-02",
        }
        with mock.patch.object(llm, "_post_json", provider):
            updated = pipeline.process_update(
                [update_message], loaded, output_dir=str(self.directory / "output")
            )

        self.assertEqual([entry["call_number"] for entry in updated["trace"]], [1, 2])
        self.assertEqual(len(updated["messages"]), 2)

    def test_update_that_breaks_the_budget_is_rejected_and_the_old_plan_kept(self):
        text = """[U-1] 2025-08-01 — District Office
100 people need shelter. Camp capacity is 100 people.
Rations are 1 kg rice per person per day. There is 0 kg of rice in stock. Rice costs 10 PKR per kg.
2 trucks are available, each carrying 1000 kg with 2 trips per day.
6 volunteers can work 8 hours per day. Shifts are 8 hours and the camp runs 24 hours.
Total budget is 100,000 PKR.
"""
        initial_facts = extraction(
            [
                fact("shelter", "affected_people", 100, ["U-1"], authority="high"),
                fact("shelter", "shelter_capacity", 100, ["U-1"], authority="high"),
                fact("food", "ration_per_person_per_day", 1, ["U-1"], subject="rice", unit="kg"),
                fact("food", "food_stock", 0, ["U-1"], subject="rice", unit="kg"),
                fact("budget", "unit_cost", 10, ["U-1"], subject="rice", unit="kg"),
                fact("transport", "vehicle_available", 2, ["U-1"], subject="truck"),
                fact("transport", "vehicle_capacity", 1000, ["U-1"], subject="truck", unit="kg"),
                fact("transport", "trips_per_day", 2, ["U-1"], subject="truck"),
                fact("shifts", "volunteer_count", 6, ["U-1"], subject="general"),
                fact("shifts", "max_hours_per_volunteer_per_day", 8, ["U-1"]),
                fact("shifts", "shift_duration_hours", 8, ["U-1"]),
                fact("shifts", "camp_operating_hours_per_day", 24, ["U-1"]),
                fact("budget", "total_budget", 100000, ["U-1"], authority="high"),
            ]
        )
        update_facts = extraction(
            [
                fact(
                    "budget",
                    "total_budget",
                    1000,
                    ["U-2"],
                    authority="high",
                    correction=True,
                    supersedes=["U-1"],
                )
            ]
        )
        state, provider = self.run_initial(text, [initial_facts, update_facts])
        self.assertEqual(state["plan"]["food"]["items"][0]["cost"], 5000)
        self.assertEqual(state["plan"]["budget"]["available_funds"], 100000)

        update_message = {
            "id": "U-2",
            "content": "Budget correction: the total budget is only 1,000 PKR.",
            "status": "pending",
            "sender": "District Office",
            "date": "2025-08-02",
        }
        with mock.patch.object(llm, "_post_json", provider):
            updated = pipeline.process_update([update_message], state)

        budget = updated["plan"]["budget"]
        self.assertEqual(budget["available_funds"], 100000)
        self.assertEqual(budget["total_planned_cost"], 5000)
        rules = {violation["rule"] for violation in pipeline.collect_violations(updated)}
        self.assertNotIn("budget_exceeded", rules)

        rejected = [entry for entry in updated["rejected_messages"] if entry["rule"] == "budget_exceeded"]
        self.assertEqual(len(rejected), 1)
        self.assertEqual(rejected[0]["message_id"], "U-2")
        self.assertEqual(updated["messages"][-1]["status"], "rejected")

    def test_food_price_change_recalculates_food_and_budget(self):
        text = """[U-1] 2025-08-01 — District Office
100 people need shelter. Camp capacity is 100 people.
Rations are 1 kg rice per person per day. There is 0 kg of rice in stock. Rice costs 10 PKR per kg.
Total budget is 100,000 PKR.
"""
        initial_facts = extraction(
            [
                fact("shelter", "affected_people", 100, ["U-1"]),
                fact("shelter", "shelter_capacity", 100, ["U-1"]),
                fact("food", "ration_per_person_per_day", 1, ["U-1"], subject="rice", unit="kg"),
                fact("food", "food_stock", 0, ["U-1"], subject="rice", unit="kg"),
                fact("budget", "unit_cost", 10, ["U-1"], subject="rice", unit="kg"),
                fact("budget", "total_budget", 100000, ["U-1"]),
            ]
        )
        update_facts = extraction(
            [fact("budget", "unit_cost", 20, ["U-2"], subject="rice", unit="kg")]
        )
        state, provider = self.run_initial(text, [initial_facts, update_facts])
        self.assertEqual(state["plan"]["food"]["items"][0]["cost"], 5000)
        shelter_before = state["plan"]["shelter"]["total_people"]

        update_message = {
            "id": "U-2",
            "content": "Rice now costs 20 PKR per kg.",
            "status": "pending",
            "sender": "Supplier",
            "date": "2025-08-02",
        }
        with mock.patch.object(llm, "_post_json", provider):
            updated = pipeline.process_update([update_message], state)

        self.assertEqual(updated["plan"]["food"]["items"][0]["cost"], 10000)
        self.assertEqual(updated["plan"]["budget"]["planned_costs"]["food"], 10000)
        self.assertEqual(updated["plan"]["budget"]["total_planned_cost"], 10000)
        self.assertEqual(updated["plan"]["shelter"]["total_people"], shelter_before)


# ---------------------------------------------------------------------------
# Conflict resolution rules
# ---------------------------------------------------------------------------


class ConflictRuleTests(EngineTestCase):
    def test_lower_authority_report_is_superseded_even_if_newer(self):
        text = (
            "[O-1] 2025-08-01 — District Office\nThere are 800 people.\n\n"
            "[O-2] 2025-08-02 — Volunteer\nI think there are 300 people."
        )
        contents = extraction(
            [
                fact("shelter", "affected_people", 800, ["O-1"], authority="high"),
                fact("shelter", "affected_people", 300, ["O-2"], authority="low"),
            ]
        )
        state, _ = self.run_initial(text, [contents])

        self.assertEqual(state["plan"]["shelter"]["total_people"], 800)
        statuses = {
            item["value"]: item["status"]
            for item in state["facts"]
            if item["fact_type"] == "affected_people"
        }
        self.assertEqual(statuses[800], "accepted")
        self.assertEqual(statuses[300], "superseded")
        self.assertEqual(state["unresolved_conflicts"], [])


if __name__ == "__main__":
    unittest.main()
