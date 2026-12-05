"""Offline tests for scripts/lookup.py. Run from the skill folder: python3 -m unittest discover tests"""
import os
import re
import sys
import unittest
from datetime import date
from urllib.parse import unquote
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import lookup  # noqa: E402


def street(direction, name, suffix=None):
    return lookup.row_street({"direction": direction, "streetname": name, "suffix": suffix})


def matches(query, *row):
    return lookup.StreetQuery(query).matches(street(*row))


class StreetMatching(unittest.TestCase):
    def test_direction_and_suffix(self):
        self.assertTrue(matches("N Clark St", "N", "CLARK", "ST"))
        self.assertTrue(matches("North Clark Street", "N", "CLARK", "ST"))
        self.assertTrue(matches("Clark Street N", "N", "CLARK", "ST"))
        self.assertFalse(matches("N Clark St", "S", "CLARK", "ST"))
        self.assertTrue(matches("Clark", "S", "CLARK", "ST"))
        self.assertFalse(matches("Wabash St", "S", "WABASH", "AVE"))

    def test_spellings_the_city_uses(self):
        for query in ("King Dr", "S King Dr", "MLK Dr", "Martin Luther King Dr", "Dr. Martin Luther King Jr. Drive"):
            self.assertTrue(matches(query, "S", "DR MARTIN LUTHER KING JR", "DR"), query)
        self.assertTrue(matches("LaSalle St", "N", "LA SALLE", "ST"))
        self.assertTrue(matches("Saint Louis Ave", "S", "ST LOUIS", "AVE"))
        self.assertTrue(matches("St. Louis", "S", "ST LOUIS", "AVE"))
        self.assertTrue(matches("N Broadway St", "N", "BROADWAY"))
        self.assertTrue(matches("O'Hare", "W", "OHARE AIRPORT"))
        self.assertTrue(matches("Lake Shore Dr", "N", "JEAN BAPTISTE POINTE DUSABLE LAKE SHORE", "DR"))
        self.assertTrue(matches("DuSable Lake Shore Drive", "S", "LAKE SHORE", "DR"))
        self.assertTrue(matches("Ida B Wells Dr", "W", "CONGRESS", "PKWY"))
        self.assertTrue(matches("Avenue O", "S", "AVENUE O"))
        self.assertTrue(matches("31st St", "W", "31ST", "ST"))
        self.assertTrue(matches("31 St", "W", "31ST", "ST"))
        self.assertFalse(matches("King Dr", "N", "KINGSBURY", "ST"))

    def test_levels(self):
        self.assertTrue(matches("Lower Wacker Dr", "E", "WACKER LOWER", "DR"))
        self.assertFalse(matches("Lower Wacker Dr", "E", "WACKER", "DR"))
        self.assertTrue(matches("Wacker Dr", "E", "WACKER LOWER", "DR"))
        self.assertTrue(matches("Upper Wacker Dr", "E", "WACKER", "DR"))
        self.assertFalse(matches("Upper Wacker Dr", "E", "WACKER LOWER", "DR"))

    def test_direction_words_inside_names(self):
        self.assertTrue(matches("North", "W", "NORTH", "AVE"))
        self.assertTrue(matches("North Ave", "W", "NORTH", "AVE"))
        self.assertFalse(matches("North", "N", "CLARK", "ST"))
        self.assertFalse(matches("North Ave", "N", "CLARK", "ST"))
        self.assertTrue(matches("North Park Ave", "N", "NORTH PARK", "AVE"))
        self.assertTrue(matches("South Water St", "E", "SOUTH WATER", "ST"))
        self.assertTrue(matches("Lincoln Park West", "N", "LINCOLN PARK WEST"))

    def test_rejects_direction_or_suffix_only(self):
        for query in ("N", "S", "St", "Street", "Ave", "Lower", "", "   "):
            with self.assertRaises(ValueError, msg=query):
                lookup.StreetQuery(query)

    def test_streets_named_with_suffix_words(self):
        self.assertTrue(matches("S Avenue N", "S", "AVENUE N"))
        self.assertTrue(matches("Avenue N", "S", "AVENUE N"))
        self.assertTrue(matches("W Court Pl", "W", "COURT", "PL"))
        self.assertTrue(matches("S Boulevard Way", "S", "BOULEVARD", "WAY"))

    def test_rejects_intersections(self):
        for query in ("Clark & Addison", "Clark and Addison", "Clark/Addison", "N Clark St & W Addison St",
                      "Clark at Addison", "Clark @ Addison"):
            with self.assertRaises(ValueError, msg=query):
                lookup.StreetQuery(query)


