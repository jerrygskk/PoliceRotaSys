"""春節停止輪番：推算、快照、接續、版面、匯出。⚠️ 姓名一律虛構。

停輪那幾天輪番群組印空白、番號暫停不推進；跨月由兩個月各填當月日期，
接續上月時扣掉上月停輪的天數（DEVELOPER §2）。
"""
import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from openpyxl import load_workbook

from export import xlsx_writer
from lib import db_seed, plan
from lib.layout_model import Entry, Section, build_sheet
from lib.rota import RangeError, make_group, parse_stop_days, rota_month
from tests.test_plan import UNIT, _PlanTestCase, block_named

PAPER_REST = {6, 7, 13, 14, 19, 20}

try:
    from export import pdf_writer
    HAS_QT = True
except ImportError:  # pragma: no cover - 取決於環境
    HAS_QT = False


class TestParseStopDays(unittest.TestCase):
    def test_single_range(self):
        self.assertEqual(parse_stop_days("30-31", 31), (30, 31))

    def test_several_segments_are_sorted(self):
        self.assertEqual(parse_stop_days("5,1-2", 28), (1, 2, 5))

    def test_beyond_the_month_is_refused(self):
        with self.assertRaisesRegex(RangeError, "只有 28 天"):
            parse_stop_days("28-29", 28)

    def test_letters_are_refused(self):
        with self.assertRaisesRegex(RangeError, "日期數字"):
            parse_stop_days("A-C", 31)

    def test_empty_is_refused(self):
        with self.assertRaises(RangeError):
            parse_stop_days("  ", 31)

    def test_duplicates_are_refused(self):
        with self.assertRaises(RangeError):
            parse_stop_days("1-3,2", 31)


class TestRotaWithStops(unittest.TestCase):
    def setUp(self):
        self.group = make_group("大輪番", "rotate", "1-20", PAPER_REST)

    def test_no_stops_is_unchanged(self):
        self.assertEqual(
            rota_month(self.group, {"a": 3}, 2027, 1),
            rota_month(self.group, {"a": 3}, 2027, 1, frozenset()),
        )

    def test_stopped_days_are_blank_and_rotation_pauses(self):
        days = rota_month(self.group, {"a": 1}, 2027, 1, {3, 4})["a"]
        self.assertIsNone(days[2])
        self.assertIsNone(days[3])
        self.assertEqual(days[1].seq, 2)
        self.assertEqual(days[4].seq, 3)      # 1/5 接著 1/2 的下一格

    def test_rest_slots_pause_too(self):
        """休也是一格：停輪前一天是第 5 格，恢復那天輪到第 6 格的休。"""
        days = rota_month(self.group, {"a": 5}, 2027, 1, {2})["a"]
        self.assertEqual(days[0].seq, 5)
        self.assertIsNone(days[1])
        self.assertTrue(days[2].is_rest)
        self.assertEqual(days[2].seq, 6)

    def test_short_cycle_only_pauses(self):
        """停輪天數比循環還長，也只是暫停，不會被取餘數吃掉。"""
        short = make_group("小", "rotate", "1-3")
        days = rota_month(short, {"a": 1}, 2027, 1, {2, 3, 4, 5})["a"]
        self.assertEqual(days[0].seq, 1)
        self.assertEqual(days[5].seq, 2)

    def test_several_segments(self):
        days = rota_month(self.group, {"a": 1}, 2027, 1, {2, 5})["a"]
        self.assertEqual([d.seq if d else None for d in days[:6]], [1, None, 2, 3, None, 4])

    def test_fixed_group_ignores_stops(self):
        fixed = make_group("固定番", "fixed", "21-28")
        days = rota_month(fixed, {"a": 2}, 2027, 1, {1, 2})["a"]
        self.assertTrue(all(d is not None and d.seq == 2 for d in days))


