"""The deterministic name-on-reaction scrubber (NAME GUARDRAIL as a code guarantee)."""
from django.test import SimpleTestCase

from voice.agent import _scrub_name_tic as scrub


class NameScrubTests(SimpleTestCase):
    def test_strips_name_glued_to_a_reaction(self):
        self.assertEqual(scrub("Thanks, Lena.", "Lena"), "Thanks.")
        self.assertEqual(scrub("Great question, John!", "John"), "Great question!")
        self.assertEqual(scrub("I understand, Trevor.", "Trevor"), "I understand.")
        self.assertEqual(scrub("No problem, Lena — I'll pass it on.", "Lena"),
                         "No problem — I'll pass it on.")
        self.assertEqual(scrub("Sure, John, I can help.", "John"), "Sure, I can help.")

    def test_leaves_greeting_and_identify_alone(self):
        self.assertEqual(scrub("Hi Lena, how can I help?", "Lena"), "Hi Lena, how can I help?")
        self.assertEqual(scrub("Am I speaking with Lena?", "Lena"), "Am I speaking with Lena?")
        self.assertEqual(scrub("Lena, can you confirm your email?", "Lena"),
                         "Lena, can you confirm your email?")

    def test_noop_without_name_or_match(self):
        self.assertEqual(scrub("Got it — I'll follow up.", "Lena"), "Got it — I'll follow up.")
        self.assertEqual(scrub("Thanks, Lena.", ""), "Thanks, Lena.")
        self.assertEqual(scrub("", "Lena"), "")

    def test_case_insensitive(self):
        self.assertEqual(scrub("thanks, lena!", "Lena"), "thanks!")
