"""Tests for the feed parsing and review extraction. Run with: python3 -m unittest discover tests"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import build  # noqa: E402


def films(description, duration=5400, strict=False):
    return [(r["film"], r["t"]) for r in build.timecoded_reviews(description, duration, strict=strict)]


class TimecodeTests(unittest.TestCase):
    def test_time_first_with_tabs_and_entities(self):
        desc = "Timecodes:\n00:00:00 Introduction\n00:09:15\tLa Bola Negra review\n00:18:26\tBox Office Top Ten\n00:31:54\tMartin McDonagh interview\n01:01:48\tI Play Rocky review&nbsp;"
        self.assertEqual(films(build.html_to_text(desc)), [("La Bola Negra", 555), ("I Play Rocky", 3708)])

    def test_frames_are_ignored(self):
        desc = "00:00:00:00 Introduction\n00:07:00:15\tPrimetime review\n01:09:06:12\tThe Devils review"
        self.assertEqual(films(desc), [("Primetime", 420), ("The Devils", 4146)])

    def test_label_before_time(self):
        desc = "Review: Nickel Boys – 03:03\nReview: We Live In Time – 49:39\nBest of the guests: 09:51\nInterview: Robert Eggers – 23:19"
        self.assertEqual(films(desc), [("Nickel Boys", 183), ("We Live In Time", 2979)])

    def test_label_then_whitespace_then_time(self):
        desc = "Forgotten Island review\t\t\t00:12:09\nStreet Fighter review\t\t\t01:04:06"
        self.assertEqual(films(desc), [("Forgotten Island", 729), ("Street Fighter", 3846)])

    def test_clip_ranges_use_the_first_time(self):
        desc = "Send Help review -  08:53 ( clip: 11:27 – 12:18\nUrchin Review: 03:39 (clip 05:37 – 06:10)"
        self.assertEqual(films(desc), [("Send Help", 533), ("Urchin", 219)])

    def test_mm_ss_ff_mistaken_for_hours(self):
        desc = "20:10:01 Box Office top 10\n33:10:01 Joy Ride review"
        self.assertEqual(films(desc, duration=4000), [("Joy Ride", 1990)])

    def test_dropped_hour_is_restored(self):
        desc = "38:38 Peter Sohn interview\n00:31 Mission Impossible review"
        self.assertEqual(films(desc, duration=4500), [("Mission Impossible", 3631)])

    def test_unlabelled_segments_are_skipped(self):
        desc = "00:00 Intro\n10:00 Box Office 10\n20:00 Laughter Lift\n30:00 What's On?\n40:00 Ad break\n50:00 Splitsville"
        self.assertEqual(films(desc), [("Splitsville", 3000)])

    def test_guests_without_the_word_interview(self):
        desc = "Simon talks to Kieran Culkin and Jesse Eisenberg about A Real Pain.\n27:31 Kieran Culkin and Jesse Eisenberg\n44:07 A Real Pain review"
        self.assertEqual(films(desc), [("A Real Pain", 2647)])

    def test_strict_mode_needs_review(self):
        desc = "02:08 The Holdovers\n25:21 Denis Villeneuve and Hans Zimmer\n30:00 Poor Things review"
        self.assertEqual(films(desc, strict=True), [("Poor Things", 1800)])

    def test_parts_collapse_to_the_first(self):
        ep = {"description": "Lurker review: p1 47’17\nLurker review pt 2: 1:00:53", "duration": 5000, "show": "take", "title": "x"}
        self.assertEqual([(r["film"], r["t"]) for r in build.extract_reviews(ep)], [("Lurker", 2837)])

    def test_single_stray_time_is_not_a_block(self):
        self.assertEqual(films("Doors open 19:30 for the Christmas show"), [])

    def test_extra_takes_segments_are_skipped(self):
        desc = (
            "00:00 Questions Schmestions\n05:00 One Frame Back: Films Set in Naples\n10:00 Oen Frame Back\n"
            "15:00 Five Question Film Club\n20:00 Weekend Watchlist / Weekend Notlist\n25:00 Pretentious, Moi?\n"
            "30:00 MORE Paul Mescal\n35:00 More Billy Crystal\n40:00 Redactor routine\n45:00 Hexed\n50:00 More Than Ever\n"
            "Simon talks to Billy Crystal about his new film."
        )
        self.assertEqual(films(desc), [("Hexed", 2700), ("More Than Ever", 3000)])

    def test_segment_names_are_dropped_even_when_reviewed(self):
        desc = "01:00 Bond-themed Questions Schmestions review\n02:00 Take It or Leave It review\n03:00 Midwinter Break review"
        self.assertEqual([f for f, _ in films(desc)], ["Midwinter Break"])

    def test_extra_takes_prefixes(self):
        desc = (
            "01:00 Bonus Review: Wendell and Wild\n02:00 Bonus Reiew: Kaliedoscope\n03:00 BONUS REVIEW: Inland\n"
            "04:00 Take It Or Leave It: You Decide – Succession\n05:00 Take It or Leave It\n06:00 Girls Girls Girls – bonus\n"
            "07:00 *SPOILER ALERT* Mark and Simon Spoil Everything: Wolf of Wall Street"
        )
        self.assertEqual(
            [f for f, _ in films(desc)],
            ["Wendell and Wild", "Kaliedoscope", "Inland", "Succession", "Girls Girls Girls", "Wolf of Wall Street"],
        )

    def test_reissues(self):
        desc = "01:00 Marie Antoinette reissue\n02:00 Amélie 25th anniversary rerelease\n03:00 Raging Bull (4k Restoration)\n04:00 Mean Streets 50th Anniversary\n05:00 Restoration review"
        found = build.timecoded_reviews(desc, 5400)
        self.assertEqual(
            [(r["film"], r["reissue"]) for r in found],
            [("Marie Antoinette", True), ("Amélie", True), ("Raging Bull", True), ("Mean Streets", True), ("Restoration", False)],
        )


class FallbackTests(unittest.TestCase):
    def test_quoted_titles(self):
        desc = "Mark reviews black comedy ‘The Menu,’ starring Anya Taylor-Joy, and ‘Armageddon Time’ - a personal story.\nEmail correspondence@kermodeandmayo.com"
        self.assertEqual([r["film"] for r in build.quoted_reviews(desc)], ["The Menu", "Armageddon Time"])

    def test_blurb(self):
        desc = "Become a Vanguardista on Patreon.\n\nThere’s Minotaur, an emotional political drama. Next up there’s a Tarantino film."
        self.assertEqual(build.blurb_for("Minotaur", desc), "There’s Minotaur, an emotional political drama.")


class OverrideTests(unittest.TestCase):
    def test_drop_rename_add(self):
        ep = {"date": "2026-04-02", "show": "take"}
        reviews = [{"film": "Head of Integrity", "t": None}, {"film": "Orindary Angels", "t": 10}]
        overrides = {
            "drop": [{"episode": "2026-04-02", "film": "Head of Integrity"}],
            "rename": [{"from": "Orindary Angels", "to": "Ordinary Angels"}],
            "add": [{"episode": "2026-04-02", "film": "Fuze"}],
            "tv": ["Fuze"],
        }
        out = build.apply_overrides(ep, reviews, overrides)
        self.assertEqual([(r["film"], r.get("tv", False)) for r in out], [("Ordinary Angels", False), ("Fuze", True)])


class SealerTests(unittest.TestCase):
    def test_round_trip_and_stability(self):
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        except ImportError:
            self.skipTest("cryptography not installed")
        import base64

        sealer = build.Sealer("test passphrase")
        sealed = sealer.seal("https://example.com/a.mp3")
        self.assertEqual(sealed, sealer.seal("https://example.com/a.mp3"))
        raw = base64.b64decode(sealed)
        self.assertEqual(AESGCM(sealer.key).decrypt(raw[:12], raw[12:], None), b"https://example.com/a.mp3")


class TwinTests(unittest.TestCase):
    @staticmethod
    def ep(title, day, desc, source):
        import datetime as dt
        published = dt.datetime(2026, 11, day, 15, 30, tzinfo=dt.timezone.utc)
        return {"title": title, "published": published, "date": published.date().isoformat(), "description": desc,
                "duration": 5000, "show": "take", "source": source, "audio": f"https://example.com/{source}{day}.mp3"}

    def test_bonus_episode_does_not_steal_the_twin(self):
        main = self.ep("Is Ebenezer Good?", 12, "07:46 How to Rob a Bank review\n40:13 Ebenezer review", "main")
        # The bonus episode comes first in the feed and shares a word with the main title.
        bonus = self.ep("Was Mark wrong about Marie Antoinette? Is it good?", 12, "15:51 Prima Facie\n29:06 Marie Antoinette reissue", "extra")
        ad_free = self.ep("Is Ebenezer Good? (Ad-Free)", 12, "07:46 How to Rob a Bank review\n40:13 Ebenezer review", "extra")
        twins = build.pair_twins([bonus, ad_free], [main])
        self.assertIs(twins[id(main)], ad_free)

    def test_twin_found_by_films_when_titles_differ(self):
        main = self.ep("Does WILD HORSE NINE beat BANSHEES?", 5, "09:15 La Bola Negra review\n47:06 Wild Horse Nine review", "main")
        ad_free = self.ep("Martin McDonagh is back", 5, "09:15 La Bola Negra review\n47:06 Wild Horse Nine review", "extra")
        self.assertIs(build.pair_twins([ad_free], [main])[id(main)], ad_free)

    def test_forced_pair(self):
        main = self.ep("Deadpool & Wolverine: Top or tiresome?", 26, "10:00 Deadpool and Wolverine review\n20:00 The Echo review", "main")
        wrong_notes = self.ep("SOMETHING ABOUT DEADPOOL OR Brat summer? (Ad free)", 25, "10:00 Twisters review\n20:00 Thelma review", "extra")
        self.assertEqual(build.pair_twins([wrong_notes], [main]), {})
        forced = [{"episode": main["date"], "private_title": "something about deadpool"}]
        self.assertIs(build.pair_twins([wrong_notes], [main], forced)[id(main)], wrong_notes)

    def test_build_marks_unpaired_extras_as_bonus(self):
        public = FeedTests.FEED
        private = public.replace(b"Big week", b"Big week (Ad-Free)").replace(b"<item><title>Trailer", (
            b"<item><title>Is Blade Runner 2099 any good?</title><pubDate>Thu, 26 Nov 2026 16:00:00 -0000</pubDate>"
            b"<description>18:38 Hexed\n27:46 One Frame Back</description><enclosure url=\"https://example.com/b.mp3\"/></item>"
            b"<item><title>Trailer"))
        out = build.build(public, private, None, use_network=False, today=__import__("datetime").date(2026, 11, 28))
        self.assertEqual(sorted((e["id"], e["show"]) for e in out["episodes"]), [("2026-11-26", "take"), ("2026-11-26-bonus", "bonus")])
        self.assertEqual([(r["film"], r["ep"]) for r in out["reviews"]], [("Minotaur", "2026-11-26"), ("Hexed", "2026-11-26-bonus")])


class FeedTests(unittest.TestCase):
    FEED = b"""<?xml version="1.0"?>
<rss xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"><channel>
<item><title>Trailer</title><itunes:episodeType>trailer</itunes:episodeType><pubDate>Thu, 26 Nov 2026 15:30:00 -0000</pubDate></item>
<item><title>SHRINK THE BOX: Frasier</title><pubDate>Thu, 26 Nov 2026 15:30:00 -0000</pubDate></item>
<item><title>Big week</title><pubDate>Thu, 26 Nov 2026 15:30:00 -0000</pubDate><itunes:duration>01:17:16</itunes:duration>
<description>00:04:49 Minotaur review
00:15:43 Box Office Top Ten</description><enclosure url="https://example.com/a.mp3" type="audio/mpeg"/></item>
</channel></rss>"""

    def test_parse(self):
        eps = build.parse_feed(self.FEED, "main")
        self.assertEqual(len(eps), 1)
        self.assertEqual((eps[0]["date"], eps[0]["duration"], eps[0]["audio"]), ("2026-11-26", 4636, "https://example.com/a.mp3"))
        self.assertEqual([r["film"] for r in build.extract_reviews(eps[0])], ["Minotaur"])


if __name__ == "__main__":
    unittest.main()