class HouseNumbers(unittest.TestCase):
    def test_block(self):
        query = lookup.StreetQuery("3712 N Clark St")
        self.assertEqual(query.block, (3700, 3799))
        self.assertEqual(query.describe(), "3700 block of N Clark St")
        self.assertTrue(query.matches(street("N", "CLARK", "ST")))
        self.assertTrue(query.block_overlaps({"streetnumberfrom": "3700", "streetnumberto": "3730"}))
        self.assertTrue(query.block_overlaps({"streetnumberfrom": "3650", "streetnumberto": "3710"}))
        self.assertFalse(query.block_overlaps({"streetnumberfrom": "3600", "streetnumberto": "3650"}))
        self.assertIsNone(query.block_overlaps({}))
        self.assertIsNone(query.block_overlaps({"streetnumberfrom": "inf", "streetnumberto": "1e999"}))

    def test_address_text_around_the_street(self):
        cases = {"3700 block of N Clark St": (3700, 3799), "the 3700 block of N Clark St": (3700, 3799),
                 "3712 N Clark St, Chicago, IL 60613": (3700, 3799), "3700-50 N Clark St": (3700, 3799),
                 "1000\u20141250 W Addison": (1000, 1299), "1000 \u2212 1250 W Addison": (1000, 1299),
                 "1000\u20131250 W Addison": (1000, 1299), "998-1002 W Addison": (900, 1099)}
        for text, block in cases.items():
            query = lookup.StreetQuery(text)
            self.assertEqual(query.block, block, text)
            self.assertTrue(query.matches(street("N", "CLARK", "ST")) or query.matches(street("W", "ADDISON", "ST")), text)

    def test_range_and_named_numbers(self):
        self.assertEqual(lookup.StreetQuery("1000-1250 W Addison St").block, (1000, 1299))
        self.assertEqual(lookup.StreetQuery("1600 North Ave").block, (1600, 1699))
        self.assertIsNone(lookup.StreetQuery("31 St").block)
        self.assertIsNone(lookup.StreetQuery("31st St").block)


class Rows(unittest.TestCase):
    def test_classify(self):
        self.assertIsNone(lookup.classify({"applicationstatus": "Closed", "currentmilestone": "Cancelled",
                                           "applicationissueddate": "2026-01-01"}))
        self.assertIsNone(lookup.classify({"applicationstatus": "Open", "currentmilestone": "Cancelled"}))
        self.assertIsNone(lookup.classify({"applicationstatus": "Closed", "currentmilestone": "Denied"}))
        self.assertEqual(lookup.classify({"applicationstatus": "Closed", "currentmilestone": "Complete",
                                          "applicationissueddate": "2026-01-01"}), "issued")
        self.assertEqual(lookup.classify({"applicationstatus": "Open", "currentmilestone": "Fee Payment"}), "pending")
        self.assertIsNone(lookup.classify({"applicationstatus": "Closed", "currentmilestone": "Complete"}))

    def test_times_and_names(self):
        self.assertEqual(lookup.when("2026-12-06T00:00:00.000"), "2026-12-06")
        self.assertEqual(lookup.when("2026-12-06T23:59:59.000", is_end=True), "2026-12-06")
        self.assertEqual(lookup.when("2026-12-06T07:30:00.000"), "2026-12-06 07:30")
        self.assertIsNone(lookup.project_name({"applicationnumber": "123", "applicationname": "123"}))
        self.assertIsNone(lookup.project_name({"applicationnumber": "123", "applicationname": " "}))
        self.assertIsNone(lookup.project_name({"applicationnumber": "1", "applicationname": "DOT1136542"}))
        self.assertEqual(lookup.project_name({"applicationnumber": "1", "applicationname": "Heinz"}), "Heinz")

    def test_distance(self):
        self.assertAlmostEqual(lookup.distance_miles(41.9484, -87.6553, lookup.WRIGLEY), 0.0)
        self.assertAlmostEqual(lookup.distance_miles(41.9484 + 0.5 / 69.05, -87.6553, lookup.WRIGLEY), 0.5, places=2)


