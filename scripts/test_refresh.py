import datetime as dt
import sys
import unittest
from unittest.mock import patch

import refresh

TODAY = dt.date(2026, 12, 16)
EMPTY = {"asOf": "2026-12-16", "prs": 0, "merged": 0, "commits": 0, "repos": 0}


class MonthToDateTest(unittest.TestCase):
    def test_counts_prs_and_unique_repos(self):
        prs = [
            {"repo": "a", "mergedAt": "2026-12-10", "commits": 2},
            {"repo": "b", "mergedAt": None, "commits": 3},
            {"repo": "a", "mergedAt": "2026-12-13", "commits": 1},
        ]
        with patch.object(refresh, "pull_month", return_value=prs) as pull:
            self.assertEqual(refresh.pull_month_to_date(TODAY),
                             {**EMPTY, "prs": 3, "merged": 2, "commits": 6, "repos": 2})
            pull.assert_called_once_with("2026-12")

    def test_empty_month(self):
        with patch.object(refresh, "pull_month", return_value=[]):
            self.assertEqual(refresh.pull_month_to_date(TODAY), EMPTY)

    def test_scheduled_refresh_publishes_only_changed_snapshot(self):
        for old in (None, EMPTY):
            with (
                self.subTest(previous=old),
                patch.object(sys, "argv", ["refresh.py", "--if-stale", "--publish"]),
                patch.object(refresh.dt, "date") as date,
                patch.object(refresh, "published_data", return_value={"seriesEnd": "2026-11", "monthToDate": old}),
                patch.object(refresh.db, "pulled_through", return_value="2026-11"),
                patch.object(refresh, "pull") as complete_pull,
                patch.object(refresh, "pull_month_to_date", return_value=EMPTY) as mtd_pull,
                patch.object(refresh.db, "save_month_to_date") as save,
                patch.object(refresh, "publish") as publish,
            ):
                date.today.return_value = TODAY
                refresh.main()
                complete_pull.assert_not_called()
                mtd_pull.assert_called_once_with(TODAY)
                save.assert_called_once_with(EMPTY)
                if old is None:
                    publish.assert_called_once_with("2026-11", EMPTY)
                else:
                    publish.assert_not_called()

    def test_offline_build_omits_last_months_card(self):
        january_first = dt.date(2027, 1, 1)
        with (
            patch.object(sys, "argv", ["refresh.py", "--skip-pull"]),
            patch.object(refresh.dt, "date") as date,
            patch.object(refresh.db, "month_to_date", return_value=EMPTY),
            patch.object(refresh, "build") as build,
            patch.object(refresh, "pull_month_to_date") as mtd_pull,
        ):
            date.today.return_value = january_first
            refresh.main()
            mtd_pull.assert_not_called()
            build.assert_called_once_with("2026-12", None)


if __name__ == "__main__":
    unittest.main()
