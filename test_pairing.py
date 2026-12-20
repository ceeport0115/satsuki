"""以獨立暫存資料夾、模擬影片及實際壓縮檔驗證外掛字幕配對。"""
from dataclasses import replace
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import engine
import pairing


class PairingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pairing_", dir=Path(__file__).resolve().parent)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def file(self, name, data=b"subtitle"):
        path = self.root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(data)
        return path

    def archive(self, name, entries):
        path = self.root / name
        with zipfile.ZipFile(path, "w") as f:
            for member, data in entries.items():
                f.writestr(member, data)
        return path

    def test_batch_files_and_archive(self):
        one = self.file("影片/橘子 S01E01 1080p.mkv")
        two = self.file("影片/橘子 S01E02 1080p.mp4")
        three = self.file("影片/橘子 S01E03 1080p.m4v")
        archive = self.archive("整季字幕.zip", {
            "EP01.zh-TW.srt": b"\xef\xbb\xbfhello",
            "字幕/橘子 [01].ja.ass": b"japanese",
            "橘子 第２集.zh-Hant.forced.srt": b"forced",
            "en/第3話.vtt": b"WEBVTT",
            "無關.txt": b"skip",
        })
        original = self.file("字幕/第三集.繁中.ssa", b"old")
        files = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        with patch.object(engine, "preview", side_effect=AssertionError("規劃時讀取了字幕")):
            plan = pairing.plan([self.root, one, archive, self.root / "影片"])
        self.assertEqual(len(plan), 5, plan)
        self.assertFalse(any(row.issue for row in plan), plan)
        self.assertEqual(set(files), {p for p in self.root.rglob("*") if p.is_file()})
        expected = {
            one.with_suffix(".zh-TW.srt"): b"\xef\xbb\xbfhello",
            one.with_suffix(".ja.ass"): b"japanese",
            two.with_suffix(".zh-Hant.forced.srt"): b"forced",
            three.with_suffix(".en.vtt"): b"WEBVTT",
            three.with_suffix(".繁中.ssa"): b"old",
        }
        done, errors = pairing.apply(plan)
        self.assertFalse(errors, errors)
        self.assertEqual({p: p.read_bytes() for p in done}, expected)
        self.assertTrue(all(p.read_bytes() == data for p, data in files.items()))
        self.assertTrue(original.exists())
        self.assertFalse(list(self.root.rglob("*.part")))

    def test_single_episode_from_archive(self):
        v = self.file("第一季/劇名 S01E02.mkv")
        self.archive("劇名 S01E02.zip", {"zh-TW.srt": b"tw", "ja.srt": b"ja"})
        rows = pairing.plan(self.root)
        done, issues = pairing.apply(rows)
        self.assertFalse(issues, issues)
        self.assertEqual(set(done), {v.with_suffix(".zh-TW.srt"), v.with_suffix(".ja.srt")})

    def test_ambiguous_range_and_resolution(self):
        self.file("劇名 S01E01.mkv")
        self.file("劇名 S02E01.mp4")
        self.file("劇名 S01E02.mkv")
        for path in ("EP01.srt", "S02E02.srt", "S01E01-E02.srt", "S01E01E02.srt",
                     "S01E02.5.ass", "片名不符 EP02.ass", "影片 [1080p] [x265].srt"):
            self.file(path)
        self.archive("EP01-12.zip", {"ja.srt": b"no"})
        rows = pairing.plan(self.root)
        self.assertEqual(len(rows), 8)
        self.assertTrue(all(row.issue for row in rows), rows)
        self.assertFalse(pairing.apply(rows)[0])

    def test_parent_season_and_duplicate_outputs(self):
        first = self.file("Season 1/劇名 EP01.mkv")
        second = self.file("Season 2/劇名 EP01.mkv")
        self.archive("Season 2.zip", {"劇名 [01].zh.srt": b"tw"})
        self.file("字幕一/劇名 S01E01.ja.srt")
        self.file("字幕二/劇名 S01E01.ja.srt")
        done, issues = pairing.apply(pairing.plan(self.root))
        self.assertEqual(done, [second.with_suffix(".zh.srt")])
        self.assertEqual(len(issues), 2)
        self.assertFalse(first.with_suffix(".ja.srt").exists())

    def test_conflict_and_stale_plan(self):
        v = self.file("測試 S01E01.mkv")
        s = self.file("EP01.srt")
        plan = pairing.plan([s, v])
        target = v.with_suffix(".srt")
        target.write_bytes(b"old")
        self.assertFalse(pairing.apply(plan)[0])
        self.assertEqual(target.read_bytes(), b"old")
        existing = pairing.plan([target, v])
        self.assertTrue(existing[0].issue)
        target.unlink()
        s.write_bytes(b"new data")
        self.assertFalse(pairing.apply(plan)[0])
        plan = pairing.plan(self.root)
        v.write_bytes(b"different")
        self.assertFalse(pairing.apply(plan)[0])
        self.assertFalse(target.exists())

    def test_archive_errors_do_not_block_good_results(self):
        v = self.file("Movie.2026.MKV")
        self.file("字幕/Movie.2026.en-US.sdh.srt")
        self.archive("bad.zip", {"../Movie.2026.ja.srt": b"blocked"})
        self.file("corrupt.zip", b"bad zip")
        done, issues = pairing.apply(pairing.plan(self.root))
        self.assertEqual(done, [v.with_suffix(".en-US.sdh.srt")])
        self.assertEqual(len(issues), 2, issues)

    def test_apply_selection_and_preview_failure(self):
        v = self.file("S01E01.mkv")
        self.archive("EP01.zip", {"ja.srt": b"jp", "en.srt": b"en"})
        rows = pairing.plan(self.root)
        self.assertEqual(len(rows), 2)
        with patch.object(engine, "preview", side_effect=engine.PasswordRequired("需要密碼")):
            done, issues = pairing.apply(rows[:1])
            self.assertFalse(done)
            self.assertEqual(len(issues), 1)
        done, _ = pairing.apply(rows[:1])
        self.assertEqual(done, [v.with_suffix(".en.srt")])
        self.assertFalse(v.with_suffix(".ja.srt").exists())

    def test_cancel_and_invalid_target(self):
        self.file("S01E01.mkv")
        self.file("EP01.ass")
        with self.assertRaises(engine.Cancelled):
            pairing.plan(self.root, cancel=lambda: True)
        rows = pairing.plan(self.root)
        self.assertFalse(pairing.apply(rows, cancel=lambda: True)[0])
        self.assertFalse(pairing.apply([replace(rows[0], target=self.root / "other.exe")])[0])
        self.assertFalse((self.root / "other.exe").exists())

    def test_size_limit_and_no_following_links(self):
        self.file("S01E01.mkv")
        self.file("EP01.srt", b"")
        target = self.file("original.txt")
        with (self.root / "EP01.ass").open("wb") as f:
            f.truncate(pairing._LIMIT + 1)
        try:
            os.symlink(target, self.root / "EP01.vtt")
        except OSError:
            pass
        rows = pairing.plan(self.root)
        self.assertGreaterEqual(len(rows), 2)
        self.assertTrue(all(row.issue for row in rows))
        self.assertFalse(pairing.apply(rows)[0])


if __name__ == "__main__":
    unittest.main()