class Windows(unittest.TestCase):
    def test_relative_windows(self):
        thursday = date(2026, 12, 3)
        self.assertEqual(lookup.resolve_when("this-weekend", thursday), (date(2026, 12, 5), date(2026, 12, 6)))
        self.assertEqual(lookup.resolve_when("this-week", thursday), (thursday, date(2026, 12, 6)))
        self.assertEqual(lookup.resolve_when("next-week", thursday), (date(2026, 12, 7), date(2026, 12, 13)))
        self.assertEqual(lookup.resolve_when("tomorrow", thursday), (date(2026, 12, 4),) * 2)
        self.assertEqual(lookup.resolve_when("this-weekend", date(2026, 12, 5)), (date(2026, 12, 5), date(2026, 12, 6)))
        self.assertEqual(lookup.resolve_when("this-weekend", date(2026, 12, 6)), (date(2026, 12, 6),) * 2)


def row(number, status="Closed", milestone="Complete", issued="2026-12-01", name="Show", **extra):
    base = {"applicationnumber": number, "applicationname": name, "applicationstatus": status,
            "currentmilestone": milestone, "applicationstartdate": "2026-12-04T00:00:00.000",
            "applicationenddate": "2026-12-05T23:59:59.000", "direction": "N", "streetname": "CLARK",
            "suffix": "ST", "streetnumberfrom": "3700", "streetnumberto": "3730",
            "latitude": "41.9490", "longitude": "-87.6560"}
    if issued:
        base["applicationissueddate"] = issued
    base.update(extra)
    return base