class TestPlanStopDays(_PlanTestCase):
    def jan(self, stop_days=(), rotate_start=1):
        return plan.create_plan(self.conn, 2027, 1, self.tpl,
                                self.full_seeds(rotate_start), stop_days=stop_days)

    def test_snapshot_keeps_the_stop_days(self):
        self.jan([31, 30])
        self.assertEqual(plan.stop_days_of(plan.load_snapshot(self.conn, 2027, 1)), [30, 31])

    def test_old_snapshot_without_the_key_means_no_stop(self):
        self.jan()
        snap = plan.load_snapshot(self.conn, 2027, 1)
        snap.pop("stop_days")
        self.conn.execute("UPDATE Month_Plan SET snapshot = ?",
                          (json.dumps(snap, ensure_ascii=False),))
        self.assertEqual(plan.stop_days_of(plan.load_snapshot(self.conn, 2027, 1)), [])
        plan.build_sheet_for(self.conn, 2027, 1, UNIT)

    def test_spring_festival_across_months(self):
        """1/29 第 1 格，1 月停 30-31、2 月停 1-2 → 2/3 第 2 格。"""
        self.jan([30, 31], rotate_start=13)
        name = db_seed.SEED_MEMBERS[0]
        jan = block_named(plan.build_sheet_for(self.conn, 2027, 1, UNIT), "大輪番")
        col = next(c for c in jan.columns if c.header == name)
        self.assertEqual(col.cells[28].text, "01")
        self.assertEqual(col.cells[29].text, "")
        self.assertEqual(col.cells[30].text, "")

        plan.create_chained_plan(self.conn, 2027, 2, stop_days=[1, 2])
        self.assertEqual(self.rotate_of(2027, 2)[name], 2)
        feb = block_named(plan.build_sheet_for(self.conn, 2027, 2, UNIT), "大輪番")
        col = next(c for c in feb.columns if c.header == name)
        self.assertEqual(col.cells[0].text, "")
        self.assertEqual(col.cells[1].text, "")
        self.assertEqual(col.cells[2].text, "02")

    def test_last_months_stop_days_are_not_carried_over(self):
        self.jan([30, 31])
        plan.create_chained_plan(self.conn, 2027, 2)
        self.assertEqual(plan.stop_days_of(plan.load_snapshot(self.conn, 2027, 2)), [])

    def test_whole_month_stopped_advances_nothing(self):
        self.jan(range(1, 32), rotate_start=7)
        plan.create_chained_plan(self.conn, 2027, 2)
        self.assertEqual(self.rotate_of(2027, 2)[db_seed.SEED_MEMBERS[0]], 7)

    def test_prefill_from_previous_counts_the_stops(self):
        self.jan([30, 31], rotate_start=13)
        seeds, _ = plan.prefill_from_previous(self.conn, 2027, 2, self.tpl)
        self.assertEqual(seeds[self.gid["大輪番"]][self.members[0]], 2)

    def test_fixed_groups_still_print_their_code(self):
        self.jan(range(1, 32))
        sheet = plan.build_sheet_for(self.conn, 2027, 1, UNIT)
        fixed = block_named(sheet, "固定番")
        self.assertTrue(all(c.code for c in fixed.columns))

    def test_invalid_stop_days_are_refused(self):
        with self.assertRaisesRegex(plan.PlanError, "超出範圍"):
            plan.create_plan(self.conn, 2027, 2, self.tpl, self.full_seeds(),
                             stop_days=[29])
        with self.assertRaisesRegex(plan.PlanError, "重複"):
            plan.create_plan(self.conn, 2027, 2, self.tpl, self.full_seeds(),
                             stop_days=[1, 1])

    def test_failed_overwrite_keeps_the_old_month(self):
        """⚠️ 驗證沒過不得先刪舊：停輪日期、配對、規則都要原封不動。"""
        self.jan([30, 31])
        plan.create_plan(self.conn, 2027, 2, self.tpl, self.full_seeds(), stop_days=[1, 2])
        before = {m: plan.get_plan(self.conn, 2027, m)["snapshot"] for m in (1, 2)}
        with self.assertRaises(plan.PlanError):
            plan.create_plan(self.conn, 2027, 1, self.tpl, self.full_seeds(5),
                             overwrite=True, stop_days=[32])
        with self.assertRaises(plan.PlanError):
            plan.create_chained_plan(self.conn, 2027, 2, overwrite=True, stop_days=[2, 2])
        for m in (1, 2):
            self.assertEqual(plan.get_plan(self.conn, 2027, m)["snapshot"], before[m])


def stopped_sheet():
    group = make_group("大輪番", "rotate", "1-20", PAPER_REST)
    seeds = {f"員{i:02d}": i for i in range(1, 6)}
    result = rota_month(group, seeds, 2027, 2, {1, 2})
    rotate = Section("大輪番", tuple(Entry(w, slots=result[w]) for w in seeds))
    fixed = Section("固定番", tuple(Entry(f"固{i}", code=str(20 + i)) for i in range(1, 3)))
    return build_sheet(UNIT, 2027, 2, [rotate, fixed])


class TestLayoutAndExport(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory(prefix="rota-stop-")
        self.dir = Path(self._temp.name)
        self.sheet = stopped_sheet()

    def tearDown(self):
        self._temp.cleanup()

    def test_stopped_cells_are_blank_in_the_model(self):
        col = block_named(self.sheet, "大輪番").columns[0]
        self.assertEqual([c.text for c in col.cells[:3]], ["", "", "01"])

    def test_xlsx_writes_nothing_on_stopped_days(self):
        """匯出以 ``text or None`` 寫入，讀回是 None 不是空字串。"""
        path = str(self.dir / "out.xlsx")
        xlsx_writer.write_sheet(self.sheet, path)
        ws = load_workbook(path).active
        col = self.sheet.columns.index(block_named(self.sheet, "大輪番").columns[0]) + 1
        self.assertIsNone(ws.cell(row=xlsx_writer.ROW_FIRST_DAY, column=col).value)
        self.assertEqual(ws.cell(row=xlsx_writer.ROW_FIRST_DAY + 2, column=col).value, "01")

    @unittest.skipUnless(HAS_QT, "需要 PySide6")
    def test_pdf_renders(self):
        path = str(self.dir / "out.pdf")
        pdf_writer.write_sheet(self.sheet, path)
        self.assertTrue(Path(path).read_bytes().startswith(b"%PDF"))


if __name__ == "__main__":
    unittest.main()
