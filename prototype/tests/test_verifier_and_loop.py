import copy
import unittest

from saudade.elicitation import ImageMemoryCue, apply_hitl_edits, elicit_world_from_memory
from saudade.si_loop import run_si_loop
from saudade.verifier import verify_world_spec


class VerifierAndSILoopTests(unittest.TestCase):
    def test_three_world_modes_elicit_and_verify_cleanly(self) -> None:
        real = elicit_world_from_memory(
            "Morning tram ride through Chiado past a corner bakery and hilltop bookshop.",
            image_cues=[ImageMemoryCue(filename="tram.jpg", caption="Yellow tram on cobblestone street")],
        )
        personal = elicit_world_from_memory(
            "Sunday afternoons under the banyan tree in my grandmother's village courtyard."
        )
        imaginary = elicit_world_from_memory(
            "Swimming through a glowing coral mermaid kingdom with starlight harps."
        )

        self.assertEqual(real["mode"], "real_city")
        self.assertEqual(personal["mode"], "personal_place")
        self.assertEqual(imaginary["mode"], "imaginary_world")

        for spec in (real, personal, imaginary):
            report = verify_world_spec(spec)
            self.assertTrue(report.passed, msg=f"Unexpected issues: {report.issues}")
            self.assertEqual(len(report.reachable_venues), len(spec["venues"]))

    def test_verifier_detects_and_si_loop_repairs_overlap_oob_and_interior_trap(self) -> None:
        base = elicit_world_from_memory("Grandmother's mango orchard and lantern veranda.")
        broken = copy.deepcopy(base)

        # Inject 1) overlap between venue 0 and 1, 2) out-of-bounds venue 2, 3) blocked spawn, 4) trapped interior
        broken["venues"][1]["x"] = broken["venues"][0]["x"] + 30
        broken["venues"][1]["y"] = broken["venues"][0]["y"] + 20
        broken["venues"][2]["x"] = broken["bounds"]["width"] - 40
        broken["playerSpawn"] = {"x": broken["venues"][0]["x"] + 20, "y": broken["venues"][0]["y"] + 20}
        broken["venues"][0]["interior"]["obstacles"].append(
            {"id": "trap-wall", "x": 16, "y": 320, "w": 728, "h": 40}
        )

        initial_report = verify_world_spec(broken)
        self.assertFalse(initial_report.passed)
        codes = {i.code for i in initial_report.errors()}
        self.assertIn("VENUE_OVERLAP", codes)
        self.assertIn("OUT_OF_BOUNDS", codes)
        self.assertIn("SPAWN_BLOCKED", codes)
        self.assertIn("INTERIOR_TRAP", codes)

        loop_result = run_si_loop(broken, max_iterations=6)
        self.assertTrue(loop_result.converged)
        self.assertTrue(loop_result.final_report.passed)
        self.assertLessEqual(loop_result.iterations_used, 6)
        self.assertGreaterEqual(len(loop_result.trace), 2)

    def test_hitl_edits_can_trigger_and_pass_si_verification(self) -> None:
        spec = elicit_world_from_memory("Evening music and pastries in a quiet town square.")
        edited = apply_hitl_edits(
            spec,
            {
                "title": "Saudade Custom Workshop Town",
                "mood": "lantern_evening",
                "venues": {
                    "0": {
                        "name": "Lantern Pastry Shop",
                        "x": 300,
                        "y": 140,
                        "memory": {"keepsake": "Cinnamon Star Cookie"},
                    }
                },
            },
        )
        self.assertEqual(edited["title"], "Saudade Custom Workshop Town")
        self.assertEqual(edited["mood"], "lantern_evening")
        self.assertEqual(edited["venues"][0]["memory"]["keepsake"], "Cinnamon Star Cookie")

        # HITL moved venue 0: its door and outside spawn must follow the building.
        moved = edited["venues"][0]
        self.assertEqual(moved["doorY"], moved["y"] + moved["h"])
        self.assertEqual(moved["doorX"], moved["x"] + moved["w"] // 2)
        res = run_si_loop(edited)
        self.assertTrue(res.converged)
        self.assertTrue(res.final_report.passed)

    def test_si_loop_halts_on_safety_violation_without_bypass(self) -> None:
        spec = elicit_world_from_memory("Sunny seaside boardwalk with ice cream.")
        unsafe = copy.deepcopy(spec)
        unsafe["venues"][0]["greeting"] = "Grab a rifle and go to the battlefield."
        res = run_si_loop(unsafe)
        self.assertFalse(res.converged)
        self.assertEqual(res.iterations_used, 1)
        self.assertIn("SAFETY_VIOLATION", [i.code for i in res.final_report.errors()])

    def test_si_loop_halts_cleanly_on_schema_errors_instead_of_crashing(self) -> None:
        spec = elicit_world_from_memory("Sunny seaside boardwalk with ice cream.")

        missing_bounds = copy.deepcopy(spec)
        del missing_bounds["bounds"]
        malformed_interior = copy.deepcopy(spec)
        malformed_interior["venues"][0]["interior"]["counter"] = {"x": 10}
        bad_obstacle = copy.deepcopy(spec)
        bad_obstacle["venues"][1]["interior"]["obstacles"].append({"id": "stool", "x": 5})

        for broken, expected in (
            (missing_bounds, "SCHEMA_INVALID_BOUNDS"),
            (malformed_interior, "SCHEMA_INVALID_INTERIOR"),
            (bad_obstacle, "SCHEMA_INVALID_INTERIOR"),
        ):
            res = run_si_loop(broken)
            self.assertFalse(res.converged)
            self.assertEqual(res.iterations_used, 1)
            self.assertEqual(res.trace[-1].actions_taken, ["halted_non_spatial_violation"])
            self.assertIn(expected, [i.code for i in res.final_report.errors()])

    def test_hitl_move_keeps_door_attached_to_venue(self) -> None:
        spec = elicit_world_from_memory("Grandmother's mango orchard and lantern veranda.")
        edited = apply_hitl_edits(spec, {"venues": {"0": {"y": 450}}})
        venue = edited["venues"][0]
        self.assertEqual(venue["doorY"], 600)
        self.assertEqual(venue["spawnOutside"], {"x": venue["doorX"], "y": 632})
        self.assertTrue(verify_world_spec(edited).passed)

    def test_verifier_flags_and_si_loop_repairs_detached_door(self) -> None:
        spec = elicit_world_from_memory("Grandmother's mango orchard and lantern veranda.")
        detached = copy.deepcopy(spec)
        # A hand-written move that forgets the door: walkable, but the door floats above the building.
        detached["venues"][0]["y"] = 450

        report = verify_world_spec(detached)
        self.assertIn("DOOR_MISALIGNED", [i.code for i in report.errors()])

        res = run_si_loop(detached)
        self.assertTrue(res.converged)
        self.assertIn("reset_door_spawn:" + detached["venues"][0]["id"], res.trace[0].actions_taken)

    def test_safety_check_covers_every_exported_text_field(self) -> None:
        spec = elicit_world_from_memory("Sunny seaside boardwalk with ice cream.")
        cases = (
            {"venues": {"0": {"proprietor": "The murder twins"}}},
            {"venues": {"1": {"memory": {"keepsake": "Loaded pistol"}}}},
        )
        for edits in cases:
            unsafe = apply_hitl_edits(spec, edits)
            res = run_si_loop(unsafe)
            self.assertFalse(res.converged, msg=f"Unsafe HITL edit passed: {edits}")
            self.assertIn("SAFETY_VIOLATION", [i.code for i in res.final_report.errors()])

        with_cue = copy.deepcopy(spec)
        with_cue["imageCues"] = [{"filename": "a.jpg", "caption": "beach", "tags": ["grenade"], "locationHint": ""}]
        self.assertIn("SAFETY_VIOLATION", [i.code for i in verify_world_spec(with_cue).errors()])


if __name__ == "__main__":
    unittest.main()