class Report(unittest.TestCase):
    def run_report(self, rows, start=date(2026, 12, 3), end=date(2026, 12, 9), **kwargs):
        kwargs.setdefault("today", date(2026, 12, 3))
        with mock.patch.object(lookup, "fetch_rows", return_value=iter(rows)), \
                mock.patch.object(lookup, "read_page", side_effect=AssertionError("tests must stay offline")):
            return lookup.report(start, end, **kwargs)

    def test_issued_and_pending_are_separate(self):
        result = self.run_report([
            row("1"), row("2", status="Open", milestone="Fee Payment", issued=None),
            row("3", milestone="Cancelled"), row("1", streetnumberfrom="3800", streetnumberto="3810"),
        ])
        self.assertEqual(result["issued_permits"], 1)
        self.assertEqual(result["pending_applications"], 1)
        self.assertEqual(result["pending"][0]["stage"], "Fee Payment")
        self.assertEqual(len(result["permits"][0]["locations"]), 2)
        self.assertNotIn("other_locations_outside_filter", result["permits"][0])
        self.assertEqual(result["summary"]["permits_active_by_day"]["issued"]["2026-12-04"], 1)
        self.assertEqual(result["summary"]["permits_active_by_day"]["issued"]["2026-12-03"], 0)

    def test_record_links_use_exact_application_and_public_fields(self):
        result = self.run_report([row("001 & 2"), row("001 & 2", streetname="LAKE"),
                                  row("O'3", status="Open", issued=None)])
        for group, number in [("permits", "001 & 2"), ("pending", "O'3")]:
            entry, = result[group]
            prefix, _, encoded = entry["permit_url"].rpartition("/")
            self.assertEqual(prefix, "https://data.cityofchicago.org/d/c2az-nhru/explore/query")
            self.assertNotRegex(encoded, r"[/?#&'\s]")
            query = re.fullmatch(r"SELECT (.+) WHERE applicationnumber = '((?:[^']|'')*)'", unquote(encoded))
            self.assertEqual(query[1].split(", "), lookup.FIELDS.split(","))
            self.assertEqual(query[2].replace("''", "'"), number)

    def test_lapsed_applications_are_not_pending(self):
        result = self.run_report([
            row("1", status="Open", milestone="Incomplete Application", issued=None,
                applicationstartdate="2026-11-20T00:00:00.000", applicationenddate="2026-11-21T23:59:59.000"),
            row("2", status="Open", milestone="Fee Payment", issued=None),
        ], start=date(2026, 11, 1))
        self.assertEqual(result["pending_applications"], 1)
        self.assertEqual(result["pending"][0]["permit"], "2")
        self.assertEqual(result["lapsed_unissued_applications"], 1)

    def test_lapsed_count_follows_the_search(self):
        lapsed = dict(status="Open", milestone="Incomplete Application", issued=None,
                      applicationstartdate="2026-11-20T00:00:00.000", applicationenddate="2026-11-21T23:59:59.000")
        rows = [row("1", **lapsed), row("2", streetname="WAVELAND", suffix="AVE", latitude="41.80", **lapsed),
                row("3", latitude=None, **lapsed)]
        with mock.patch.object(lookup, "street_check", return_value={"street_seen_in_permit_data": True}):
            result = self.run_report(rows, start=date(2026, 11, 1), street=lookup.StreetQuery("Clark"))
        self.assertEqual(result["lapsed_unissued_applications"], 2)
        area = {"center": lookup.WRIGLEY, "radius": 0.5, "label": "Wrigley Field"}
        result = self.run_report(rows, start=date(2026, 11, 1), area=area)
        self.assertEqual(result["lapsed_unissued_applications"], 1)
        self.assertEqual(result["area"]["rows_without_map_point"], 0)

    def test_current_permits_listed_before_past_ones(self):
        rows = [row("old", applicationstartdate="2026-11-01T00:00:00.000", applicationenddate="2026-11-02T23:59:59.000"),
                row("older", applicationstartdate="2026-10-01T00:00:00.000", applicationenddate="2026-10-02T23:59:59.000"),
                row("soon"), row("now", applicationstartdate="2026-12-02T00:00:00.000")]
        result = self.run_report(rows, start=date(2026, 10, 1), end=date(2026, 12, 9))
        self.assertEqual([p["permit"] for p in result["permits"]], ["now", "soon", "old", "older"])
        self.assertIn("permits_active_by_month", result["summary"])

    def test_closure_values(self):
        result = self.run_report([row("1", streetclosure="Intermitte"), row("2", streetclosure="NA")])
        closures = {p["permit"]: p["locations"][0].get("street_closure") for p in result["permits"]}
        self.assertEqual(closures, {"1": "Intermittent", "2": None})

    def test_street_block_and_other_locations(self):
        result = self.run_report([row("1"), row("1", streetname="WAVELAND", suffix="AVE"),
                                  row("2", streetnumberfrom=None, streetnumberto=None)],
                                 street=lookup.StreetQuery("3712 N Clark St"))
        self.assertEqual(result["issued_permits"], 1)
        self.assertEqual(result["permits"][0]["other_locations_outside_filter"], 1)
        self.assertEqual(result["street_match"]["rows_on_street_without_address_range"], 1)
        self.assertEqual(result["street_match"]["matched_street_names"], ["N CLARK ST"])

    def test_zero_street_results_ask_for_a_street_check(self):
        with mock.patch.object(lookup, "street_check", return_value={"street_seen_in_permit_data": False,
                                                                     "did_you_mean": ["S WABASH AVE"]}):
            result = self.run_report([row("1")], street=lookup.StreetQuery("Wabash St"))
        self.assertEqual(result["issued_permits"], 0)
        self.assertEqual(result["street_match"]["did_you_mean"], ["S WABASH AVE"])

    def test_area_lists_unlocated_rows(self):
        area = {"center": lookup.WRIGLEY, "radius": 0.5, "label": "Wrigley Field"}
        result = self.run_report([
            row("1"), row("2", status="Open", milestone="Fee Payment", issued=None, latitude=None),
            row("3", latitude=None), row("4", latitude=None), row("5", latitude="41.80"),
            row("6", latitude=None, streetname=None, direction=None, suffix=None,
                streetnumberfrom=None, streetnumberto=None),
        ], area=area)
        self.assertEqual(result["issued_permits"], 1)
        self.assertEqual(result["area"]["rows_without_map_point"], 3)
        self.assertEqual(result["area"]["rows_without_any_location"], 1)
        examples = result["area"]["rows_without_map_point_examples"]
        self.assertEqual([e["permit"] for e in examples], ["3", "2"])  # issued first, same block listed once

    def test_limit(self):
        result = self.run_report([row(str(n)) for n in range(30)], limit=5)
        self.assertEqual(result["issued_permits"], 30)
        self.assertEqual(len(result["permits"]), 5)
        self.assertEqual(result["not_listed_because_of_limit"]["permits"], 25)

    def test_long_detail_is_trimmed(self):
        result = self.run_report([row("1", detail="x" * 900, streetclosure="Curblane")])
        location = result["permits"][0]["locations"][0]
        self.assertEqual(len(location["detail"]), lookup.DETAIL_CHARS)
        self.assertEqual(location["street_closure"], "Curblane")


