"""Native capture-policy regression tests; never open an app or send prompts."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

HELPER = Path(__file__).resolve().parents[1] / "mac_ai_bridge/macos_ui.swift"

@unittest.skipUnless(sys.platform == "darwin", "requires macOS Swift frameworks")
class CopilotCaptureTests(unittest.TestCase):
    def simulate(self, samples):
        result = subprocess.run(
            ["/usr/bin/swift", str(HELPER), "--copilot-policy-fixtures"],
            input=json.dumps(samples), text=True, capture_output=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_truncated_clipboard_is_rejected_and_complete_ax_is_used(self):
        self.assertEqual(self.simulate([{
            "validate": True,
            "title": "Outlook works. Sign-in loop? License? Final ending.",
            "fragments": ["Outlook works.", "Sign-in loop?", "License?", "Final ending."],
            "copy": "Outlor works. Sign-in loop?",
        }]), ["ax:Outlook works. Sign-in loop? License? Final ending."])

    def test_real_text_needs_eight_stable_seconds_and_completion_control(self):
        self.assertEqual(self.simulate([
            {"at": 0, "text": "A complete reply."},
            {"at": 8, "text": "A complete reply."},
            {"at": 10, "text": "A complete reply.", "completed": True},
        ]), ["wait", "wait", "capture"])

    def test_active_generation_resets_stability_timer(self):
        self.assertEqual(self.simulate([
            {"at": 0, "text": "Reply", "completed": True},
            {"at": 10, "text": "Reply", "completed": True, "generating": True},
            {"at": 16, "text": "Reply", "completed": True},
            {"at": 18, "text": "Reply", "completed": True},
        ]), ["wait", "wait", "wait", "capture"])

    def test_real_text_continues_past_initial_placeholder_limit_but_not_global_cap(self):
        self.assertEqual(self.simulate([
            {"at": 0, "text": "• • ."},
            {"at": 18, "text": "Real reply"},
            {"at": 30, "text": "Real reply", "generating": True},
            {"at": 180, "text": "Real reply", "completed": True},
        ]), ["wait", "wait", "wait", "fail:timeout"])

    def test_incomplete_ax_and_garbled_evidence_are_not_returned(self):
        self.assertEqual(self.simulate([
            {"validate": True, "title": "First. Last.", "fragments": ["First."], "copy": "First."},
            {"validate": True, "title": "Broken \ufffd reply", "fragments": ["Broken \ufffd reply"]},
            {"validate": True, "title": "• • .", "fragments": ["• • ."]},
        ]), ["fail:unverified", "fail:unverified", "fail:unverified"])

    def test_complete_copy_preserves_newlines_and_the_last_bullet(self):
        reply = "Outlook works.\nSign-in loop?\nLicense?\nFinal ending."
        self.assertEqual(self.simulate([{
            "validate": True, "title": "Outlook works. Sign-in loop? License? Final ending.",
            "fragments": ["Outlook works.", "Sign-in loop?", "License?", "Final ending."],
            "copy": reply,
        }]), ["copy:" + reply])

    def test_punctuation_corruption_is_not_accepted_as_valid_copy(self):
        self.assertEqual(self.simulate([{
            "validate": True, "title": "Outlook works. Final ending.",
            "fragments": ["Outlook works.", "Final ending."],
            "copy": "Outlook works?? Final ending.",
        }]), ["ax:Outlook works. Final ending."])

    def test_scrolled_pages_require_exact_overlap_without_dropping_repeated_lines(self):
        self.assertEqual(self.simulate([
            {"stitch": True, "previous": ["First", "Repeated", "Middle"], "page": ["Middle", "Repeated", "Last"]},
            {"stitch": True, "previous": ["First", "Middle"], "page": ["Missing overlap", "Last"]},
        ]), ["First\nRepeated\nMiddle\nRepeated\nLast", "fail:overlap"])

    def test_ax_render_preserves_inline_text_and_list_structure_without_toolbar(self):
        self.assertEqual(self.simulate([{"render": {
            "role": "AXGroup", "children": [
                {"role": "AXHeading", "text": "Copilot said:"},
                {"role": "AXGroup", "children": [
                    {"role": "AXStaticText", "text": "If you "},
                    {"role": "AXGroup", "children": [{"role": "AXStaticText", "text": "can"}]},
                    {"role": "AXStaticText", "text": ", then:"}]},
                {"role": "AXList", "children": [{"role": "AXGroup", "children": [
                    {"role": "AXListMarker", "text": " • "},
                    {"role": "AXStaticText", "text": "Final bullet."}]}]},
                {"role": "AXToolbar", "children": [{"role": "AXStaticText", "text": "Chrome"}]},
            ]}}]), ["If you can, then:\n\n• Final bullet."])

    def test_loading_dots_fail_after_twenty_seconds_not_success(self):
        self.assertEqual(self.simulate([
            {"at": 0, "text": "• • ."},
            {"at": 8, "text": "• • ."},
            {"at": 20, "text": "• • ."},
        ]), ["wait", "wait", "fail:placeholder"])

if __name__ == "__main__":
    unittest.main()