class CommandLine(unittest.TestCase):
    def usage_error(self, *argv):
        with self.assertRaises(SystemExit) as caught, mock.patch("sys.stderr"):
            lookup.main(list(argv))
        return caught.exception.code

    def test_usage_errors_exit_2(self):
        self.assertEqual(self.usage_error("--street", "N"), 2)
        self.assertEqual(self.usage_error("--when", "today", "--start", "2026-12-01"), 2)
        self.assertEqual(self.usage_error("--near", "40.7,-74.0"), 2)
        self.assertEqual(self.usage_error("--radius", "1"), 2)
        self.assertEqual(self.usage_error("--wrigley", "--radius", "9"), 2)
        self.assertEqual(self.usage_error("--start", "2026-12-09", "--end", "2026-12-01"), 2)
        self.assertEqual(self.usage_error("--today", "--wrigley"), 2)
        self.assertEqual(self.usage_error("--street", "Clark & Addison"), 2)

    def test_network_failure_exits_1(self):
        with mock.patch.object(lookup, "fetch_rows", side_effect=ConnectionResetError("reset")):
            with self.assertRaises(SystemExit) as caught:
                lookup.main(["--when", "today"])
        self.assertIn("lookup failed", str(caught.exception.code))

    def test_retries(self):
        class Body:
            def __init__(self, error=None):
                self.error = error

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self, *args):
                if self.error:
                    raise self.error
                return b"[]"

        for first in (ConnectionResetError("reset on connect"), Body(ConnectionResetError("reset during read")),
                      Body(lookup.http.client.IncompleteRead(b""))):
            # A Mock side_effect list raises exceptions and returns other items, one per call.
            calls = mock.Mock(side_effect=[first, Body()])
            with mock.patch.object(lookup, "urlopen", calls), mock.patch.object(lookup.time, "sleep"):
                self.assertEqual(lookup.read_page({}), [])
            self.assertEqual(calls.call_count, 2)


if __name__ == "__main__":
    unittest.main()
